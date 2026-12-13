"""结构化日志（企业级底座 P1-3）：JSON 格式 + 文件轮转 + request_id 贯穿。

日志写入 DATA_DIR/logs/app.log（LOG_DIR 可覆盖），单文件 5MB 轮转保留 5 份；
同时输出控制台。request_id 由 RequestIdMiddleware 注入 contextvar，
请求内所有日志自动携带同一 request_id。
"""
import contextvars
import json
import logging
import logging.handlers
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

request_id_var = contextvars.ContextVar("request_id", default="-")

_CONFIGURED = False
_CURRENT_LOG_FILE = None


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for key in ("event", "actor", "action", "status_code", "duration_ms", "path", "method"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def _log_dir() -> Path:
    p = os.environ.get("LOG_DIR")
    if p:
        d = Path(p)
    else:
        from .config import DATA_DIR
        d = DATA_DIR / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def setup_logging():
    """幂等初始化：控制台 + 轮转文件，均为 JSON。LOG_TO_FILE=0 时仅控制台。

    LOG_DIR 变化时（如测试切换临时目录）自动重建文件 handler。
    """
    global _CONFIGURED, _CURRENT_LOG_FILE
    desired = None if os.environ.get("LOG_TO_FILE", "1") == "0" else str(_log_dir() / "app.log")
    if _CONFIGURED and desired == _CURRENT_LOG_FILE:
        return
    _CURRENT_LOG_FILE = desired
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    fmt = JsonFormatter()
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)
    if os.environ.get("LOG_TO_FILE", "1") != "0":
        try:
            fh = logging.handlers.RotatingFileHandler(
                _log_dir() / "app.log", maxBytes=5 * 1024 * 1024,
                backupCount=5, encoding="utf-8")
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except Exception:
            root.warning("日志文件初始化失败，仅控制台输出", exc_info=True)
    _CONFIGURED = True


def get_logger(name):
    return logging.getLogger(name)
