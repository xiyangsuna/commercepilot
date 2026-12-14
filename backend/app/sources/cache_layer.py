"""快拉缓存层（enterprise-pg-demock C 线）：外部拉取结果落库缓存 + 数据时间。

- 复用既有 product_cache 表（cache_key/keyword/platform/payload_json/
  fetched_at/expires_at）：A 线 PG 迁移会把该表迁到 PostgreSQL，本模块
  只写业务逻辑（经 db.conn() 参数化 SQL，方言由 A 线适配层翻译），
  不写建表 DDL。
- cache_lookup 返回 (payload, data_time)：data_time 即缓存行 fetched_at，
  二次拉取 TTL 内秒回并明示数据时间，绝不把旧数据冒充实时。
- 探活元数据复用 tool_result_cache 表（cache_key='source-probe:{sid}'）：
  记录最近探活延迟/结果/错误，供数据源状态端点真实呈现。正式列
  （source_status.last_latency_ms 等）需求已写入 C 线汇报，由协调者
  并入 A 线迁移；在此之前以本表承载，迁移后可平滑切换。
"""
import json
import threading
from datetime import datetime, timedelta, timezone

from .. import db

PROBE_PREFIX = "source-probe:"

_key_locks = {}
_key_locks_guard = threading.Lock()


def key_lock(cache_key):
    """同 cache_key 单飞锁：并发同词拉取只发一次真请求，其余等缓存。

    慢源（苏宁 DS 分批、Open Prices）在回退链 6s 截止后线程仍在
    拉取；无单飞时后续请求会再起竞争拉取并互相拖慢（间隔锁串行化）。
    """
    with _key_locks_guard:
        lock = _key_locks.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _key_locks[cache_key] = lock
        return lock


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value):
    try:
        dt = datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def cache_lookup(cache_key):
    """TTL 内命中返回 (payload, data_time_iso)；未命中/过期/异常返回 None。"""
    try:
        c = db.conn()
        try:
            row = c.execute(
                "SELECT payload_json, fetched_at, expires_at FROM product_cache "
                "WHERE cache_key=?", (cache_key,)).fetchone()
        finally:
            c.close()
    except Exception:
        return None
    if not row:
        return None
    expires = _parse_iso(row[2])
    if expires is None or expires < datetime.now(timezone.utc):
        return None
    try:
        payload = json.loads(row[0])
    except (ValueError, TypeError):
        return None
    return payload, (row[1] or now_iso())


def cache_store(cache_key, keyword, platform, payload, ttl_seconds, fetched_at=None):
    """落库缓存并返回 data_time（fetched_at）。写失败不抛错（缓存非关键路径）。

    data_time 口径：优先取 payload 条目自带 fetched_at 的最旧值
    （与条目时间戳严格一致），无则用当前时间。
    """
    if not fetched_at and isinstance(payload, list):
        times = [str(it.get("fetched_at")) for it in payload
                 if isinstance(it, dict) and it.get("fetched_at")]
        fetched_at = min(times) if times else None
    fetched = fetched_at or now_iso()
    expires = (datetime.now(timezone.utc)
               + timedelta(seconds=max(1, int(ttl_seconds)))).isoformat()
    try:
        db.cache_set(cache_key, keyword, platform, payload, fetched, expires)
    except Exception:
        pass
    return fetched


def stamp_from_cache(items, data_time):
    """给缓存命中的条目打 from_cache 标记；fetched_at 缺失时以 data_time 补齐。

    条目自带 fetched_at 时保留原值（cache_store 已保证与缓存行
    data_time 一致），不改写时间戳。
    """
    out = []
    for it in items or []:
        if isinstance(it, dict):
            it = {**it, "from_cache": True}
            if not it.get("fetched_at"):
                it["fetched_at"] = data_time
        out.append(it)
    return out


# ---------------- 负缓存（不可达源短路，正缓存优先） ----------------

NEGCACHE_TTL_S = 300


def _negcache_key(provider_name, keyword, platform):
    return f"negcache:{provider_name}:{keyword}:{platform or 'all'}"


def negcache_check(provider_name, keyword, platform):
    """新鲜负缓存命中 → 抛 ProviderUnavailable(unreachable, from_negcache)。

    provider 在正缓存未命中后、真请求前调用：正缓存永远优先于负缓存，
    后台线程补写的正缓存不会被负缓存遮蔽。
    """
    from .domestic_price import ProviderUnavailable
    try:
        hit = db.get_cached_tool_result(_negcache_key(provider_name, keyword, platform))
        if not hit:
            return
        created = _parse_iso(hit.get("created_at"))
        if created is None:
            return
        ttl = (hit.get("result") or {}).get("ttl_s") or NEGCACHE_TTL_S
        if (datetime.now(timezone.utc) - created).total_seconds() >= ttl:
            return
        msg = (hit.get("result") or {}).get("message") or "源不可达（负缓存）"
        err = ProviderUnavailable("unreachable", f"{msg}（负缓存内，force_refresh 可重试）")
        err.from_negcache = True
        raise err
    except ProviderUnavailable:
        raise
    except Exception:
        return


def negcache_record(provider_name, keyword, platform, message, ttl_s=None):
    try:
        db.cache_tool_result(_negcache_key(provider_name, keyword, platform),
                             "negcache",
                             {"message": str(message)[:200],
                              "ttl_s": ttl_s or NEGCACHE_TTL_S},
                             now_iso())
    except Exception:
        pass


# ---------------- 探活元数据（tool_result_cache 复用） ----------------

def record_probe(source_id, *, ok, latency_ms, count=None, error=None,
                 status=None, detail=None):
    """写入最近探活结果：{checked_at, ok, latency_ms, count, error, status, detail}。"""
    payload = {
        "source": source_id,
        "checked_at": now_iso(),
        "ok": bool(ok),
        "latency_ms": round(float(latency_ms), 1) if latency_ms is not None else None,
        "count": count,
        "error": (str(error)[:300] if error else None),
        "status": status,
        "detail": (str(detail)[:300] if detail else None),
    }
    try:
        db.cache_tool_result(PROBE_PREFIX + source_id, "source-probe",
                             payload, payload["checked_at"])
    except Exception:
        pass
    # 同步落 source_status 列（last_latency_ms/last_error，企业级数据面
    # 主存储；tool_result_cache 保留为探活节流/兼容读路径）
    try:
        detail = payload["detail"]
        if detail is None:
            prev = db.get_source_status().get(source_id) or {}
            detail = prev.get("detail") or ""
        db.set_source_status(
            source_id, status or ("connected" if ok else "failed"),
            payload["checked_at"], detail,
            last_latency_ms=payload["latency_ms"],
            last_error=payload["error"])
    except Exception:
        pass
    return payload


def get_probe(source_id):
    try:
        hit = db.get_cached_tool_result(PROBE_PREFIX + source_id)
    except Exception:
        hit = None
    if hit:
        result = hit.get("result")
        if isinstance(result, dict):
            return result
    # 缓存未命中时回退 source_status 列（探活元数据主存储）
    try:
        row = db.get_source_status().get(source_id)
    except Exception:
        return None
    if not row or row.get("last_latency_ms") is None:
        return None
    return {"source": source_id, "checked_at": row.get("last_checked"),
            "ok": row.get("status") == "connected",
            "latency_ms": row.get("last_latency_ms"),
            "count": row.get("last_count"), "error": row.get("last_error"),
            "status": row.get("status"), "detail": row.get("detail")}


def get_all_probes():
    """批量取全部探活元数据 {source_id: probe}（单查询，避免 N+1）。"""
    out = {}
    try:
        c = db.conn()
        try:
            rows = c.execute(
                "SELECT cache_key, result_json FROM tool_result_cache "
                "WHERE cache_key LIKE ?", (PROBE_PREFIX + "%",)).fetchall()
        finally:
            c.close()
    except Exception:
        return out
    for key, raw in rows:
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            out[key[len(PROBE_PREFIX):]] = payload
    return out


def probe_age_seconds(probe):
    if not probe:
        return None
    checked = _parse_iso(probe.get("checked_at"))
    if checked is None:
        return None
    return max(0.0, (datetime.now(timezone.utc) - checked).total_seconds())
