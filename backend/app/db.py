
import sqlite3, json, re, threading
from .config import db_path, database_url, is_postgres, db_identity

_schema_lock = threading.Lock()
_schema_ready_paths = set()

# ---------------------------------------------------------------------------
# 企业级数据层（enterprise-pg-demock）：PostgreSQL 为主存储，SQLite 本地兜底。
#
# 业务代码统一走 conn() + 原生 SQL（sqlite 方言书写）。PG 模式下由本适配层
# 翻译方言，业务 SQL 语义不改：
#   ? → %s（先转义字面 %）；INTEGER PRIMARY KEY [AUTOINCREMENT] → identity；
#   BOOLEAN DEFAULT 1/0 → TRUE/FALSE；REAL → DOUBLE PRECISION；
#   INSERT OR REPLACE → ON CONFLICT DO UPDATE（按注册表主键）；
#   INSERT OR IGNORE → ON CONFLICT DO NOTHING；
#   PRAGMA table_info → information_schema；其余 PRAGMA → 无操作；
#   sqlite_master → 同名视图（information_schema.tables 投影）；
#   json_extract(x,'$.a.b') → x::jsonb #>> '{a,b}'；
#   布尔列的 1/0 字面量与 int 参数 → TRUE/FALSE（注册表驱动）；
#   lastrowid → INSERT ... RETURNING id（identity 表）。
# 连接池：psycopg_pool.ConnectionPool（借用 psycopg3 官方池实现）。
# ---------------------------------------------------------------------------

try:
    import psycopg as _psycopg
    from psycopg_pool import ConnectionPool as _PgPool
    IntegrityError = _psycopg.errors.UniqueViolation
except Exception:  # pragma: no cover - psycopg 缺失时仅 SQLite 路径可用
    _psycopg = None
    _PgPool = None
    IntegrityError = sqlite3.IntegrityError

if not is_postgres():
    IntegrityError = sqlite3.IntegrityError

_pools = {}
_pools_lock = threading.Lock()
_registry = {}          # (identity, table) -> {"cols": [...], "pk": [...], "identity": col|None, "bool_cols": set}
_registry_lock = threading.Lock()


def _pool():
    url = database_url()
    cache_key = url
    with _pools_lock:
        p = _pools.get(cache_key)
        if p is None:
            if _PgPool is None:
                raise RuntimeError("已配置 DATABASE_URL 但 psycopg 不可用，请安装 psycopg[pool]")
            import os as _os
            def _int_env(name, default):
                try:
                    return max(1, int(_os.environ.get(name, default)))
                except (TypeError, ValueError):
                    return default
            # search_path 规范化：保证 public 在路径中（pgvector 类型/算子在
            # 扩展 schema，通常 public；仅业务 schema 时 vector 类型不可见）
            # prepare_threshold=None：禁用服务端预备语句。迁移期 ALTER TABLE
            # 增删列会改变结果集类型，池中连接缓存的计划随之失效并抛
            # FeatureNotSupported(cached plan must not change result type)
            # （coverage-gate #27 实测）。本应用查询以短查询为主，预备语句
            # 收益小、失效风险大，关掉换确定性。
            kwargs = {"autocommit": False, "prepare_threshold": None}
            try:
                from psycopg.conninfo import conninfo_to_dict, make_conninfo
                d = conninfo_to_dict(url)
                opts = d.get("options", "")
                m = re.search(r"search_path=([^\s]+)", opts)
                if m and "public" not in m.group(1).split(","):
                    d["options"] = opts.replace(
                        f"search_path={m.group(1)}",
                        f"search_path={m.group(1)},public")
                    url = make_conninfo(**d)
            except Exception:
                pass
            p = _PgPool(url, min_size=_int_env("CP_DB_POOL_MIN", 2),
                        max_size=_int_env("CP_DB_POOL_MAX", 20),
                        timeout=float(_os.environ.get("CP_DB_POOL_TIMEOUT_S", 30) or 30),
                        open=True, kwargs=kwargs)
            _pools[cache_key] = p
        return p


def close_pools():
    """关闭全部 PG 连接池（测试隔离/进程退出用）。"""
    with _pools_lock:
        for p in _pools.values():
            try:
                p.close()
            except Exception:
                pass
        _pools.clear()


class _Row(tuple):
    """sqlite3.Row 兼容行：支持下标与列名访问、keys()。"""

    def __new__(cls, values, cols):
        obj = super().__new__(cls, values)
        obj._cols = cols
        return obj

    def __getitem__(self, key):
        if isinstance(key, str):
            return super().__getitem__(self._cols.index(key))
        return super().__getitem__(key)

    def keys(self):
        return list(self._cols)

    def get(self, key, default=None):
        try:
            return self[key]
        except (ValueError, IndexError):
            return default


class _PgCursor:
    def __init__(self, raw, owner=None):
        self._raw = raw
        # 持有 _PgConn 引用：游标存活期间连接不得被 __del__ 提前归还池
        # （否则池可能把仍在使用的连接发给另一线程）
        self._owner = owner
        self._pending = None
        self.lastrowid = None
        self._cols = None

    @property
    def rowcount(self):
        return self._raw.rowcount

    @property
    def description(self):
        return self._raw.description

    def _wrap(self, row):
        if row is None:
            return None
        if self._cols is None:
            self._cols = [d.name for d in self._raw.description] if self._raw.description else []
        return _Row(row, self._cols)

    def fetchone(self):
        if self._pending is not None:
            row, self._pending = self._pending, None
            return self._wrap(row)
        return self._wrap(self._raw.fetchone())

    def fetchall(self):
        rows = self._raw.fetchall()
        if self._pending is not None:
            rows = [self._pending] + list(rows)
            self._pending = None
        return [self._wrap(r) for r in rows]

    def fetchmany(self, size=None):
        rows = self._raw.fetchmany(size) if size else self._raw.fetchmany()
        return [self._wrap(r) for r in rows]

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        try:
            self._raw.close()
        except Exception:
            pass


class _PgConn:
    """sqlite3.Connection 兼容包装（execute/executescript/commit/close/cursor）。"""

    def __init__(self, raw, pool, autocommit=False):
        self._raw = raw
        self._pool = pool
        self._closed = False
        if autocommit:
            raw.autocommit = True

    def cursor(self):
        return _PgCursor(self._raw.cursor(), owner=self)

    def execute(self, sql, params=()):
        cur = _PgCursor(self._raw.cursor(), owner=self)
        _pg_execute(cur, sql, tuple(params) if params else ())
        return cur

    def executescript(self, script):
        cur = _PgCursor(self._raw.cursor(), owner=self)
        for stmt in _split_script(script):
            _pg_execute(cur, stmt, ())
        return cur

    def executemany(self, sql, seq):
        cur = _PgCursor(self._raw.cursor(), owner=self)
        for params in seq:
            _pg_execute(cur, sql, tuple(params))
        return cur

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if not self._raw.autocommit:
                self._raw.rollback()
        except Exception:
            pass
        self._pool.putconn(self._raw)

    def __del__(self):
        # 业务代码异常路径未 close 时兜底归还连接，防连接池耗尽
        try:
            self.close()
        except Exception:
            pass


# ---- 方言翻译 ----

_CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"']?(\w+)[\"']?\s*\((.*)\)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL)
_INSERT_RE = re.compile(
    r"^\s*INSERT\s+(OR\s+(REPLACE|IGNORE)\s+)?INTO\s+[\"']?(\w+)[\"']?\s*(\(([^)]*)\))?\s*VALUES\s*(.*)$",
    re.IGNORECASE | re.DOTALL)
_UPDATE_SET_RE = re.compile(r"^\s*UPDATE\s+[\"']?(\w+)[\"']?\s+SET\s+(.*?)(?:\s+WHERE\s+.*)?$",
                            re.IGNORECASE | re.DOTALL)


def _split_top(text, sep=","):
    parts, depth, cur, in_str = [], 0, "", False
    for ch in text:
        if ch == "'":
            in_str = not in_str
        if not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == sep and depth == 0:
                parts.append(cur)
                cur = ""
                continue
        cur += ch
    if cur.strip():
        parts.append(cur)
    return [p.strip() for p in parts]


def _split_script(script):
    stmts, buf = [], ""
    for line in script.splitlines():
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            if buf.strip().strip(";"):
                stmts.append(buf.strip())
            buf = ""
    if buf.strip().strip(";"):
        stmts.append(buf.strip())
    return stmts


def _register_table(table, body):
    cols, pk, identity, bool_cols, uniques = [], [], None, set(), []
    for part in _split_top(body):
        up = part.upper()
        m = re.match(r"^[\"']?(\w+)[\"']?[\s(]+(.*)$", part, re.DOTALL)
        if not m:
            continue
        name, rest = m.group(1), m.group(2)
        if name.upper() in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
            pm = re.search(r"\(([^)]*)\)", part)
            ucols = [c.strip().strip("\"'") for c in pm.group(1).split(",")] if pm else []
            if name.upper() == "PRIMARY":
                pk = ucols
            elif name.upper() == "UNIQUE" and ucols:
                uniques.append(ucols)
            continue
        cols.append(name)
        if "PRIMARY KEY" in up:
            pk = [name]
            if "INTEGER" in up or "INT" in up:
                identity = name
        elif re.search(r"\bUNIQUE\b", up):
            uniques.append([name])
        if up.startswith("BOOLEAN") or " BOOLEAN" in up:
            bool_cols.add(name)
    with _registry_lock:
        _registry[(db_identity(), schema_generation(), table)] = {
            "cols": cols, "pk": pk, "identity": identity,
            "bool_cols": bool_cols, "uniques": uniques}


_registry_negative = {}  # key -> monotonic ts（非表名负缓存，防 CTE 别名反复打 information_schema）


def _registry_for(table, raw_cursor=None):
    key = (db_identity(), schema_generation(), table)
    with _registry_lock:
        hit = _registry.get(key)
    if hit:
        return hit
    if raw_cursor is None:
        return None
    import time as _time
    with _registry_lock:
        neg_ts = _registry_negative.get(key)
    if neg_ts is not None and _time.monotonic() - neg_ts < 30.0:
        return None
    raw_cursor.execute(
        "SELECT column_name, data_type, is_identity FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
        (table,))
    rows = raw_cursor.fetchall()
    if not rows:
        with _registry_lock:
            _registry_negative[key] = _time.monotonic()
        return None
    cols = [r[0] for r in rows]
    bool_cols = {r[0] for r in rows if r[1] == "boolean"}
    identity = next((r[0] for r in rows if r[2] == "YES"), None)
    raw_cursor.execute(
        "SELECT kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
        "AND tc.table_schema = kcu.table_schema "
        "WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = current_schema() "
        "AND tc.table_name = %s ORDER BY kcu.ordinal_position", (table,))
    pk = [r[0] for r in raw_cursor.fetchall()]
    raw_cursor.execute(
        "SELECT tc.constraint_name, kcu.column_name FROM information_schema.table_constraints tc "
        "JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name "
        "AND tc.table_schema = kcu.table_schema "
        "WHERE tc.constraint_type = 'UNIQUE' AND tc.table_schema = current_schema() "
        "AND tc.table_name = %s ORDER BY tc.constraint_name, kcu.ordinal_position", (table,))
    uniques_map = {}
    for cname, col in raw_cursor.fetchall():
        uniques_map.setdefault(cname, []).append(col)
    info = {"cols": cols, "pk": pk, "identity": identity, "bool_cols": bool_cols,
            "uniques": list(uniques_map.values())}
    with _registry_lock:
        _registry[key] = info
    return info


def _translate_ddl(sql):
    m = _CREATE_RE.match(sql.strip())
    if m:
        _register_table(m.group(1), m.group(2))
    sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
                 "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY(?!\s+AUTOINCREMENT)",
                 "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"BOOLEAN\s+DEFAULT\s+1\b", "BOOLEAN DEFAULT TRUE", sql, flags=re.I)
    sql = re.sub(r"BOOLEAN\s+DEFAULT\s+0\b", "BOOLEAN DEFAULT FALSE", sql, flags=re.I)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql, flags=re.I)
    return sql


_bool_union_cache = {}


def _bool_fix(sql, params, raw_cursor):
    """布尔列 1/0 字面量与 int 参数 → TRUE/FALSE（users 等布尔表）。"""
    bool_names = set()
    # CTE 名是语句内别名不是表：排除后不触发注册表探测
    # （原实现每条 CTE 语句对别名打 3 条 information_schema 查询）
    _cte_names = {m.lower() for m in re.findall(
        r"(?:\bWITH|,)\s+\"?(\w+)\"?\s+AS\s*\(", sql, re.I)}
    # 先按语句涉及的表懒加载注册表（代次切换后注册表为空时也能命中）
    for _t in re.findall(r"\b(?:FROM|UPDATE|INTO|JOIN)\s+\"?(\w+)\"?", sql, re.I):
        if _t.lower() in _cte_names:
            continue
        _info = _registry_for(_t.lower(), raw_cursor)
        if _info:
            bool_names |= _info["bool_cols"]
    _ident = db_identity()
    _gen = schema_generation()
    with _registry_lock:
        _ukey = (_ident, _gen, len(_registry))
        _union = _bool_union_cache.get(_ukey)
        if _union is None:
            _union = frozenset().union(*(
                info["bool_cols"] for (ident, _g, _t), info
                in _registry.items()
                if ident == _ident and _g == _gen)) if _registry else frozenset()
            _bool_union_cache.clear()
            _bool_union_cache[_ukey] = _union
    bool_names |= _union
    if not bool_names:
        # 注册表未覆盖时按 users 表兜底探测
        info = _registry_for("users", raw_cursor)
        if info:
            bool_names = set(info["bool_cols"])
    if not bool_names:
        return sql, params
    params = list(params)
    # INSERT 位置映射
    m = _INSERT_RE.match(sql)
    if m:
        table = m.group(3)
        info = _registry_for(table, raw_cursor)
        if info and info["bool_cols"]:
            cols = ([c.strip().strip("\"'") for c in m.group(5).split(",")]
                    if m.group(5) else list(info["cols"]))
            values_part = m.group(6)
            vm = re.match(r"^\s*\((.*)\)\s*(.*)$", values_part, re.DOTALL)
            if vm:
                tokens = _split_top(vm.group(1))
                qpos = [i for i, t in enumerate(tokens) if t.strip() == "?"]
                # 参数全局序号：VALUES 前的 ? 不存在，序号即 qpos 顺序
                for idx, tok in enumerate(tokens):
                    if idx < len(cols) and cols[idx] in info["bool_cols"]:
                        t = tok.strip()
                        if t == "1":
                            tokens[idx] = "TRUE"
                        elif t == "0":
                            tokens[idx] = "FALSE"
                        elif t == "?":
                            pi = qpos.index(idx)
                            if pi < len(params) and isinstance(params[pi], int) \
                                    and not isinstance(params[pi], bool):
                                params[pi] = bool(params[pi])
                sql = sql[:m.start(6)] + "(" + ",".join(tokens) + ")" + vm.group(2)
                return sql, tuple(params)
    # UPDATE SET col=1/0/? 与 WHERE col=1/0
    for name in bool_names:
        sql = re.sub(rf"\b{name}\s*=\s*1\b", f"{name}=TRUE", sql)
        sql = re.sub(rf"\b{name}\s*=\s*0\b", f"{name}=FALSE", sql)
        sql = re.sub(rf"\b{name}\s*<>\s*1\b", f"{name}<>TRUE", sql)
        sql = re.sub(rf"\b{name}\s*<>\s*0\b", f"{name}<>FALSE", sql)
        sql = re.sub(rf"\b{name}\s*!=\s*1\b", f"{name}<>TRUE", sql)
        sql = re.sub(rf"\b{name}\s*!=\s*0\b", f"{name}<>FALSE", sql)
    um = _UPDATE_SET_RE.match(sql)
    if um:
        info = _registry_for(um.group(1), raw_cursor)
        if info and info["bool_cols"]:
            assigns = _split_top(um.group(2))
            qcount = 0
            for a in assigns:
                am = re.match(r"^[\"']?(\w+)[\"']?\s*=\s*(.+)$", a, re.DOTALL)
                if not am:
                    continue
                if am.group(2).strip() == "?":
                    if am.group(1) in info["bool_cols"] and qcount < len(params) \
                            and isinstance(params[qcount], int) \
                            and not isinstance(params[qcount], bool):
                        params[qcount] = bool(params[qcount])
                    qcount += 1
                else:
                    qcount += a.count("?")
    return sql, tuple(params)


def _translate_insert(sql, raw_cursor):
    m = _INSERT_RE.match(sql)
    if not m:
        return sql
    mode, table = m.group(2), m.group(3)
    cols_part, values_part = m.group(4), m.group(6)
    info = _registry_for(table, raw_cursor)
    if mode and mode.upper() == "IGNORE":
        sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
        if "ON CONFLICT" not in sql.upper():
            sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        return sql
    if mode and mode.upper() == "REPLACE":
        sql = re.sub(r"INSERT\s+OR\s+REPLACE\s+INTO", "INSERT INTO", sql, flags=re.I)
        if info and (info["pk"] or info.get("uniques")):
            cols = ([c.strip().strip("\"'") for c in m.group(5).split(",")]
                    if m.group(5) else list(info["cols"]))
            # SQLite REPLACE 对任一唯一约束冲突都替换；PG 需指定仲裁约束：
            # 优先选被 INSERT 列完整覆盖的非主键唯一集，其次主键。
            arbiter = None
            for uq in info.get("uniques", []):
                if uq and all(c in cols for c in uq):
                    arbiter = uq
                    break
            if arbiter is None and info["pk"]:
                arbiter = info["pk"]
            if arbiter:
                non_arb = [c for c in cols if c not in arbiter]
                target = ",".join(arbiter)
                if non_arb:
                    sets = ",".join(f"{c}=EXCLUDED.{c}" for c in non_arb)
                    sql = sql.rstrip().rstrip(";") + f" ON CONFLICT ({target}) DO UPDATE SET {sets}"
                else:
                    sql = sql.rstrip().rstrip(";") + f" ON CONFLICT ({target}) DO NOTHING"
        return sql
    return sql


def _pg_execute(cur, sql, params):
    raw = cur._raw
    s = sql.strip()
    up = s.upper()
    if up.startswith("PRAGMA"):
        pm = re.match(r"PRAGMA\s+table_info\(\s*['\"]?(\w+)['\"]?\s*\)", s, re.I)
        if pm:
            raw.execute(
                "SELECT ordinal_position-1 AS cid, column_name AS name, data_type AS type, "
                "0 AS \"notnull\", NULL AS dflt_value, 0 AS pk FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s "
                "ORDER BY ordinal_position", (pm.group(1),))
            return
        if "PAGE_COUNT" in up:
            raw.execute("SELECT pg_database_size(current_database())/8192 AS page_count")
            return
        if "PAGE_SIZE" in up:
            raw.execute("SELECT 8192 AS page_size")
            return
        raw.execute("SELECT 1")
        return
    # SQLite 日期函数翻译：date(datetime(x,'+8 hours')) → 上海时区日期文本；
    # date(x) → UTC 日期文本（与 SQLite date() 对 ISO 文本的口径一致）
    s = re.sub(r"date\(\s*datetime\(\s*([\w.]+)\s*,\s*'([+-]?\d+)\s+(hours?|days?|minutes?)'\s*\)\s*\)",
               r"to_char((\1::timestamptz + interval '\2 \3') AT TIME ZONE 'UTC', 'YYYY-MM-DD')",
               s, flags=re.I)
    s = re.sub(r"datetime\(\s*([\w.]+)\s*,\s*'([+-]?\d+)\s+(hours?|days?|minutes?)'\s*\)",
               r"(\1::timestamptz + interval '\2 \3')", s, flags=re.I)
    s = re.sub(r"\bdate\(\s*([\w.]+)\s*\)",
               r"to_char(\1::timestamptz AT TIME ZONE 'UTC', 'YYYY-MM-DD')",
               s, flags=re.I)
    s = re.sub(r"datetime\(\s*'now'\s*\)",
               "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')", s, flags=re.I)
    s = re.sub(r"\bdate\(\s*'now'\s*\)",
               "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD')", s, flags=re.I)
    # ON CONFLICT DO UPDATE 自引用列须限定表名（PG 歧义列；SQLite 宽容）
    if "ON CONFLICT" in up and "DO UPDATE" in up:
        _tm = re.match(r"\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+\"?(\w+)\"?", s, re.I)
        if _tm:
            _t = _tm.group(1)
            def _qual(m):
                col, rhs = m.group(1), m.group(2)
                if rhs.upper() == "EXCLUDED":
                    return m.group(0)
                return f"{col}={_t}.{rhs}{m.group(3)}"
            s = re.sub(r"\b(\w+)\s*=\s*(\w+)(\s*[-+*/])", _qual, s)
    if up.startswith("CREATE TABLE"):
        s = _translate_ddl(s)
    elif up.startswith("ALTER TABLE"):
        s = re.sub(r"BOOLEAN\s+DEFAULT\s+1\b", "BOOLEAN DEFAULT TRUE", s, flags=re.I)
        s = re.sub(r"BOOLEAN\s+DEFAULT\s+0\b", "BOOLEAN DEFAULT FALSE", s, flags=re.I)
        s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s, flags=re.I)
    # json_extract → jsonb 路径
    def _je(m):
        expr, path = m.group(1).strip(), m.group(2)
        keys = [k for k in path.lstrip("$.").split(".") if k]
        if len(keys) == 1:
            return f"(({expr})::jsonb ->> '{keys[0]}')"
        return f"(({expr})::jsonb #>> '{{{','.join(keys)}}}')"
    s = re.sub(r"json_extract\(\s*([^,()]+(?:\([^)]*\))?)\s*,\s*'(\$[^']*)'\s*\)", _je, s)
    s, params = _bool_fix(s, params, raw)
    s = _translate_insert(s, raw)
    # lastrowid 支持：identity 表 INSERT 追加 RETURNING
    returning = False
    im = _INSERT_RE.match(s)
    if im and "RETURNING" not in s.upper():
        info = _registry_for(im.group(3), raw)
        if info and info["identity"]:
            s = s.rstrip().rstrip(";") + f" RETURNING {info['identity']}"
            returning = True
    # 占位符：先转义字面 %，再 ? → %s
    s = s.replace("%", "%%").replace("?", "%s")
    raw.execute(s, params if params else None)
    cur._cols = None
    if returning:
        row = raw.fetchone()
        cur._pending = row
        cur.lastrowid = row[0] if row else None


_INDEXES = [
    ("trace_events", "run_id, seq"), ("evidence", "created_at"),
    ("imports", "created_at"), ("analysis_runs", "status, created_at"),
    ("runs", "created_at"), ("tickets", "created_at"),
    ("audit_log", "created_at"), ("sessions", "user_id"),
    ("product_cache", "expires_at"), ("tasks", "status"),
    ("automation_logs", "started_at"), ("backups", "created_at"),
    ("orders", "created_at"), ("orders", "status"),
    ("loop_runs", "status, created_at"), ("pipeline_runs", "status"),
    ("playbooks", "scene, market"), ("cases", "created_at"),
    ("reports", "report_date"), ("proposals", "status"),
    ("trace_scores", "run_id"), ("eval_runs", "created_at"),
    ("users", "username"), ("users", "email"),
    ("inventory_logs", "created_at"), ("reviews", "created_at"),
    ("sales_records", "created_at"), ("watchlist_items", "created_at"),
    ("tc_tasks", "status"), ("gap_notifications", "created_at"),
    ("asset_versions", "asset_type, asset_id"), ("support_policies", "created_at"),
]


_indexes_done = {}  # (identity, generation) -> 已建索引名集合


def _create_indexes(c):
    """按端点访问模式建索引（幂等；表不存在时跳过，模块懒建表后由
    ensure_indexes_for 在建表点补建——此处覆盖核心表与已存在表）。

    按 (库身份, schema 代次) 缓存已建索引：同一代次内重复调用只补建
    新出现表的索引，避免每模块每请求重跑 30 条 CREATE INDEX + 逐条提交
    （PG 测试全量慢的主因之一）。单条失败用 SAVEPOINT 隔离，不连带回滚。
    """
    key = (db_identity(), schema_generation())
    done = _indexes_done.setdefault(key, set())
    existing = _existing_tables(c)
    pending = []
    for table, cols in _INDEXES:
        name = "idx_" + table + "_" + re.sub(r"\W+", "_", cols).strip("_")
        if name in done or table not in existing:
            continue
        pending.append((name, table, cols))
    if not pending:
        return
    # psycopg 对事务控制语句不自动 BEGIN：先 SELECT 1 开启事务，
    # 否则 SAVEPOINT 在事务块外报错、隔离失效
    try:
        c.execute("SELECT 1")
    except Exception:
        pass
    created = []
    for name, table, cols in pending:
        try:
            c.execute("SAVEPOINT cp_idx")
            c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({cols})")
            c.execute("RELEASE SAVEPOINT cp_idx")
            created.append(name)
        except Exception:
            try:
                c.execute("ROLLBACK TO SAVEPOINT cp_idx")
                c.execute("RELEASE SAVEPOINT cp_idx")
            except Exception:
                try:
                    c.rollback()
                    c.execute("SELECT 1")
                    created = []  # 整事务回滚：已建索引一并撤销，待下轮补建
                except Exception:
                    pass
    try:
        c.commit()
        done.update(created)  # 提交成功后才记账，防回滚后误记已建
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass


_wal_ready_paths = set()
_wal_lock = threading.Lock()


def _ensure_wal(c, path):
    """每库每进程只切一次 WAL（模式持久化在库文件头）。

    journal_mode 切换需要独占锁：每连接重复执行会在并发写（后台线程/
    测试间残留线程写新库）时报 database is locked（CI coverage #10 与
    SQLite CI #61-#65 的 setup error 根因）。先设 busy_timeout 再切换，
    locked 时短重试，成功后本进程内同路径连接跳过。
    """
    if path in _wal_ready_paths:
        return
    with _wal_lock:
        if path in _wal_ready_paths:
            return
        import time as _time
        for attempt in range(50):
            try:
                c.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as e:
                if "locked" not in str(e).lower() or attempt == 49:
                    raise
                _time.sleep(0.1)
        _wal_ready_paths.add(path)


def conn(autocommit=False):
    if is_postgres():
        pool = _pool()
        raw = pool.getconn()
        c = _PgConn(raw, pool, autocommit=autocommit)
        _ensure_schema(c)
        return c
    c = sqlite3.connect(str(db_path()), check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    # busy_timeout 必须先于 journal_mode：切换 WAL 需要独占锁，
    # 无 busy 等待时并发写直接报 database is locked
    c.execute("PRAGMA busy_timeout=30000")
    _ensure_wal(c, str(db_path()))
    from .config import profile as _profile
    if _profile() == "test":
        # 测试库为临时文件：NORMAL 同步足够且显著减少 fsync 等待；
        # 生产/开发保持 SQLite 默认 FULL 耐久口径不变
        c.execute("PRAGMA synchronous=NORMAL")
    _ensure_schema(c)
    return c

_CORE_TABLES = frozenset({
    "runs", "tickets", "imports", "source_status", "evidence",
    "analysis_runs", "trace_events", "artifacts", "playbooks",
    "product_cache", "pipeline_runs", "tool_idempotency",
    "tool_result_cache", "structured_counters", "automation_logs",
    "reports", "proposals", "cases", "eval_metrics_history", "users",
    "sessions", "audit_log", "tasks", "scheduler_state", "backups",
})

_schema_generations = {}


_schema_verified_at = {}


def bump_schema_generation():
    """递增当前库 schema 代次（测试 TRUNCATE 隔离后调用，使模块懒建表/
    种子与内存缓存按代次失效重跑）。"""
    path = db_identity()
    _schema_generations[path] = _schema_generations.get(path, 0) + 1
    _schema_verified_at.clear()
    return _schema_generations[path]


def schema_generation():
    """当前 DB 的 schema 代次：每次（重）建核心 schema 时递增。

    模块级 schema_once 缓存以此为键的一部分：DB 文件被重建/表被删后
    代次变化，模块建表自动重跑，杜绝「缓存命中但表不存在」。
    """
    return _schema_generations.get(db_identity(), 0)


def _existing_tables(c):
    try:
        return {r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return set()


def _core_tables_present(c):
    """核心表全集是否齐备（定向查询：只查核心表名，替代全表清单扫描）。"""
    names = sorted(_CORE_TABLES)
    marks = ",".join("?" * len(names))
    try:
        rows = c.execute(
            f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({marks})",
            tuple(names)).fetchall()
        return len(rows) == len(names)
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return False


def _migrated_columns_present(c):
    """增量列是否齐备（source_status TTL 列为哨兵，与 _migrate_columns 对齐）。"""
    try:
        cols = {r[1] for r in c.execute(
            "PRAGMA table_info(source_status)").fetchall()}
        return {"last_ok_at", "last_count",
                "last_latency_ms", "last_error"} <= cols
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return False


def _schema_intact_pg(c):
    """PG 快路径单查询实查：核心表全集 + 增量哨兵列（pg_catalog）。

    原实现每 conn() 两条 information_schema 查询（sqlite_master 视图
    + PRAGMA 翻译），information_schema 视图联表重、并发负载下单次
    conn() 校验达数十毫秒，一轮运行 800+ 次 conn() 放大为数秒。
    合并为一条 pg_catalog 定向查询，实查语义不变（外部 DDL 仍即时
    发现并自愈，test_schema_recovery 口径不变）。
    """
    names = ",".join(f"'{n}'" for n in sorted(_CORE_TABLES))
    try:
        row = c.execute(
            "SELECT (SELECT count(*) FROM pg_catalog.pg_tables"
            " WHERE schemaname = current_schema()"
            f" AND tablename IN ({names})) AS t,"
            " (SELECT count(*) FROM pg_catalog.pg_attribute a"
            " JOIN pg_catalog.pg_class cl ON cl.oid = a.attrelid"
            " JOIN pg_catalog.pg_namespace n"
            " ON n.oid = cl.relnamespace"
            " WHERE n.nspname = current_schema()"
            " AND cl.relname = 'source_status'"
            " AND a.attname IN ('last_ok_at','last_count',"
            "'last_latency_ms','last_error')"
            " AND NOT a.attisdropped) AS cols").fetchone()
        return int(row[0]) == len(_CORE_TABLES) and int(row[1]) == 4
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return False


def _ensure_schema(c):
    """幂等建表：连接即确保 schema 就绪（全新环境/CI 无需先调 init_db）。

    根治 CI 偶发 setup error（no such table: playbooks）：不再以单表
    存在性+路径缓存判定就绪，而是校验核心表全集；任一缺失即重跑
    幂等建表（部分 schema、文件重建、executescript 中途中断均可恢复）。
    """
    path = db_identity()
    # 核心表全集实查自愈（外部 DDL 无代次信号，test_schema_recovery
    # 语义）：实查结果短 TTL 缓存（2s）——一轮运行 700+ 次 conn()
    # 逐次实查在并发负载下放大为数秒；TTL 内外部 DDL 最多迟 2s
    # 被发现，init_db()/代次递增强制立即实查（恢复路径不走缓存）。
    # 增量列同理实查：表齐备但列缺失（旧库/迁移库）也要自愈补列。
    if path in _schema_ready_paths:
        import time as _time
        _vkey = (path, schema_generation())
        _vts = _schema_verified_at.get(_vkey)
        if _vts is not None and _time.monotonic() - _vts < 2.0:
            return
        _intact = (_schema_intact_pg(c) if is_postgres() else
                   (_core_tables_present(c)
                    and _migrated_columns_present(c)))
        if _intact:
            _schema_verified_at[_vkey] = _time.monotonic()
            return
    with _schema_lock:
        # PG 多进程（xdist workers/多实例）并发建表会撞 pg_type 唯一约束
        # （CREATE OR REPLACE VIEW / CREATE TABLE IF NOT EXISTS 竞态）：
        # 用专用短连接持会话级 advisory lock 跨进程串行化 DDL 段；
        # 不用池连接持锁（池会话复用会泄漏锁、阻塞其他进程）。
        _lock_conn = None
        if is_postgres():
            _lock_conn = _psycopg.connect(database_url(), autocommit=True)
            _lock_conn.execute(
                "SELECT pg_advisory_lock(hashtext('cp_ensure_schema'))")
        try:
            if is_postgres():
                c.execute(
                    "CREATE OR REPLACE VIEW sqlite_master AS "
                    "SELECT table_name AS name, 'table' AS type, NULL::text AS sql "
                    "FROM information_schema.tables WHERE table_schema = current_schema()")
                c.commit()
            if _core_tables_present(c):
                # 核心表齐备不等于列齐备：SQLite→PG 迁移库/旧库可能缺增量列
                # （source_status.last_latency_ms 等），迁移段必须照跑，
                # 否则 set_source_status 等查询直接报错并拖垮连接池。
                _migrate_columns(c)
                _schema_ready_paths.add(path)
                return
            _create_schema(c)
            if is_postgres():
                _create_indexes(c)
                _ensure_pgvector(c)
            missing = _CORE_TABLES - _existing_tables(c)
            if missing:
                # 建表脚本幂等：再跑一次仍缺失则诚实报错，不带病返回
                _create_schema(c)
                missing = _CORE_TABLES - _existing_tables(c)
                if missing:
                    raise RuntimeError(
                        f"核心表建表后仍缺失: {sorted(missing)}")
            _schema_generations[path] = _schema_generations.get(path, 0) + 1
            _schema_ready_paths.add(path)
        finally:
            if _lock_conn is not None:
                try:
                    _lock_conn.execute(
                        "SELECT pg_advisory_unlock(hashtext('cp_ensure_schema'))")
                except Exception:
                    pass
                try:
                    _lock_conn.close()
                except Exception:
                    pass

def _ensure_pgvector(c):
    """pgvector 知识向量表（扩展可用时建表+索引；不可用诚实跳过，检索走 numpy 兜底）。"""
    try:
        c.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        c.execute(
            "CREATE TABLE IF NOT EXISTS knowledge_vectors("
            "doc_id BIGINT PRIMARY KEY, content_hash TEXT, embedding vector(512), updated_at TEXT)")
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_knowledge_vectors_hnsw "
            "ON knowledge_vectors USING hnsw (embedding vector_cosine_ops)")
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass

def pgvector_available():
    if not is_postgres():
        return False
    try:
        c = conn()
        r = c.execute(
            "SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone()
        ok = bool(r) and bool(c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='knowledge_vectors'").fetchone())
        c.close()
        return ok
    except Exception:
        return False

def init_db():
    # 显式初始化强制实查（绕过 2s 实查缓存）：部分 schema/外部
    # DDL 后的恢复入口，语义与逐 conn 实查一致。
    _schema_verified_at.clear()
    c = conn()
    c.close()

def _create_schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, thread_id TEXT, goal TEXT, status TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT, record_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS source_status(id TEXT PRIMARY KEY, status TEXT, last_checked TEXT, detail TEXT, last_latency_ms REAL, last_error TEXT);
    CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY AUTOINCREMENT, record_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS analysis_runs(id TEXT PRIMARY KEY, question TEXT, market TEXT, status TEXT, parent_id TEXT, payload_json TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS trace_events(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, seq INTEGER, event_type TEXT, agent TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, owner_type TEXT, owner_id TEXT, stage TEXT, kind TEXT, status TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS playbooks(id INTEGER PRIMARY KEY AUTOINCREMENT, scene TEXT, title TEXT, steps_json TEXT, source_url TEXT, source_type TEXT, market TEXT, evidence TEXT, origin TEXT, keywords_json TEXT, created_at TEXT, UNIQUE(title, source_url));
    CREATE TABLE IF NOT EXISTS product_cache(cache_key TEXT PRIMARY KEY, keyword TEXT, platform TEXT, payload_json TEXT, fetched_at TEXT, expires_at TEXT);
    CREATE TABLE IF NOT EXISTS pipeline_runs(id TEXT PRIMARY KEY, category TEXT, market TEXT, budget_cny REAL, status TEXT, current_gate TEXT, thread_id TEXT, payload_json TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS tool_idempotency(idem_key TEXT PRIMARY KEY, tool_name TEXT, result_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tool_result_cache(cache_key TEXT PRIMARY KEY, tool_name TEXT, result_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS structured_counters(schema_name TEXT PRIMARY KEY, total INTEGER, first_failures INTEGER, repaired INTEGER, final_failures INTEGER, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS automation_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, started_at TEXT, finished_at TEXT, status TEXT, detail_json TEXT);
    CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, kind TEXT, report_date TEXT, markdown TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, title TEXT, pattern TEXT, detail_json TEXT, auto_eval_json TEXT, status TEXT, created_at TEXT, decided_at TEXT, decided_by TEXT);
    CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, analysis_id TEXT, question TEXT, keyword TEXT, keywords_json TEXT, conclusion TEXT, verdict TEXT, confidence REAL, created_at TEXT);
    CREATE TABLE IF NOT EXISTS eval_metrics_history(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, metrics_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, username TEXT UNIQUE, hashed_password TEXT, is_active BOOLEAN DEFAULT 1, is_superuser BOOLEAN DEFAULT 0, is_verified BOOLEAN DEFAULT 0, role TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER, created_at TEXT, expires_at TEXT, last_seen_at TEXT);
    CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, role TEXT, action TEXT, target_type TEXT, target_id TEXT, detail_json TEXT, ip TEXT, request_id TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tasks(task_id TEXT PRIMARY KEY, kind TEXT, status TEXT, meta_json TEXT, result_json TEXT, error TEXT, submitted_at TEXT, started_at TEXT, finished_at TEXT);
    CREATE TABLE IF NOT EXISTS scheduler_state(id INTEGER PRIMARY KEY CHECK(id=1), heartbeat_at TEXT, started_at TEXT, detail_json TEXT);
    CREATE TABLE IF NOT EXISTS backups(id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT, size_bytes INTEGER, kind TEXT, created_at TEXT, note TEXT);
    CREATE TABLE IF NOT EXISTS tool_smoke_results(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, tool_name TEXT, status TEXT, ok BOOLEAN, latency_ms INTEGER, error_kind TEXT, error_summary TEXT, detail TEXT, source TEXT, created_at TEXT);
    """)
    _migrate_columns(c)

def _migrate_columns(c):
    """旧库增量列迁移（幂等）：核心表齐备时也要跑，见 _ensure_schema。"""
    # 旧库增量迁移：source_status 增加 TTL 刷新所需列（已存在则跳过）
    cols = {r[1] for r in c.execute("PRAGMA table_info(source_status)").fetchall()}
    if "last_ok_at" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_ok_at TEXT")
    if "last_count" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_count INTEGER")
    if "last_latency_ms" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_latency_ms REAL")
    if "last_error" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_error TEXT")
    # users 表迁移：早期自研 schema（password_hash/disabled）→ fastapi-users 模型。
    # 旧哈希算法不兼容新 PasswordHelper，旧表改名留存、管理员由 env 重新引导。
    ucols = {r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()}
    if ucols and "hashed_password" not in ucols:
        c.execute("ALTER TABLE users RENAME TO users_legacy_v0")
        c.execute("CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, username TEXT UNIQUE, hashed_password TEXT, is_active BOOLEAN DEFAULT 1, is_superuser BOOLEAN DEFAULT 0, is_verified BOOLEAN DEFAULT 0, role TEXT, created_at TEXT)")
        c.execute("DELETE FROM sessions")
    # trace_events 可观测字段（v0.3 Langfuse 上报直接复用此 schema）
    tcols = {r[1] for r in c.execute("PRAGMA table_info(trace_events)").fetchall()}
    for col, typ in (("executor","TEXT"),("model","TEXT"),("duration_ms","INTEGER"),
                     ("tokens_in","INTEGER"),("tokens_out","INTEGER"),("cost_usd","REAL"),
                     ("cost_note","TEXT"),("node","TEXT")):
        if col not in tcols:
            c.execute(f"ALTER TABLE trace_events ADD COLUMN {col} {typ}")
    c.commit()  # 连接由 conn() 调用方持有并负责关闭，此处不 close

def save_run(run_id, thread_id, goal, status, payload, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO runs(run_id,thread_id,goal,status,payload_json,created_at) VALUES(?,?,?,?,?,?)",(run_id,thread_id,goal,status,json.dumps(payload,ensure_ascii=False),created_at)); c.commit(); c.close()

def get_run(run_id):
    c=conn(); r=c.execute("SELECT payload_json FROM runs WHERE run_id=?",(run_id,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

def list_runs():
    c=conn()
    rows=c.execute("SELECT run_id, goal, status, payload_json, created_at FROM runs ORDER BY created_at DESC").fetchall()
    c.close()
    out=[]
    for r in rows:
        try:
            item=json.loads(r[3]) if r[3] else {}
        except Exception:
            item={}
        if not isinstance(item, dict):
            item={}
        # 列字段兜底：统一 Agent 运行的 payload 可能不含旧团队运行键
        item.setdefault("run_id", r[0])
        item.setdefault("goal", r[1] or "")
        item.setdefault("status", r[2] or "")
        item.setdefault("created_at", r[4] or "")
        item.setdefault("engine_mode", item.get("engine_mode") or "agent")
        out.append(item)
    return out

def save_ticket(t):
    c=conn(); c.execute("INSERT OR REPLACE INTO tickets VALUES(?,?,?)",(t["id"],json.dumps(t,ensure_ascii=False),t["created_at"])); c.commit(); c.close()

def get_ticket(tid):
    c=conn(); r=c.execute("SELECT payload_json FROM tickets WHERE id=?",(tid,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

def list_tickets():
    c=conn(); rows=c.execute("SELECT payload_json FROM tickets ORDER BY created_at DESC").fetchall(); c.close()
    return [json.loads(r[0]) for r in rows]

def ticket_count():
    c=conn(); n=c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]; c.close(); return n

def add_import(source_name, record, created_at):
    c=conn(); c.execute("INSERT INTO imports(source_name,record_json,created_at) VALUES(?,?,?)",(source_name,json.dumps(record,ensure_ascii=False),created_at)); c.commit(); c.close()

def list_imports():
    c=conn(); rows=c.execute("SELECT record_json FROM imports ORDER BY id DESC").fetchall(); c.close()
    return [json.loads(r[0]) for r in rows]

def add_evidence(record, created_at):
    c=conn(); c.execute("INSERT INTO evidence(record_json,created_at) VALUES(?,?)",(json.dumps(record,ensure_ascii=False),created_at)); c.commit(); c.close()

def list_evidence():
    c=conn(); rows=c.execute("SELECT record_json FROM evidence ORDER BY id DESC").fetchall(); c.close()
    return [json.loads(r[0]) for r in rows]

def set_source_status(sid, status, last_checked, detail, last_ok_at=None, last_count=None,
                      last_latency_ms=None, last_error=None):
    c=conn()
    try:
        prev=c.execute("SELECT last_ok_at,last_count,last_latency_ms,last_error FROM source_status WHERE id=?",(sid,)).fetchone()
        if last_ok_at is None and prev: last_ok_at=prev[0]
        if last_count is None and prev: last_count=prev[1]
        if last_latency_ms is None and prev: last_latency_ms=prev[2]
        # last_error：成功（connected）清错；失败未显式给错时保留上次错误
        if last_error is None and status != "connected" and prev: last_error=prev[3]
        c.execute("INSERT OR REPLACE INTO source_status(id,status,last_checked,detail,last_ok_at,last_count,last_latency_ms,last_error) VALUES(?,?,?,?,?,?,?,?)",
                  (sid,status,last_checked,detail,last_ok_at,last_count,last_latency_ms,last_error)); c.commit()
    finally:
        # 异常路径也必须归还连接：靠 __del__ 兜底会在高并发下迟归还、
        # 耗尽连接池（2026-12-17 试用栈 PoolTimeout 事故）
        c.close()

def get_source_status():
    c=conn()
    try:
        rows=c.execute("SELECT * FROM source_status").fetchall()
    finally:
        c.close()
    return {r["id"]: dict(r) for r in rows}

# ---- v0.2: 商品缓存 ----
def cache_get(cache_key):
    c=conn(); r=c.execute("SELECT payload_json,expires_at FROM product_cache WHERE cache_key=?",(cache_key,)).fetchone(); c.close()
    if not r: return None
    return {"payload": json.loads(r[0]), "expires_at": r[1]}

def cache_set(cache_key, keyword, platform, payload, fetched_at, expires_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO product_cache VALUES(?,?,?,?,?,?)",
        (cache_key, keyword, platform, json.dumps(payload,ensure_ascii=False), fetched_at, expires_at)); c.commit(); c.close()

# ---- v0.2: 分析运行与轨迹 ----
def save_analysis(aid, question, market, status, parent_id, payload, created_at, updated_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO analysis_runs VALUES(?,?,?,?,?,?,?,?)",
        (aid,question,market,status,parent_id,json.dumps(payload,ensure_ascii=False),created_at,updated_at)); c.commit(); c.close()

def get_analysis(aid):
    c=conn(); r=c.execute("SELECT payload_json FROM analysis_runs WHERE id=?",(aid,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

def add_trace(run_id, seq, event_type, agent, payload, created_at, node=None, duration_ms=None,
              executor="rule", model="rule-engine", tokens_in=0, tokens_out=0, cost_usd=0.0, cost_note="rule_zero"):
    c=conn(); c.execute(
        "INSERT INTO trace_events(run_id,seq,event_type,agent,payload_json,created_at,executor,model,duration_ms,tokens_in,tokens_out,cost_usd,cost_note,node) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id,seq,event_type,agent,json.dumps(payload,ensure_ascii=False),created_at,
         executor,model,duration_ms,tokens_in,tokens_out,cost_usd,cost_note,node)); c.commit(); c.close()

def list_trace(run_id):
    c=conn(); rows=c.execute("SELECT seq,event_type,agent,payload_json,created_at,executor,model,duration_ms,tokens_in,tokens_out,cost_usd,cost_note,node FROM trace_events WHERE run_id=? ORDER BY seq",(run_id,)).fetchall(); c.close()
    return [{"seq":r[0],"event_type":r[1],"agent":r[2],"payload":json.loads(r[3]),"created_at":r[4],
             "executor":r[5],"model":r[6],"duration_ms":r[7],"tokens_in":r[8],"tokens_out":r[9],
             "cost_usd":r[10],"cost_note":r[11],"node":r[12]} for r in rows]

# ---- v0.2: 产物 ----
def save_artifact(aid, owner_type, owner_id, stage, kind, status, payload, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO artifacts(id,owner_type,owner_id,stage,kind,status,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (aid,owner_type,owner_id,stage,kind,status,json.dumps(payload,ensure_ascii=False),created_at)); c.commit(); c.close()

def list_artifacts(owner_type, owner_id):
    c=conn(); rows=c.execute("SELECT id,stage,kind,status,payload_json,created_at FROM artifacts WHERE owner_type=? AND owner_id=? ORDER BY created_at",(owner_type,owner_id)).fetchall(); c.close()
    return [{"id":r[0],"stage":r[1],"kind":r[2],"status":r[3],"payload":json.loads(r[4]),"created_at":r[5]} for r in rows]

# ---- v0.2: 知识库 playbook ----
def upsert_playbook(pb, created_at):
    c=conn()
    c.execute("INSERT OR REPLACE INTO playbooks(scene,title,steps_json,source_url,source_type,market,evidence,origin,keywords_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (pb.get("scene","general"), pb["title"], json.dumps(pb.get("steps",[]),ensure_ascii=False), pb.get("source_url",""),
         pb.get("source_type",""), pb.get("market","both"), pb.get("evidence",""), pb.get("origin","curated"),
         json.dumps(pb.get("keywords",[]),ensure_ascii=False), created_at))
    c.commit()
    r=c.execute("SELECT id FROM playbooks WHERE title=? AND source_url=?",(pb["title"],pb.get("source_url",""))).fetchone()
    c.close()
    return r[0] if r else None

def upsert_playbooks_bulk(items, created_at):
    """种子 playbooks 批量写入：单连接单事务（原逐条 conn+commit，
    每测试 setup 32 次往返；语义与逐条 upsert 一致）。"""
    if not items:
        return 0
    c = conn()
    try:
        for pb in items:
            params = (pb.get("scene","general"), pb["title"], json.dumps(pb.get("steps",[]),ensure_ascii=False), pb.get("source_url",""),
                 pb.get("source_type",""), pb.get("market","both"), pb.get("evidence",""), pb.get("origin","curated"),
                 json.dumps(pb.get("keywords",[]),ensure_ascii=False), created_at)
            # 双言兼容 upsert：冲突目标 (title,source_url) 次级唯一键
            # （INSERT OR REPLACE 的 PG 翻译只认主键，种子重跑会撞次级唯一）
            c.execute(
                "INSERT INTO playbooks(scene,title,steps_json,source_url,source_type,market,evidence,origin,keywords_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(title,source_url) DO UPDATE SET scene=excluded.scene,steps_json=excluded.steps_json,source_type=excluded.source_type,market=excluded.market,evidence=excluded.evidence,origin=excluded.origin,keywords_json=excluded.keywords_json,created_at=excluded.created_at",
                params)
        c.commit()
    finally:
        c.close()
    return len(items)

def _pb_row(r):
    return {"id":r["id"],"scene":r["scene"],"title":r["title"],"steps":json.loads(r["steps_json"] or "[]"),
            "source_url":r["source_url"],"source_type":r["source_type"],"market":r["market"],
            "evidence":r["evidence"],"origin":r["origin"],"keywords":json.loads(r["keywords_json"] or "[]"),
            "created_at":r["created_at"]}

def list_playbooks(limit=200):
    c=conn(); rows=c.execute("SELECT * FROM playbooks ORDER BY id LIMIT ?",(limit,)).fetchall(); c.close()
    return [_pb_row(r) for r in rows]

def playbook_count():
    c=conn(); n=c.execute("SELECT COUNT(*) FROM playbooks").fetchone()[0]; c.close(); return n

def search_playbooks(q="", scene="", market="", limit=20):
    c=conn(); rows=c.execute("SELECT * FROM playbooks ORDER BY id").fetchall(); c.close()
    items=[_pb_row(r) for r in rows]
    if scene: items=[p for p in items if p["scene"]==scene]
    if market and market not in ("all","both"):
        items=[p for p in items if p["market"] in (market,"both")]
    if q:
        terms=[t for t in q.replace("，"," ").replace(","," ").split() if t] or [q]
        scored=[]
        for p in items:
            hay=p["title"]+" "+" ".join(p["steps"])+" "+" ".join(p["keywords"])
            hits=sum(hay.count(t) for t in terms)
            if hits>0: scored.append((hits,p))
        scored.sort(key=lambda x: -x[0])
        items=[p for _,p in scored]
    return items[:limit]

# ---- v0.2: Pipeline ----
def save_pipeline(pid, category, market, budget_cny, status, current_gate, thread_id, payload, created_at, updated_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO pipeline_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
        (pid,category,market,budget_cny,status,current_gate,thread_id,json.dumps(payload,ensure_ascii=False),created_at,updated_at)); c.commit(); c.close()

def get_pipeline(pid):
    c=conn(); r=c.execute("SELECT payload_json FROM pipeline_runs WHERE id=?",(pid,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

# ---- v0.3 B组: 工具健壮性 / 结构化计数 / 自动化 / 提案 / 案例 ----
def next_trace_seq(run_id):
    c=conn(); r=c.execute("SELECT COALESCE(MAX(seq),0) FROM trace_events WHERE run_id=?",(run_id,)).fetchone(); c.close()
    return (r[0] or 0) + 1

def last_trace_at(run_id):
    """同运行最近一条轨迹的 created_at（供派生 duration_ms）。"""
    c=conn(); r=c.execute("SELECT created_at FROM trace_events WHERE run_id=? ORDER BY seq DESC LIMIT 1",(run_id,)).fetchone(); c.close()
    return r[0] if r else None

def cache_tool_result(cache_key, tool_name, result, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO tool_result_cache VALUES(?,?,?,?)",
        (cache_key, tool_name, json.dumps(result,ensure_ascii=False,default=str), created_at)); c.commit(); c.close()

def get_cached_tool_result(cache_key):
    c=conn(); r=c.execute("SELECT result_json,created_at FROM tool_result_cache WHERE cache_key=?",(cache_key,)).fetchone(); c.close()
    if not r: return None
    return {"result": json.loads(r[0]), "created_at": r[1]}

def get_idempotent_result(idem_key):
    c=conn(); r=c.execute("SELECT result_json FROM tool_idempotency WHERE idem_key=?",(idem_key,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

def save_idempotent_result(idem_key, tool_name, result, created_at):
    c=conn(); c.execute("INSERT OR IGNORE INTO tool_idempotency VALUES(?,?,?,?)",
        (idem_key, tool_name, json.dumps(result,ensure_ascii=False,default=str), created_at)); c.commit(); c.close()

def record_structured(schema_name, first_ok, repaired, final_ok, updated_at):
    c=conn()
    c.execute("INSERT INTO structured_counters(schema_name,total,first_failures,repaired,final_failures,updated_at) VALUES(?,1,?,?,?,?) "
              "ON CONFLICT(schema_name) DO UPDATE SET total=total+1, first_failures=first_failures+excluded.first_failures, "
              "repaired=repaired+excluded.repaired, final_failures=final_failures+excluded.final_failures, updated_at=excluded.updated_at",
              (schema_name, 0 if first_ok else 1, 1 if repaired else 0, 0 if final_ok else 1, updated_at))
    c.commit(); c.close()

def get_structured_counters():
    c=conn(); rows=c.execute("SELECT * FROM structured_counters").fetchall(); c.close()
    out={}
    for r in rows:
        total=r["total"] or 0
        out[r["schema_name"]]={"total":total,"first_failures":r["first_failures"],"repaired":r["repaired"],
            "final_failures":r["final_failures"],
            "failure_rate": round(r["first_failures"]/total,4) if total else 0.0,
            "final_failure_rate": round(r["final_failures"]/total,4) if total else 0.0,
            "updated_at":r["updated_at"]}
    return out

def add_automation_log(task, started_at, finished_at, status, detail):
    c=conn(); cur=c.execute("INSERT INTO automation_logs(task,started_at,finished_at,status,detail_json) VALUES(?,?,?,?,?)",
        (task,started_at,finished_at,status,json.dumps(detail,ensure_ascii=False,default=str))); c.commit(); lid=cur.lastrowid; c.close()
    return lid

def list_automation_logs(limit=100, task=""):
    c=conn()
    if task:
        rows=c.execute("SELECT * FROM automation_logs WHERE task=? ORDER BY id DESC LIMIT ?",(task,limit)).fetchall()
    else:
        rows=c.execute("SELECT * FROM automation_logs ORDER BY id DESC LIMIT ?",(limit,)).fetchall()
    c.close()
    return [{"id":r["id"],"task":r["task"],"started_at":r["started_at"],"finished_at":r["finished_at"],
             "status":r["status"],"detail":json.loads(r["detail_json"] or "{}")} for r in rows]

def save_report(rid, kind, report_date, markdown, payload, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO reports VALUES(?,?,?,?,?,?)",
        (rid,kind,report_date,markdown,json.dumps(payload,ensure_ascii=False,default=str),created_at)); c.commit(); c.close()

def list_reports(kind="", limit=50):
    c=conn()
    rows=c.execute("SELECT * FROM reports WHERE (?='' OR kind=?) ORDER BY created_at DESC LIMIT ?",(kind,kind,limit)).fetchall(); c.close()
    return [{"id":r["id"],"kind":r["kind"],"report_date":r["report_date"],"markdown":r["markdown"],
             "payload":json.loads(r["payload_json"] or "{}"),"created_at":r["created_at"]} for r in rows]

def save_proposal(pid, title, pattern, detail, auto_eval, status, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO proposals(id,title,pattern,detail_json,auto_eval_json,status,created_at) VALUES(?,?,?,?,?,?,?)",
        (pid,title,pattern,json.dumps(detail,ensure_ascii=False,default=str),
         json.dumps(auto_eval,ensure_ascii=False,default=str) if auto_eval is not None else None,status,created_at)); c.commit(); c.close()

def _proposal_row(r):
    return {"id":r["id"],"title":r["title"],"pattern":r["pattern"],"detail":json.loads(r["detail_json"] or "{}"),
            "auto_eval":json.loads(r["auto_eval_json"]) if r["auto_eval_json"] else None,
            "status":r["status"],"created_at":r["created_at"],"decided_at":r["decided_at"],"decided_by":r["decided_by"]}

def list_proposals(status="", limit=100):
    c=conn()
    rows=c.execute("SELECT * FROM proposals WHERE (?='' OR status=?) ORDER BY created_at DESC LIMIT ?",(status,status,limit)).fetchall(); c.close()
    return [_proposal_row(r) for r in rows]

def get_proposal(pid):
    c=conn(); r=c.execute("SELECT * FROM proposals WHERE id=?",(pid,)).fetchone(); c.close()
    return _proposal_row(r) if r else None

def decide_proposal(pid, decision, decided_by, decided_at):
    c=conn(); cur=c.execute("UPDATE proposals SET status=?,decided_at=?,decided_by=? WHERE id=? AND status='pending'",
        (decision,decided_at,decided_by,pid)); c.commit(); n=cur.rowcount; c.close()
    return n>0

def save_case(cid, analysis_id, question, keyword, keywords, conclusion, verdict, confidence, created_at):
    # M2：具名列 upsert——cases 已补 run_id/artifact_id/link_* 链接列，
    # 无列名 INSERT 会因列数变化报错且 REPLACE 会清掉已回填链接。
    c=conn(); c.execute(
        "INSERT INTO cases(id,analysis_id,question,keyword,keywords_json,"
        "conclusion,verdict,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET analysis_id=excluded.analysis_id,"
        "question=excluded.question,keyword=excluded.keyword,"
        "keywords_json=excluded.keywords_json,conclusion=excluded.conclusion,"
        "verdict=excluded.verdict,confidence=excluded.confidence,"
        "created_at=excluded.created_at",
        (cid,analysis_id,question,keyword,json.dumps(keywords,ensure_ascii=False),conclusion,verdict,confidence,created_at)); c.commit(); c.close()

def list_cases(limit=500):
    c=conn(); rows=c.execute("SELECT * FROM cases ORDER BY created_at DESC LIMIT ?",(limit,)).fetchall(); c.close()
    return [{"id":r["id"],"analysis_id":r["analysis_id"],"question":r["question"],"keyword":r["keyword"],
             "keywords":json.loads(r["keywords_json"] or "[]"),"conclusion":r["conclusion"],
             "verdict":r["verdict"],"confidence":r["confidence"],"created_at":r["created_at"]} for r in rows]

def add_eval_metrics(source, metrics, created_at):
    c=conn(); cur=c.execute("INSERT INTO eval_metrics_history(source,metrics_json,created_at) VALUES(?,?,?)",
        (source,json.dumps(metrics,ensure_ascii=False,default=str),created_at)); c.commit(); lid=cur.lastrowid; c.close()
    return lid

def list_eval_metrics(limit=100):
    c=conn(); rows=c.execute("SELECT * FROM eval_metrics_history ORDER BY id DESC LIMIT ?",(limit,)).fetchall(); c.close()
    return [{"id":r["id"],"source":r["source"],"metrics":json.loads(r["metrics_json"] or "{}"),"created_at":r["created_at"]} for r in rows]

def list_analyses(limit=200):
    c=conn(); rows=c.execute("SELECT payload_json FROM analysis_runs ORDER BY created_at DESC LIMIT ?",(limit,)).fetchall(); c.close()
    return [json.loads(r[0]) for r in rows]

# ---- 企业级底座：用户 / 会话 / 审计 / 任务 / 调度心跳 / 备份 ----
def _user_dict(r):
    if not r: return None
    d=dict(r)
    d["disabled"]=0 if d.get("is_active") else 1
    return d

def create_user(username, hashed_password, role, created_at):
    # email 为 fastapi-users 模型必填唯一列：单商家体系以合成邮箱占位，登录按 username
    c=conn(); cur=c.execute("INSERT INTO users(email,username,hashed_password,is_active,is_superuser,is_verified,role,created_at) VALUES(?,?,?,1,?,1,?,?)",
        (f"{username}@commercepilot.local",username,hashed_password,1 if role=="admin" else 0,role,created_at)); c.commit(); uid=cur.lastrowid; c.close()
    return uid

def get_user_by_name(username):
    c=conn(); r=c.execute("SELECT * FROM users WHERE username=?",(username,)).fetchone(); c.close()
    return _user_dict(r)

def get_user_by_id(uid):
    c=conn(); r=c.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); c.close()
    return _user_dict(r)

def list_users():
    c=conn(); rows=c.execute("SELECT id,username,email,role,is_active,is_superuser,created_at FROM users ORDER BY id").fetchall(); c.close()
    return [dict(r) for r in rows]

def count_users():
    c=conn(); n=c.execute("SELECT COUNT(*) FROM users").fetchone()[0]; c.close(); return n

def update_user_password(uid, hashed_password):
    c=conn(); c.execute("UPDATE users SET hashed_password=? WHERE id=?",(hashed_password,uid)); c.commit(); c.close()

def session_exists(token_hash):
    from datetime import datetime, timezone
    c=conn(); r=c.execute("SELECT expires_at FROM sessions WHERE token_hash=?",(token_hash,)).fetchone(); c.close()
    return bool(r and r[0] > datetime.now(timezone.utc).isoformat())

def create_session(token_hash, user_id, created_at, expires_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?)",
        (token_hash,user_id,created_at,expires_at,created_at)); c.commit(); c.close()

def get_session_user(token_hash):
    """按 token 哈希取会话用户（过期/禁用返回 None），并刷新 last_seen。"""
    from datetime import datetime, timezone
    c=conn()
    r=c.execute("SELECT s.expires_at,u.id,u.username,u.role,u.is_active FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                (token_hash,)).fetchone()
    if not r:
        c.close(); return None
    if not r["is_active"] or r["expires_at"] <= datetime.now(timezone.utc).isoformat():
        c.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash,)); c.commit(); c.close()
        return None
    c.execute("UPDATE sessions SET last_seen_at=? WHERE token_hash=?",
              (datetime.now(timezone.utc).isoformat(),token_hash)); c.commit(); c.close()
    return {"id":r["id"],"username":r["username"],"role":r["role"]}

def delete_session(token_hash):
    c=conn(); c.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash,)); c.commit(); c.close()

def add_audit(actor, role, action, target_type, target_id, detail, ip, request_id, created_at):
    c=conn(); cur=c.execute("INSERT INTO audit_log(actor,role,action,target_type,target_id,detail_json,ip,request_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (actor,role,action,target_type,target_id,json.dumps(detail or {},ensure_ascii=False,default=str),ip,request_id,created_at))
    c.commit(); lid=cur.lastrowid; c.close()
    return lid

def list_audit(action="", actor="", limit=100):
    c=conn()
    rows=c.execute("SELECT * FROM audit_log WHERE (?='' OR action=?) AND (?='' OR actor=?) ORDER BY id DESC LIMIT ?",
                   (action,action,actor,actor,limit)).fetchall(); c.close()
    return [{"id":r["id"],"actor":r["actor"],"role":r["role"],"action":r["action"],
             "target_type":r["target_type"],"target_id":r["target_id"],
             "detail":json.loads(r["detail_json"] or "{}"),"ip":r["ip"],
             "request_id":r["request_id"],"created_at":r["created_at"]} for r in rows]

def save_task(task_id, kind, status, meta, submitted_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO tasks(task_id,kind,status,meta_json,result_json,error,submitted_at,started_at,finished_at) VALUES(?,?,?,?,NULL,NULL,?,NULL,NULL)",
        (task_id,kind,status,json.dumps(meta or {},ensure_ascii=False,default=str),submitted_at)); c.commit(); c.close()

def update_task(task_id, status=None, result=None, error=None, started_at=None, finished_at=None):
    c=conn()
    sets, vals = [], []
    if status is not None: sets.append("status=?"); vals.append(status)
    if result is not None:
        rj=json.dumps(result,ensure_ascii=False,default=str)
        if len(rj)>262144: rj=json.dumps({"_truncated":True,"note":"结果过大，仅存摘要","keys":list(result)[:20] if isinstance(result,dict) else str(type(result))},ensure_ascii=False)
        sets.append("result_json=?"); vals.append(rj)
    if error is not None: sets.append("error=?"); vals.append(error)
    if started_at is not None: sets.append("started_at=?"); vals.append(started_at)
    if finished_at is not None: sets.append("finished_at=?"); vals.append(finished_at)
    if sets:
        c.execute(f"UPDATE tasks SET {','.join(sets)} WHERE task_id=?",(*vals,task_id)); c.commit()
    c.close()

def _task_row(r):
    return {"task_id":r["task_id"],"kind":r["kind"],"status":r["status"],
            "meta":json.loads(r["meta_json"] or "{}"),
            "result":json.loads(r["result_json"]) if r["result_json"] else None,
            "error":r["error"],"submitted_at":r["submitted_at"],
            "started_at":r["started_at"],"finished_at":r["finished_at"]}

def get_task(task_id):
    c=conn(); r=c.execute("SELECT * FROM tasks WHERE task_id=?",(task_id,)).fetchone(); c.close()
    return _task_row(r) if r else None

def list_tasks(status="", limit=100):
    c=conn()
    rows=c.execute("SELECT * FROM tasks WHERE (?='' OR status=?) ORDER BY submitted_at DESC LIMIT ?",(status,status,limit)).fetchall(); c.close()
    return [_task_row(r) for r in rows]

def mark_interrupted_tasks(now, statuses=("queued","running")):
    """重启恢复：指定状态任务标记 interrupted（明示可重跑），同步分析占位行。返回 (任务数, 分析数)。"""
    c=conn()
    ph=",".join("?" for _ in statuses)
    cur=c.execute(f"UPDATE tasks SET status='interrupted', error='进程重启，任务中断，可重跑', finished_at=? WHERE status IN ({ph})",(now,*statuses))
    n_tasks=cur.rowcount
    rows=c.execute(f"SELECT id,payload_json FROM analysis_runs WHERE status IN ({ph})",statuses).fetchall()
    for r in rows:
        try:
            p=json.loads(r[1] or "{}")
        except Exception:
            p={}
        p["status"]="interrupted"; p["interrupted_reason"]="进程重启，任务中断，可重跑"
        c.execute("UPDATE analysis_runs SET status='interrupted', payload_json=?, updated_at=? WHERE id=?",
                  (json.dumps(p,ensure_ascii=False),now,r[0]))
    c.commit(); c.close()
    return n_tasks, len(rows)

def set_scheduler_heartbeat(detail, heartbeat_at, started_at=None):
    c=conn()
    prev=c.execute("SELECT started_at FROM scheduler_state WHERE id=1").fetchone()
    started = started_at or (prev[0] if prev else heartbeat_at)
    c.execute("INSERT OR REPLACE INTO scheduler_state(id,heartbeat_at,started_at,detail_json) VALUES(1,?,?,?)",
              (heartbeat_at,started,json.dumps(detail or {},ensure_ascii=False,default=str))); c.commit(); c.close()

def get_scheduler_state():
    c=conn(); r=c.execute("SELECT * FROM scheduler_state WHERE id=1").fetchone(); c.close()
    if not r: return None
    return {"heartbeat_at":r["heartbeat_at"],"started_at":r["started_at"],
            "detail":json.loads(r["detail_json"] or "{}")}

# ---- 备份与恢复 ----
def backup_dir():
    import os
    from pathlib import Path
    p=os.environ.get("COMMERCEPILOT_BACKUP_DIR")
    d=Path(p) if p else db_path().parent/"backups"
    d.mkdir(parents=True, exist_ok=True)
    return d

def _backup_keep():
    import os
    try: return max(1,int(os.environ.get("BACKUP_KEEP","7")))
    except ValueError: return 7

def _find_pg_tool(name):
    """PATH 外的 PG 工具回退查找（本地 pgserver 安装目录等）。"""
    import os
    from pathlib import Path
    candidates = [
        Path.home() / "workspace/cp-trial-pg/pginstall/bin" / name,
        Path("/usr/lib/postgresql/16/bin") / name,
        Path("/usr/lib/postgresql/15/bin") / name,
    ]
    env_dir = os.environ.get("PG_BIN_DIR")
    if env_dir:
        candidates.insert(0, Path(env_dir) / name)
    for c in candidates:
        if c.exists() and os.access(c, os.X_OK):
            return str(c)
    return None


def _pg_tool_env(tool_path):
    """pgserver 打包二进制需 LD_LIBRARY_PATH 指向其 lib 目录。"""
    import os
    from pathlib import Path
    env = dict(os.environ)
    lib = Path(tool_path).resolve().parent.parent / "lib"
    if lib.is_dir():
        env["LD_LIBRARY_PATH"] = str(lib) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    return env


def create_backup(kind="manual", note=""):
    """在线备份（SQLite backup API / PG pg_dump，不停服务）；生成后按保留策略清理。"""
    from datetime import datetime, timezone
    now=datetime.now(timezone.utc)
    ts=now.strftime("%Y%m%d-%H%M%S")+f"-{now.microsecond//1000:03d}"
    if is_postgres():
        import shutil, subprocess
        pg_dump = shutil.which("pg_dump") or _find_pg_tool("pg_dump")
        if not pg_dump:
            raise RuntimeError("pg_dump 不可用，无法备份 PostgreSQL（请安装 postgresql-client）")
        filename=f"commercepilot-{ts}-{kind}.dump"
        dest=backup_dir()/filename
        # 备份范围限定业务 schema（整库 dump 会带入无关 schema，恢复时冲突）
        r=subprocess.run([pg_dump, database_url(), "-Fc",
                          f"--schema={_business_schema()}",
                          "--no-owner", "--no-privileges",
                          "-f", str(dest)],
                         capture_output=True, text=True, timeout=600,
                         env=_pg_tool_env(pg_dump))
        if r.returncode!=0:
            raise RuntimeError(f"pg_dump 失败: {r.stderr.strip()[:300]}")
        size=dest.stat().st_size
        created=now.isoformat()
        c=conn(); cur=c.execute("INSERT INTO backups(filename,size_bytes,kind,created_at,note) VALUES(?,?,?,?,?)",
            (filename,size,kind,created,note)); c.commit(); bid=cur.lastrowid; c.close()
        _prune_backups(protect=filename)
        return {"id":bid,"filename":filename,"size_bytes":size,"kind":kind,"created_at":created,"note":note}
    filename=f"commercepilot-{ts}-{kind}.db"
    dest=backup_dir()/filename
    src=conn()
    dst=sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close(); src.close()
    size=dest.stat().st_size
    created=now.isoformat()
    c=conn(); cur=c.execute("INSERT INTO backups(filename,size_bytes,kind,created_at,note) VALUES(?,?,?,?,?)",
        (filename,size,kind,created,note)); c.commit(); bid=cur.lastrowid; c.close()
    _prune_backups(protect=filename)
    return {"id":bid,"filename":filename,"size_bytes":size,"kind":kind,"created_at":created,"note":note}

def _prune_backups(protect=""):
    c=conn(); rows=c.execute("SELECT id,filename FROM backups ORDER BY created_at DESC, id DESC").fetchall(); c.close()
    keep=_backup_keep()
    for r in rows[keep:]:
        if r["filename"]==protect: continue
        try: (backup_dir()/r["filename"]).unlink(missing_ok=True)
        except Exception: pass
        c=conn(); c.execute("DELETE FROM backups WHERE id=?",(r["id"],)); c.commit(); c.close()

def list_backups():
    c=conn(); rows=c.execute("SELECT * FROM backups ORDER BY created_at DESC, id DESC").fetchall(); c.close()
    out=[]
    for r in rows:
        f=backup_dir()/r["filename"]
        out.append({"id":r["id"],"filename":r["filename"],"size_bytes":r["size_bytes"],
                    "kind":r["kind"],"created_at":r["created_at"],"note":r["note"],
                    "exists":f.exists()})
    return out

def latest_backup_at():
    c=conn(); r=c.execute("SELECT MAX(created_at) FROM backups WHERE kind IN ('scheduled','manual')").fetchone(); c.close()
    return r[0] if r else None

def _business_schema():
    """DATABASE_URL options 中 search_path 首项（业务 schema），缺省 public。"""
    try:
        from psycopg.conninfo import conninfo_to_dict
        d = conninfo_to_dict(database_url())
        m = re.search(r"search_path=([^\s,]+)", d.get("options", ""))
        if m:
            return m.group(1).strip('"')
    except Exception:
        pass
    return "public"


def _drop_business_schema_for_restore():
    """恢复前清理业务 schema：DROP CASCADE（dump 自带重建）；public 需
    立即重建并授权（PG 约定 public 必须存在）。"""
    schema = _business_schema()
    c = conn()
    try:
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        if schema == "public":
            c.execute("CREATE SCHEMA public")
            c.execute("GRANT ALL ON SCHEMA public TO PUBLIC")
        c.commit()
    finally:
        c.close()
    _schema_ready_paths.discard(db_identity())
    bump_schema_generation()


def restore_backup(filename):
    """恢复指定备份为当前库：先留存当前库副本（pre_restore），再替换并重跑迁移。"""
    import shutil
    src_file=backup_dir()/filename
    if not src_file.exists():
        raise FileNotFoundError(f"备份不存在: {filename}")
    if is_postgres():
        import subprocess
        pg_restore = shutil.which("pg_restore") or _find_pg_tool("pg_restore")
        if not pg_restore:
            raise RuntimeError("pg_restore 不可用，无法恢复 PostgreSQL 备份")
        pre=create_backup(kind="pre_restore", note=f"恢复 {filename} 前的当前库副本")
        # pg_restore --clean 对非 public 业务 schema 会尝试 DROP SCHEMA 并因
        # 依赖失败：改为先自管清理业务 schema（DROP CASCADE+重建），再无
        # --clean 恢复（备份为整库 dump，业务 schema 外对象由 dump 自带）
        _drop_business_schema_for_restore()
        r=subprocess.run([pg_restore, "--no-owner", "--no-privileges",
                          "-d", database_url(), str(src_file)],
                         capture_output=True, text=True, timeout=600,
                         env=_pg_tool_env(pg_restore))
        if r.returncode!=0:
            # 容忍两类无害错误：①"already exists" 幂等错误（如 public schema
            # 重复创建）；②高版本 pg_dump 写入的 SET transaction_timeout=0
            # 在 PG16 服务端报 unrecognized configuration parameter——该 SET
            # 仅为恢复会话超时设置，被忽略不影响数据完整性（客户端/服务端
            # 小版本不一致时常见）。其余错误仍判失败。
            def _tolerated(ln: str) -> bool:
                low = ln.lower()
                return ("already exists" in low
                        or 'unrecognized configuration parameter "transaction_timeout"' in low
                        or "errors ignored on restore" in low)
            errs = [ln for ln in r.stderr.splitlines()
                    if "error" in ln.lower() and not _tolerated(ln)]
            if errs:
                raise RuntimeError(f"pg_restore 失败: {r.stderr.strip()[:300]}")
        _schema_ready_paths.discard(db_identity())
        init_db()
        return {"restored":filename,"pre_restore_backup":pre["filename"]}
    # 校验备份文件是合法 SQLite 且含核心表
    probe=sqlite3.connect(str(src_file))
    try:
        ok=probe.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports'").fetchone()
        if not ok: raise ValueError("备份文件不含核心表，拒绝恢复")
    finally:
        probe.close()
    pre=create_backup(kind="pre_restore", note=f"恢复 {filename} 前的当前库副本")
    target=db_path()
    c=conn()
    try: c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception: pass
    c.close()
    for suf in ("-wal","-shm"):
        try: (target.parent/(target.name+suf)).unlink(missing_ok=True)
        except Exception: pass
    tmp=target.parent/(target.name+".restore-tmp")
    shutil.copyfile(src_file,tmp)
    import os; os.replace(tmp,target)
    _schema_ready_paths.discard(str(target))
    init_db()
    return {"restored":filename,"pre_restore_backup":pre["filename"]}
