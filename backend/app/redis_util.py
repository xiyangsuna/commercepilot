"""Redis 工具（企业级底座借用 Arq+Redis）：缓存与限流计数。

REDIS_URL 配置且可达时走 Redis；否则内存兜底（单进程有效，接口不变）。
Redis 同时是 Arq 队列后端（见 task_queue）。
"""
import json
import os
import threading
import time

from .logging_config import get_logger

logger = get_logger("commercepilot.redis")

_client = None
_client_url = None
_avail_cache = {"ok": False, "checked_at": 0.0}
_mem_lock = threading.Lock()
_mem_counters = {}   # key -> (count, expires_at)
_mem_cache = {}      # key -> (value_json, expires_at)


def redis_url():
    return os.environ.get("REDIS_URL", "")


def get_redis():
    """同步 Redis 客户端（不可用返回 None）。"""
    global _client, _client_url
    url = redis_url()
    if not url:
        return None
    if _client is not None and _client_url == url:
        return _client
    try:
        import redis as redis_lib
        c = redis_lib.Redis.from_url(url, socket_connect_timeout=1,
                                     socket_timeout=2, decode_responses=True)
        c.ping()
        _client, _client_url = c, url
        return c
    except Exception as e:
        logger.warning("Redis 不可达，回落内存兜底: %s", type(e).__name__)
        return None


def redis_available() -> bool:
    now = time.time()
    if now - _avail_cache["checked_at"] < 30:
        return _avail_cache["ok"]
    ok = get_redis() is not None
    _avail_cache.update({"ok": ok, "checked_at": now})
    return ok


def reset_redis_state():
    global _client, _client_url
    _client, _client_url = None, None
    _avail_cache.update({"ok": False, "checked_at": 0.0})
    with _mem_lock:
        _mem_counters.clear()
        _mem_cache.clear()


# ---- 限流计数（固定窗口） ----
def failure_count(key: str) -> int:
    c = get_redis()
    if c is not None:
        try:
            return int(c.get(f"rl:{key}") or 0)
        except Exception:
            pass
    with _mem_lock:
        cnt, exp = _mem_counters.get(key, (0, 0))
        return cnt if exp > time.time() else 0


def record_failure(key: str, window_s: int = 300) -> int:
    c = get_redis()
    if c is not None:
        try:
            n = c.incr(f"rl:{key}")
            if n == 1:
                c.expire(f"rl:{key}", window_s)
            return int(n)
        except Exception:
            pass
    with _mem_lock:
        cnt, exp = _mem_counters.get(key, (0, 0))
        if exp <= time.time():
            cnt, exp = 0, time.time() + window_s
        cnt += 1
        _mem_counters[key] = (cnt, exp)
        return cnt


def reset_failures(key: str):
    c = get_redis()
    if c is not None:
        try:
            c.delete(f"rl:{key}")
            return
        except Exception:
            pass
    with _mem_lock:
        _mem_counters.pop(key, None)


# ---- JSON 缓存 ----
def cache_set(key: str, value, ttl_s: int = 3600):
    raw = json.dumps(value, ensure_ascii=False, default=str)
    c = get_redis()
    if c is not None:
        try:
            c.set(f"cache:{key}", raw, ex=ttl_s)
            return
        except Exception:
            pass
    with _mem_lock:
        _mem_cache[key] = (raw, time.time() + ttl_s)


def cache_get(key: str):
    c = get_redis()
    if c is not None:
        try:
            raw = c.get(f"cache:{key}")
            return json.loads(raw) if raw else None
        except Exception:
            pass
    with _mem_lock:
        raw, exp = _mem_cache.get(key, (None, 0))
        if raw and exp > time.time():
            return json.loads(raw)
        return None
