"""服务层性能基础设施（deep2-perf）。

三件套，全部按 DB 路径隔离（测试 tmp 库互不污染）：
- schema_once(key, fn)：建表/迁移 DDL 每库只跑一次，避免每请求 executescript。
- thread_conn()：线程内复用只读连接，避免每查询新建连接 + PRAGMA 开销。
  仅用于 SELECT；写路径仍走 db.conn() 短连接。
- TTLCache：短 TTL 内存缓存（配置类低频变更数据），写路径显式 invalidate。
- table_set()：sqlite_master 表名集合缓存（防御式探测免逐表查询）。
"""
import threading
import time

from .. import db
from ..config import db_path

_lock = threading.RLock()  # 可重入：schema_once 持锁期间建表函数会调 invalidate_table_set
_schema_done = set()
_table_sets = {}  # path -> (expires_at, frozenset)
_local = threading.local()


def _path_key():
    return str(db_path())


def schema_once(key, fn):
    """fn 为无参建表函数；同一 DB 路径下每个 key 只执行一次。"""
    k = (_path_key(), key)
    if k in _schema_done:
        return
    with _lock:
        if k in _schema_done:
            return
        fn()
        _schema_done.add(k)


def thread_conn():
    """当前线程复用的只读连接（DB 路径变化时重建）。调用方不得 close/commit。"""
    path = _path_key()
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != path:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        conn = db.conn()
        _local.conn = conn
        _local.path = path
    return conn


def table_set(ttl=30.0):
    """全部表名集合（缓存 ttl 秒）。建表后可调 invalidate_table_set()。"""
    path = _path_key()
    now = time.monotonic()
    hit = _table_sets.get(path)
    if hit and hit[0] > now:
        return hit[1]
    try:
        rows = thread_conn().execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        names = frozenset(r[0] for r in rows)
    except Exception:
        return frozenset()
    with _lock:
        _table_sets[path] = (now + ttl, names)
    return names


def invalidate_table_set():
    with _lock:
        _table_sets.pop(_path_key(), None)


class TTLCache:
    """按 DB 路径隔离的 TTL 缓存。get(key) 未命中/过期返回 None。"""

    def __init__(self, ttl=30.0):
        self.ttl = ttl
        self._data = {}  # (path, key) -> (expires_at, value)

    def get(self, key):
        hit = self._data.get((_path_key(), key))
        if hit and hit[0] > time.monotonic():
            return hit[1]
        return None

    def set(self, key, value):
        with _lock:
            self._data[(_path_key(), key)] = (time.monotonic() + self.ttl, value)
        return value

    def invalidate(self, key=None):
        path = _path_key()
        with _lock:
            if key is None:
                self._data = {k: v for k, v in self._data.items() if k[0] != path}
            else:
                self._data.pop((path, key), None)
