"""企业级底座调度：APScheduler 落库调度（借用，替换自研循环）。

- 调度器：APScheduler BackgroundScheduler + SQLAlchemyJobStore
  （job 定义与 next_run_time 持久化到同一 SQLite，重启不丢计划）
- 注册任务：调度心跳（scheduler_state）、每日备份检查、自动化任务
  （AUTOMATION_ENABLED 时按各自间隔注册，执行 automation.run_once）
- 启动时执行任务重启恢复（interrupted 标记）

env：FOUNDATION_ENABLED=0 关闭调度器；BACKUP_ENABLED=0 关闭定时备份；
FOUNDATION_TICK_S 心跳间隔（默认 30）；BACKUP_INTERVAL_H（默认 24）。
"""
import os
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import audit, db
from .config import db_path, db_identity
from .logging_config import get_logger

logger = get_logger("commercepilot.foundation")

_scheduler = None
_scheduler_path = None
_started_at = None


def _now():
    return datetime.now(timezone.utc)


def _tick_s():
    try:
        return max(5, int(os.environ.get("FOUNDATION_TICK_S", "30")))
    except ValueError:
        return 30


def _backup_interval_h():
    try:
        return max(1, int(os.environ.get("BACKUP_INTERVAL_H", "24")))
    except ValueError:
        return 24


# ---- APScheduler job 函数（模块级，供 jobstore 持久化引用） ----
def job_heartbeat():
    detail = {
        "automation_enabled": os.environ.get("AUTOMATION_ENABLED", "1") == "1",
        "backup_enabled": os.environ.get("BACKUP_ENABLED", "1") != "0",
        "last_backup_at": db.latest_backup_at(),
        "scheduler": "apscheduler",
    }
    db.set_scheduler_heartbeat(detail, _now().isoformat(), started_at=_started_at)


def job_scheduled_backup():
    if os.environ.get("BACKUP_ENABLED", "1") == "0":
        return
    last = db.latest_backup_at()
    if last:
        last_dt = datetime.fromisoformat(last)
        if (_now() - last_dt).total_seconds() < _backup_interval_h() * 3600:
            return
    rec = db.create_backup(kind="scheduled", note="每日定时快照")
    audit.record("system", "system", "backup.create", "backup",
                 rec["filename"], {"kind": "scheduled"})
    logger.info("定时备份完成 filename=%s size=%s", rec["filename"], rec["size_bytes"])


def job_automation_task(task: str):
    from . import automation
    automation.run_once(task)


def job_self_update_scout():
    """自我更新侦察（线 B）：按 su_config.period_days 周期跑一轮。

    每日触发本 job 做到期检查：距上次完成侦察 ≥ period_days 才真跑，
    周期由管理端配置（默认 7 天≈每周）。SELF_UPDATE_ENABLED=0 关闭。
    """
    if os.environ.get("SELF_UPDATE_ENABLED", "1") == "0":
        return
    from .self_update import service, store
    cfg = store.get_config()
    runs = [r for r in store.list_runs(limit=5) if r["status"] == "completed"]
    if runs and runs[0].get("finished_at"):
        try:
            last = datetime.fromisoformat(runs[0]["finished_at"])
            if (_now() - last).total_seconds() < cfg["period_days"] * 86400:
                return
        except Exception:
            pass
    service.run_scout("scheduled")


def _build_scheduler():
    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
    from apscheduler.schedulers.background import BackgroundScheduler
    from .config import database_url, is_postgres
    if is_postgres():
        # PG 模式：jobstore 落同一 PG（search_path 随 DATABASE_URL options）
        from sqlalchemy import create_engine
        url = database_url()
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        engine = create_engine(url, pool_pre_ping=True, pool_size=2,
                               max_overflow=2)
        jobstore = SQLAlchemyJobStore(engine=engine)
    else:
        jobstore = SQLAlchemyJobStore(url=f"sqlite:///{db_path()}")
    return BackgroundScheduler(
        jobstores={"default": jobstore},
        job_defaults={"coalesce": True, "max_instances": 1,
                      "misfire_grace_time": 300})


def _register_jobs(scheduler):
    from apscheduler.triggers.interval import IntervalTrigger
    scheduler.add_job(job_heartbeat, IntervalTrigger(seconds=_tick_s()),
                      id="foundation-heartbeat", replace_existing=True)
    scheduler.add_job(job_scheduled_backup, IntervalTrigger(hours=1),
                      id="foundation-backup-check", replace_existing=True)
    if os.environ.get("AUTOMATION_ENABLED", "1") == "1":
        from . import automation
        for task in automation.TASKS:
            if automation.task_enabled(task):
                scheduler.add_job(
                    job_automation_task,
                    IntervalTrigger(seconds=automation.task_interval(task)),
                    args=[task], id=f"automation-{task}", replace_existing=True)
    # 自我更新侦察（线 B）：每日到期检查，周期由 su_config 配置（默认每周）
    if os.environ.get("SELF_UPDATE_ENABLED", "1") == "1":
        scheduler.add_job(job_self_update_scout,
                          IntervalTrigger(hours=24),
                          id="self-update-scout", replace_existing=True)


def start_foundation() -> dict:
    """启动底座：任务恢复 + APScheduler 落库调度（幂等，DB 路径变化时重建）。"""
    global _scheduler, _scheduler_path, _started_at
    from .task_queue import recover_interrupted, start_arq_worker
    recovered = recover_interrupted()
    arq = start_arq_worker()
    if os.environ.get("FOUNDATION_ENABLED", "1") == "0":
        return {"started": False, "reason": "FOUNDATION_ENABLED=0",
                "recovered": recovered, "arq": arq}
    path = db_identity()
    if _scheduler is not None and _scheduler_path == path and _scheduler.running:
        job_heartbeat()
        return {"started": True, "already": True, "recovered": recovered, "arq": arq}
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:
            pass
    _started_at = _now().isoformat()
    _scheduler = _build_scheduler()
    _scheduler_path = path
    _register_jobs(_scheduler)
    _scheduler.start()
    job_heartbeat()
    jobs = [j.id for j in _scheduler.get_jobs()]
    logger.info("APScheduler 已启动 jobs=%s recovered=%s", jobs, recovered)
    return {"started": True, "jobs": jobs, "recovered": recovered, "arq": arq}


def scheduler_jobs():
    if _scheduler is None:
        return []
    return [{"id": j.id,
             "next_run_time": j.next_run_time.isoformat() if j.next_run_time else None}
            for j in _scheduler.get_jobs()]


def stop_foundation(wait=True) -> dict:
    """停止调度器（进程关停/测试隔离用）：等在跑 job 收尾后停，
    避免心跳线程跨测试写新库与 setup 抢锁。"""
    global _scheduler, _scheduler_path
    stopped = False
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=wait)
            stopped = True
        except Exception:
            pass
        _scheduler = None
        _scheduler_path = None
    return {"stopped": stopped}


# ---- 健康分项探针（deep-platform：/api/health/detail 数据面） ----
def _probe(fn):
    """执行单个探针：计时 + 异常收敛为 error 分项（不拖垮整体响应）。"""
    t0 = time.perf_counter()
    try:
        status, detail = fn()
    except Exception as e:  # 探针自身失败即该组件 error，明细只给异常类型
        status, detail = "error", {"error_type": type(e).__name__}
    return {"status": status,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "detail": detail}


def _db_probe():
    c = db.conn()
    try:
        c.execute("SELECT 1").fetchone()
        page_count = c.execute("PRAGMA page_count").fetchone()[0]
        page_size = c.execute("PRAGMA page_size").fetchone()[0]
        journal = c.execute("PRAGMA journal_mode").fetchone()[0]
        tables = c.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    finally:
        c.close()
    return "ok", {"engine": "sqlite", "size_bytes": page_count * page_size,
                  "journal_mode": journal, "tables": tables,
                  "backups": len(db.list_backups()),
                  "last_backup_at": db.latest_backup_at()}


def _scheduler_probe():
    state = db.get_scheduler_state() or {}
    running = _scheduler is not None and _scheduler.running
    enabled = os.environ.get("FOUNDATION_ENABLED", "1") != "0"
    age_s = None
    hb = state.get("heartbeat_at")
    if hb:
        try:
            age_s = round((_now() - datetime.fromisoformat(hb)).total_seconds(), 1)
        except ValueError:
            age_s = None
    stale_after = max(90, _tick_s() * 3)
    status = "ok"
    if not enabled:
        status = "degraded"
    elif not running or age_s is None or age_s > stale_after:
        status = "degraded"
    return status, {"enabled": enabled, "running": running,
                    "heartbeat_at": hb, "heartbeat_age_s": age_s,
                    "stale_after_s": stale_after,
                    "started_at": state.get("started_at"),
                    "jobs": scheduler_jobs()}


def _queue_probe():
    from .task_queue import arq_enabled, concurrency_limit, get_queue, queue_max_size
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()
    finally:
        c.close()
    counts = {r[0]: r[1] for r in rows}
    stats = get_queue().stats()
    return "ok", {"mode": "arq+redis" if arq_enabled() else "db-fallback",
                  "concurrency": concurrency_limit(),
                  "queue_max": queue_max_size(),
                  "in_memory_queued": stats.get("queued"),
                  "in_memory_running": stats.get("running"),
                  "persisted_by_status": counts}


def _bridge_probe():
    from .config import llm_status
    st = llm_status()
    detail = {"llm_enabled": bool(st.get("enabled")),
              "mode": st.get("mode"), "mode_label": st.get("mode_label"),
              "provider": st.get("provider"), "model": st.get("model"),
              "langfuse_configured": bool(os.environ.get("LANGFUSE_PUBLIC_KEY"))}
    status = "ok"
    if st.get("provider") == "muse_bridge":
        from .agents.muse_bridge import bridge_dir
        req_dir = bridge_dir() / "req"
        pending = sorted(req_dir.glob("*.json")) if req_dir.exists() else []
        oldest_age_s = None
        if pending:
            oldest_age_s = round(time.time() - pending[0].stat().st_mtime, 1)
            if oldest_age_s > 300:
                status = "degraded"
        detail["bridge_pending_requests"] = len(pending)
        detail["bridge_oldest_pending_age_s"] = oldest_age_s
    return status, detail


def _sources_probe():
    from .sources.registry import list_sources
    items = list_sources()["items"]
    by_status, by_health, minimal = {}, {}, []
    for it in items:
        by_status[it.get("status") or "unknown"] = \
            by_status.get(it.get("status") or "unknown", 0) + 1
        hs = it.get("health_status") or it.get("status") or "unknown"
        by_health[hs] = by_health.get(hs, 0) + 1
        minimal.append({"id": it["id"], "status": it.get("status"),
                        "health_status": hs,
                        "last_checked": it.get("last_checked"),
                        "last_count": it.get("last_count")})
    error_like = {"error", "unavailable", "failed"}
    status = "degraded" if any(s in error_like for s in by_status) else "ok"
    return status, {"total": len(items), "by_status": by_status,
                    "by_health_status": by_health, "items": minimal}


def health_detail() -> dict:
    """健康分项聚合：db/调度/队列/桥接/数据源各自状态与延迟。

    顶层 status：任一 error → error；否则任一 degraded → degraded；
    否则 ok。不含文件路径与密钥（数据源仅状态分布，桥接仅模式）。
    """
    from .config import VERSION
    t0 = time.perf_counter()
    components = {
        "db": _probe(_db_probe),
        "scheduler": _probe(_scheduler_probe),
        "queue": _probe(_queue_probe),
        "bridge": _probe(_bridge_probe),
        "sources": _probe(_sources_probe),
    }
    statuses = [c["status"] for c in components.values()]
    overall = "error" if "error" in statuses else (
        "degraded" if "degraded" in statuses else "ok")
    return {"status": overall, "version": VERSION,
            "checked_at": _now().isoformat(),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "components": components}


# ---- 管理接口（admin，中间件已拦截非 admin） ----
router = APIRouter(tags=["admin"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _require_admin(request):
    user = getattr(request.state, "user", None) or {}
    from .auth import is_admin_like
    if not is_admin_like(user.get("role", "")):
        return None
    return user


class RestoreRequest(BaseModel):
    filename: str


@router.get("/api/admin/backups")
def list_backups(request: Request):
    if not _require_admin(request):
        return _err("forbidden", "备份管理限 admin", 403)
    return {"items": db.list_backups(), "keep": db._backup_keep()}


@router.post("/api/admin/backups")
def create_backup(request: Request):
    user = _require_admin(request)
    if not user:
        return _err("forbidden", "备份管理限 admin", 403)
    rec = db.create_backup(kind="manual", note=f"手动备份 by {user['username']}")
    audit.record(user["username"], user["role"], "backup.create", "backup",
                 rec["filename"], {"kind": "manual"},
                 ip=request.client.host if request.client else "")
    return rec


@router.post("/api/admin/backups/restore")
def restore_backup(req: RestoreRequest, request: Request):
    user = _require_admin(request)
    if not user:
        return _err("forbidden", "备份管理限 admin", 403)
    try:
        result = db.restore_backup(req.filename)
    except FileNotFoundError as e:
        return _err("not_found", str(e), 404)
    except ValueError as e:
        return _err("validation_error", str(e), 422)
    audit.record(user["username"], user["role"], "backup.restore", "backup",
                 req.filename, result,
                 ip=request.client.host if request.client else "")
    return result


@router.get("/api/admin/scheduler")
def scheduler_state(request: Request):
    if not _require_admin(request):
        return _err("forbidden", "调度状态限 admin", 403)
    return {"scheduler": db.get_scheduler_state(),
            "jobs": scheduler_jobs(),
            "foundation_started": _scheduler is not None and _scheduler.running}
