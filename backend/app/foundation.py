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
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import audit, db
from .config import db_path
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
        "automation_enabled": os.environ.get("AUTOMATION_ENABLED", "0") == "1",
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


def _build_scheduler():
    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
    from apscheduler.schedulers.background import BackgroundScheduler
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
    if os.environ.get("AUTOMATION_ENABLED", "0") == "1":
        from . import automation
        for task in automation.TASKS:
            if automation.task_enabled(task):
                scheduler.add_job(
                    job_automation_task,
                    IntervalTrigger(seconds=automation.task_interval(task)),
                    args=[task], id=f"automation-{task}", replace_existing=True)


def start_foundation() -> dict:
    """启动底座：任务恢复 + APScheduler 落库调度（幂等，DB 路径变化时重建）。"""
    global _scheduler, _scheduler_path, _started_at
    from .task_queue import recover_interrupted, start_arq_worker
    recovered = recover_interrupted()
    arq = start_arq_worker()
    if os.environ.get("FOUNDATION_ENABLED", "1") == "0":
        return {"started": False, "reason": "FOUNDATION_ENABLED=0",
                "recovered": recovered, "arq": arq}
    path = str(db_path())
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


# ---- 管理接口（admin，中间件已拦截非 admin） ----
router = APIRouter(tags=["admin"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _require_admin(request):
    user = getattr(request.state, "user", None) or {}
    if user.get("role") != "admin":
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
