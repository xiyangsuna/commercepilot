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
    from ..config import db_identity
    return db_identity()


def schema_once(key, fn):
    """fn 为无参建表函数；同一 DB 路径下每个 key 只执行一次。

    缓存键含 db.schema_generation()：核心 schema 重建（换库/删表恢复）
    后代次递增，模块建表自动重跑，避免缓存命中但表不存在。
    """
    k = (_path_key(), db.schema_generation(), key)
    if k in _schema_done:
        return
    with _lock:
        if k in _schema_done:
            return
        fn()
        _schema_done.add(k)
        # 模块懒建表后补建其查询索引（PG 模式；IF NOT EXISTS 幂等）
        try:
            from ..config import is_postgres
            if is_postgres():
                c = db.conn()
                try:
                    db._create_indexes(c)
                finally:
                    c.close()
        except Exception:
            pass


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
        # PG 模式只读连接走 autocommit，避免长事务快照；SQLite 忽略该参数语义
        conn = db.conn(autocommit=True)
        _local.conn = conn
        _local.path = path
    return conn


def table_set(ttl=30.0):
    """全部表名集合（缓存 ttl 秒）。建表后可调 invalidate_table_set()。"""
    try:
        from .. import db as _db
        path = (_path_key(), _db.schema_generation())
    except Exception:
        path = (_path_key(), 0)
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
        p = _path_key()
        for k in [k for k in _table_sets if k[0] == p]:
            _table_sets.pop(k, None)


class TTLCache:
    """按 DB 路径隔离的 TTL 缓存。get(key) 未命中/过期返回 None。"""

    def __init__(self, ttl=30.0):
        self.ttl = ttl
        self._data = {}  # (path, key) -> (expires_at, value)

    def _scoped(self, key):
        # 按库身份 + schema 代次隔离：换库/恢复/测试隔离后旧缓存不串扰
        try:
            from .. import db as _db
            gen = _db.schema_generation()
        except Exception:
            gen = 0
        return (_path_key(), gen, key)

    def get(self, key):
        hit = self._data.get(self._scoped(key))
        if hit and hit[0] > time.monotonic():
            return hit[1]
        return None

    def set(self, key, value):
        with _lock:
            self._data[self._scoped(key)] = (time.monotonic() + self.ttl, value)
        return value

    def invalidate(self, key=None):
        path = _path_key()
        with _lock:
            if key is None:
                self._data = {k: v for k, v in self._data.items() if k[0] != path}
            else:
                self._data.pop(self._scoped(key), None)
