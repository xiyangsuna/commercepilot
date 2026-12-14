"""就绪门禁探针：GET /api/health/ready（deep2-ready，K 线）。

语义：/api/health 是存活探针（进程活着即 ok）；本探针是就绪探针——
只有数据库连通、迁移与默认播种完成、后台调度运行、任务队列可用、
关键配置齐备全部通过，系统才算「完全启动」，前端才允许 serve 应用
页面。任一项失败返回 HTTP 503 + ready=false，前端 Caddy 据此只
serve「系统启动中」占位页。

设计约束：
- DB/迁移探针用 sqlite3 只读连接（mode=ro）直查文件，绝不走
  db.conn()——conn() 会自动建表，会把「迁移未完成」掩盖成已完成。
  只读探针无副作用，能真实反映 schema/播种未完成状态。
- 调度/队列探针只读复用 foundation 的健康探针（_scheduler_probe /
  _queue_probe），不改 foundation.py；DB 未就绪时跳过二者（避免其
  内部 db.conn() 自动建表副作用），分项如实标未就绪。
- 响应体面向未登录探活（占位页轮询）：只含中文状态名、ok 布尔与
  友好说明，不含异常原文、文件路径、密钥值。失败细节（异常类型、
  缺失表名）记后端日志，管理侧经日志与本端点分项排查。
- 状态变化时记日志（就绪↔未就绪、失败分项集合变化），避免 2 秒
  探活刷屏。
"""
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .config import BACKEND_DIR, DATA_DIR, db_path

logger = logging.getLogger("commercepilot.health")

router = APIRouter(tags=["health"])

# db._create_schema 建立的必需表（迁移完成口径与 db.py 建表脚本一致）。
REQUIRED_TABLES = (
    "runs", "tickets", "imports", "source_status", "evidence",
    "analysis_runs", "trace_events", "artifacts", "playbooks",
    "product_cache", "pipeline_runs", "tool_idempotency",
    "tool_result_cache", "structured_counters", "automation_logs",
    "reports", "proposals", "cases", "eval_metrics_history",
    "users", "sessions", "audit_log", "tasks", "scheduler_state",
    "backups",
)

# 增量迁移列（db._create_schema 旧库迁移段）：表 -> 必需列。
REQUIRED_COLUMNS = {
    "source_status": ("last_ok_at", "last_count"),
    "users": ("hashed_password",),
    "trace_events": ("executor", "model", "duration_ms", "tokens_in",
                     "tokens_out", "cost_usd", "cost_note", "node"),
}


_warned: dict[str, str] = {}


def _warn_once(key: str, msg: str, *args) -> None:
    """探针失败日志去重：探活每 2 秒一次，同一失败原因只记一次，
    原因变化或恢复后再次失败才重记，避免日志刷屏。"""
    text = msg % args if args else msg
    if _warned.get(key) != text:
        logger.warning(text)
        _warned[key] = text


def _ro_conn():
    """只读连接：文件缺失/不可读直接抛错，不创建文件、不建表。

    PG 模式走 db.conn() 适配层（sqlite_master/PRAGMA 查询由适配层翻译；
    PG 部署启动时已 init_db，探针语义为连通性+必需表列核查）。
    """
    from .config import is_postgres
    if is_postgres():
        from . import db
        return db.conn()
    path = db_path()
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def probe_database() -> tuple[bool, str]:
    """数据库连通：文件存在且 SELECT 1 可执行。"""
    try:
        c = _ro_conn()
        try:
            c.execute("SELECT 1").fetchone()
        finally:
            c.close()
        return True, "数据库连接正常"
    except Exception as e:  # noqa: BLE001 - 探针须吞异常转状态
        _warn_once("database", "ready probe database failed: %s: %s",
                       type(e).__name__, e)
        return False, "数据库暂时无法连接"


def probe_migration() -> tuple[bool, str]:
    """迁移与默认播种完成：必需表/列齐备且种子剧本已播种。

    播种标记用 playbooks 行数：load_seed_playbooks 在 startup 中
    无条件加载种子剧本，行数为 0 即播种未完成（或种子丢失）。
    """
    try:
        c = _ro_conn()
        try:
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            missing_tables = [t for t in REQUIRED_TABLES if t not in tables]
            if missing_tables:
                _warn_once("migration", "ready probe migration missing tables: %s",
                               ",".join(missing_tables))
                return False, "数据准备尚未完成（缺少 %d 张数据表）" % len(missing_tables)
            missing_cols = []
            for table, cols in REQUIRED_COLUMNS.items():
                have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
                missing_cols += [f"{table}.{col}" for col in cols if col not in have]
            if missing_cols:
                _warn_once("migration", "ready probe migration missing columns: %s",
                               ",".join(missing_cols))
                return False, "数据准备尚未完成（缺少 %d 个字段）" % len(missing_cols)
            playbooks = c.execute("SELECT COUNT(*) FROM playbooks").fetchone()[0]
            if playbooks <= 0:
                _warn_once("migration", "ready probe migration: seed playbooks empty")
                return False, "默认内容尚未准备好"
            return True, "数据准备完成"
        finally:
            c.close()
    except Exception as e:  # noqa: BLE001
        _warn_once("migration", "ready probe migration failed: %s: %s",
                       type(e).__name__, e)
        return False, "数据准备尚未完成"


def probe_scheduler(db_ready: bool) -> tuple[bool, str]:
    """后台调度运行：复用 foundation 调度探针（心跳新鲜度口径一致）。"""
    if not db_ready:
        return False, "等待数据库就绪后检查"
    try:
        from .foundation import _scheduler_probe

        _status, detail = _scheduler_probe()
        if not detail.get("enabled"):
            return True, "后台调度已按配置停用"
        if detail.get("running") and detail.get("heartbeat_age_s") is not None \
                and detail["heartbeat_age_s"] <= detail.get("stale_after_s", 90):
            return True, "后台调度运行正常"
        _warn_once("scheduler", "ready probe scheduler not ready: running=%s age=%s",
                       detail.get("running"), detail.get("heartbeat_age_s"))
        return False, "后台调度尚未就绪"
    except Exception as e:  # noqa: BLE001
        _warn_once("scheduler", "ready probe scheduler failed: %s: %s",
                       type(e).__name__, e)
        return False, "后台调度尚未就绪"


def probe_queue(db_ready: bool) -> tuple[bool, str]:
    """任务队列可用：复用 foundation 队列探针；Arq 模式另查 Redis。"""
    if not db_ready:
        return False, "等待数据库就绪后检查"
    try:
        from .foundation import _queue_probe
        from .task_queue import arq_enabled

        _status, detail = _queue_probe()
        if arq_enabled():
            from .redis_util import redis_available

            if not redis_available():
                _warn_once("queue", "ready probe queue: arq redis unavailable")
                return False, "任务队列暂时不可用"
            return True, "任务队列运行正常（分布式模式）"
        return True, "任务队列运行正常"
    except Exception as e:  # noqa: BLE001
        _warn_once("queue", "ready probe queue failed: %s: %s",
                       type(e).__name__, e)
        return False, "任务队列暂时不可用"


def _frontend_dist() -> Path:
    env = os.environ.get("CP_FRONTEND_DIST")
    if env:
        return Path(env)
    return BACKEND_DIR.parent / "frontend" / "dist"


def probe_config() -> tuple[bool, str]:
    """关键配置齐备：可登录的管理员、登录密钥可用、前端页面文件齐备。

    - 管理员：users 表存在启用中的 admin/owner 账号（无此账号则
      无人能登录，系统不算完全启动）；AUTH_ENABLED=0 本地开发
      模式免此项。
    - 登录密钥：JWT_SECRET env 已设，或已持久化生成（auth 首次
      启动自动生成落盘）；AUTH_ENABLED=0 免此项。
    - 前端页面：frontend/dist/index.html 存在（缺失时应用外壳
      无法 serve，属未完全启动）。
    LLM key 不在此列：规则模式是合法运行形态，不阻塞就绪。
    """
    problems = []
    auth_on = os.environ.get("AUTH_ENABLED", "1") != "0"
    if auth_on:
        # 登录密钥可用口径与 auth 一致：env 已设、已持久化生成，或
        # 数据目录可写（auth 首次需要时自动生成并持久化，不阻塞就绪）。
        secret_ok = bool(os.environ.get("JWT_SECRET")) \
            or (DATA_DIR / ".jwt_secret").exists()
        if not secret_ok:
            try:
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                secret_ok = os.access(DATA_DIR, os.W_OK)
            except OSError:
                secret_ok = False
        if not secret_ok:
            problems.append("登录密钥不可用（数据目录不可写）")
        try:
            c = _ro_conn()
            try:
                n = c.execute(
                    "SELECT COUNT(*) FROM users WHERE is_active=1 "
                    "AND (role IN ('admin','owner') OR is_superuser=1)"
                ).fetchone()[0]
            finally:
                c.close()
            if n <= 0:
                problems.append("管理员账号尚未就绪")
        except Exception as e:  # noqa: BLE001
            _warn_once("config", "ready probe config admin check failed: %s: %s",
                           type(e).__name__, e)
            problems.append("管理员账号尚未就绪")
    if not (_frontend_dist() / "index.html").exists():
        problems.append("前端页面文件尚未准备好")
    if problems:
        _warn_once("config", "ready probe config problems: %s", "；".join(problems))
        return False, "；".join(problems)
    return True, "关键配置齐备"


_CHECKS = (
    ("database", "数据库连通", probe_database),
    ("migration", "数据迁移与默认配置", probe_migration),
    ("scheduler", "后台调度", probe_scheduler),
    ("queue", "任务队列", probe_queue),
    ("config", "关键配置", probe_config),
)

_last_state: dict = {"ready": None, "failed": ()}


def readiness() -> dict:
    """聚合五分项探针。DB/迁移先行（只读无副作用），其结果决定
    调度/队列探针是否执行，避免后者内部自动建表掩盖迁移状态。"""
    results: dict[str, tuple[bool, str]] = {}
    results["database"] = probe_database()
    results["migration"] = probe_migration()
    db_ready = results["database"][0] and results["migration"][0]
    results["scheduler"] = probe_scheduler(db_ready)
    results["queue"] = probe_queue(db_ready)
    results["config"] = probe_config()

    checks = [
        {"key": key, "name": name, "ok": results[key][0],
         "detail": results[key][1]}
        for key, name, _fn in _CHECKS
    ]
    ready = all(c["ok"] for c in checks)
    failed = tuple(c["key"] for c in checks if not c["ok"])
    if _last_state["ready"] != ready or _last_state["failed"] != failed:
        if ready:
            _warned.clear()
            logger.info("readiness: 系统完全就绪（五分项全部通过）")
        else:
            logger.warning("readiness: 系统未就绪，失败分项=%s", ",".join(failed))
        _last_state["ready"] = ready
        _last_state["failed"] = failed
    return {
        "ready": ready,
        "checks": checks,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/api/health/ready")
def health_ready():
    """就绪探针：全部通过 200，否则 503。供 Caddy health checks、
    占位页轮询、start.sh 与 systemd 等就绪共用。"""
    body = readiness()
    return JSONResponse(status_code=200 if body["ready"] else 503,
                        content=body)
