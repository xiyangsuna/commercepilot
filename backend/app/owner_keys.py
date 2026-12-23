"""owner 键统一（M3，设计文档 §4.3/§4.8 上批遗留）。

三口径并存问题：users.id 整数 / username 文本 / "operator" 缺省。
记忆/决策域 canonical 口径统一为 users.id 的文本形式：

- 整数/纯数字文本 → 该 id 文本（已是 canonical 形式）；
- username 文本 → 对应 users.id；
- "operator" / 空 / None → 默认商家（role=owner 优先，其次
  is_superuser、role=admin、最小 id）；
- 无对应用户行的未知文本 → 保留原值，绝不猜测合并到默认商家
  （防串户）；迁移报告将其列为未映射，待人工核对。
- 无用户表/无任何用户时："operator" 保留原值（诚实降级，
  单机无账号模式下与旧行为一致）。

读侧双读：owner_variants(canonical) 给出迁移前可能存在的全部
写法（canonical + username + 默认商家的 "operator"），查询用
IN 变体兼容存量；写侧一律 canonical。迁移 migrate_owner_keys
支持 dry-run / 执行 / 按 batch 回滚：改写前逐行快照进
owner_key_migration_backup，回滚按快照恢复原值（新增列存量
恢复为 NULL）。merchant_cost_configs/playbooks/cases 补
owner_id 列，存量归默认商家。

回滚说明：执行迁移返回 batch_id；回滚调用
rollback_owner_migration(batch_id) 或管理端接口
POST /api/admin/decisions/owner-migration/rollback 或 CLI
scripts/migrate_owner_keys_m3.py --rollback <batch_id>。
回滚只恢复 owner 值，不删新增列（列保留无害）；迁移后新写入
的 canonical 行不在快照内、回滚不受影响（双读仍可达）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from . import db

# 文本 owner 改写表：(表名, 主键列)
_REWRITE_TABLES = (("merchant_memories", "id"), ("memory_audit", "id"),
                   ("decision_records", "decision_id"),
                   ("decision_audit", "id"))
# 补 owner_id 列并回填默认商家的表：(表名, 主键列)
_ADD_COLUMN_TABLES = (("merchant_cost_configs", "id"),
                      ("playbooks", "id"), ("cases", "id"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cols(c, table) -> set:
    try:
        return {r[1] for r in c.execute(
            f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return set()


def _users(c) -> list:
    """全部用户 [(id_str, username, role, is_superuser)]，无表返回 []。"""
    if not _cols(c, "users"):
        return []
    try:
        rows = c.execute(
            "SELECT id, username, role, is_superuser FROM users"
            " ORDER BY id").fetchall()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return []
    return [(str(r[0]), str(r[1] or ""), str(r[2] or ""),
             bool(r[3])) for r in rows]


def _default_from(users: list):
    for pred in (lambda u: u[2] == "owner",
                 lambda u: u[3],
                 lambda u: u[2] == "admin",
                 lambda u: True):
        for u in users:
            if pred(u):
                return u[0]
    return None


def default_merchant_id(c=None):
    """默认商家 users.id（文本）；无用户返回 None。"""
    own = c is None
    if own:
        c = db.conn()
    try:
        return _default_from(_users(c))
    finally:
        if own:
            c.close()


def canonical_owner_id(value, c=None) -> str:
    """任意口径 owner → canonical（users.id 文本）。未知文本保留
    原值防串户；"operator"/空 → 默认商家（无用户时保留
    "operator" 诚实降级）。"""
    if value is None:
        text = ""
    elif isinstance(value, bool):
        text = str(value)
    elif isinstance(value, int):
        return str(value)
    else:
        text = str(value).strip()
    if text.isdigit():
        return str(int(text))
    own = c is None
    if own:
        c = db.conn()
    try:
        users = _users(c)
        if text and text != "operator":
            for uid, username, _role, _su in users:
                if username == text:
                    return uid
            return text
        return _default_from(users) or "operator"
    finally:
        if own:
            c.close()


def owner_variants(value, c=None) -> list:
    """双读变体：canonical + 其 username 写法 + 默认商家的
    "operator"/空写法。未知文本只含自身。"""
    own = c is None
    if own:
        c = db.conn()
    try:
        canon = canonical_owner_id(value, c)
        variants = [canon]
        users = _users(c)
        for uid, username, _role, _su in users:
            if uid == canon and username and username not in variants:
                variants.append(username)
        if canon == _default_from(users):
            for extra in ("operator", ""):
                if extra not in variants:
                    variants.append(extra)
        return variants
    finally:
        if own:
            c.close()


def owner_in_sql(column: str, value, c=None) -> tuple:
    """(sql 片段, params)：column IN (变体...)，含 NULL 兼容
    默认商家（存量空 owner 归默认商家口径）。"""
    variants = owner_variants(value, c)
    marks = ",".join("?" for _ in variants)
    sql = f"{column} IN ({marks})"
    if "" in variants:
        sql = f"({sql} OR {column} IS NULL)"
    return sql, list(variants)


def ensure_owner_id_columns(c=None) -> dict:
    """merchant_cost_configs/playbooks/cases 补 owner_id 列（幂等）。
    表不存在标注 missing（其建表方创建后迁移再补）。"""
    own = c is None
    if own:
        c = db.conn()
    out = {}
    try:
        for table, _pk in _ADD_COLUMN_TABLES:
            existing = _cols(c, table)
            if not existing:
                out[table] = "missing"
                continue
            if "owner_id" in existing:
                out[table] = "exists"
                continue
            c.execute(f"ALTER TABLE {table} ADD COLUMN owner_id TEXT")
            out[table] = "added"
        c.commit()
    finally:
        if own:
            c.close()
    return out


def _pk_param(c, table, pk, row_pk):
    """整数主键表（playbooks.id）参数转 int，防 PG int=text 类型错。"""
    try:
        for r in c.execute(f"PRAGMA table_info({table})").fetchall():
            if r[1] == pk and "INT" in str(r[2] or "").upper() \
                    and str(row_pk).lstrip("-").isdigit():
                return int(row_pk)
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
    return row_pk


def _ensure_backup_schema(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS owner_key_migration_backup("
        " id TEXT PRIMARY KEY, batch_id TEXT, table_name TEXT,"
        " row_pk TEXT, old_owner TEXT, new_owner TEXT,"
        " actor TEXT, created_at TEXT, rolled_back_at TEXT)")
    try:
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_owner_mig_batch"
            " ON owner_key_migration_backup(batch_id)")
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
    c.commit()


def _plan_table(c, table, pk, users, default_id, add_column=False):
    """单表迁移计划：[(row_pk, old, new)] + 统计。old 为 None 表示
    新增列存量空值（归默认商家）。"""
    cols = _cols(c, table)
    if not cols:
        return None, {"table": table, "status": "missing", "scanned": 0,
                      "to_rewrite": 0, "unmapped": []}
    if "owner_id" not in cols:
        return None, {"table": table, "status": "no_owner_column",
                      "scanned": 0, "to_rewrite": 0, "unmapped": []}
    rows = c.execute(
        f"SELECT {pk}, owner_id FROM {table}").fetchall()
    by_name = {u[1]: u[0] for u in users if u[1]}
    user_ids = {u[0] for u in users}
    plan, unmapped = [], {}
    for row_pk, old in rows:
        old_text = "" if old is None else str(old).strip()
        if old_text.isdigit():
            new = str(int(old_text))
            if new not in user_ids and users:
                unmapped[old_text] = unmapped.get(old_text, 0) + 1
        elif old_text in by_name:
            new = by_name[old_text]
        elif old_text in ("", "operator"):
            new = default_id
            if new is None:
                unmapped[old_text or "(空)"] = \
                    unmapped.get(old_text or "(空)", 0) + 1
                continue
        else:
            unmapped[old_text] = unmapped.get(old_text, 0) + 1
            continue
        if new != (None if old is None else str(old)):
            plan.append((str(row_pk), old, new))
    stats = {"table": table, "status": "ok", "scanned": len(rows),
             "to_rewrite": len(plan),
             "unmapped": [{"owner": k, "rows": v}
                          for k, v in sorted(unmapped.items())]}
    return plan, stats


def migrate_owner_keys(*, actor: str = "system",
                       dry_run: bool = False) -> dict:
    """owner 键迁移：补列 + 文本改写 + 快照备份 + 双读校验。

    dry_run 只出计划不落库。执行返回 batch_id 供回滚。双读校验：
    迁移前按变体计数每 canonical owner 的行数，迁移后按
    canonical 计数，两者一致且总行数不变才算通过（未映射行
    不参与 canonical 计数、单独列出）。幂等：重复执行改写 0。"""
    c = db.conn()
    try:
        users = _users(c)
        default_id = _default_from(users)
        columns = {}
        if not dry_run:
            columns = ensure_owner_id_columns(c)
        else:
            for table, _pk in _ADD_COLUMN_TABLES:
                cols = _cols(c, table)
                columns[table] = ("missing" if not cols else
                                  "exists" if "owner_id" in cols
                                  else "would_add")
        plans, tables = {}, []
        for table, pk in _REWRITE_TABLES:
            plan, stats = _plan_table(c, table, pk, users, default_id)
            plans[table] = (pk, plan)
            tables.append(stats)
        for table, pk in _ADD_COLUMN_TABLES:
            if dry_run and columns.get(table) == "would_add":
                n = int(c.execute(
                    f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                plans[table] = (pk, None)
                tables.append({
                    "table": table, "status": "would_add_column",
                    "scanned": n,
                    "to_rewrite": n if default_id else 0,
                    "unmapped": ([] if default_id else
                                 [{"owner": "(空)", "rows": n}])})
                continue
            plan, stats = _plan_table(c, table, pk, users, default_id,
                                      add_column=True)
            plans[table] = (pk, plan)
            tables.append(stats)
        # 双读校验基线：迁移前每 canonical 的变体行数
        expected: dict = {}
        for table, (pk, plan) in plans.items():
            if plan is None:
                continue
            cols = _cols(c, table)
            if "owner_id" not in cols:
                continue
            counts: dict = {}
            for _row_pk, old in c.execute(
                    f"SELECT {pk}, owner_id FROM {table}").fetchall():
                canon = canonical_owner_id(old, c)
                counts[canon] = counts.get(canon, 0) + 1
            expected[table] = counts
        report = {
            "dry_run": dry_run,
            "default_merchant_id": default_id,
            "users": [{"id": u[0], "username": u[1], "role": u[2]}
                      for u in users],
            "columns": columns, "tables": tables,
            "total_to_rewrite": sum(t["to_rewrite"] for t in tables),
            "note": ("canonical=users.id 文本；username 映射、"
                     "operator/空归默认商家、未知文本保留原值防串户"
                     "并列未映射；补列三表存量归默认商家"),
        }
        if dry_run:
            report["batch_id"] = None
            report["dual_read_check"] = {
                "status": "planned",
                "note": "dry-run 未落库，执行后做双读计数校验"}
            return report
        batch_id = f"ownermig_{uuid.uuid4().hex[:12]}"
        _ensure_backup_schema(c)
        rewritten = 0
        for table, (pk, plan) in plans.items():
            if not plan:
                continue
            for row_pk, old, new in plan:
                c.execute(
                    "INSERT INTO owner_key_migration_backup"
                    "(id, batch_id, table_name, row_pk, old_owner,"
                    " new_owner, actor, created_at, rolled_back_at)"
                    " VALUES(?,?,?,?,?,?,?,?,NULL)",
                    (f"omig_{uuid.uuid4().hex[:16]}", batch_id, table,
                     row_pk, None if old is None else str(old), new,
                     str(actor or ""), _now()))
                c.execute(
                    f"UPDATE {table} SET owner_id=? WHERE {pk}=?",
                    (new, _pk_param(c, table, pk, row_pk)))
                rewritten += 1
        c.commit()
        # 双读校验：迁移后 canonical 计数 == 迁移前变体计数
        check_tables, ok = {}, True
        for table, counts in expected.items():
            after: dict = {}
            for (old,) in c.execute(
                    f"SELECT owner_id FROM {table}").fetchall():
                canon = canonical_owner_id(old, c)
                after[canon] = after.get(canon, 0) + 1
            same = after == counts
            ok = ok and same
            check_tables[table] = {
                "before_by_canonical": counts,
                "after_by_canonical": after, "match": same}
        report.update({
            "batch_id": batch_id, "rewritten": rewritten,
            "dual_read_check": {
                "status": "pass" if ok else "mismatch",
                "tables": check_tables,
                "note": "迁移前后每 canonical owner 行数一致"
                        "（双读口径），总行数不变"},
            "rollback": ("rollback_owner_migration(batch_id) / "
                         "POST /api/admin/decisions/owner-migration"
                         "/rollback / scripts/migrate_owner_keys_m3.py"
                         f" --rollback {batch_id}"),
        })
        return report
    finally:
        c.close()


def rollback_owner_migration(batch_id: str, *, actor: str = "system") -> dict:
    """按 batch 快照恢复 owner 原值（新增列存量恢复 NULL）。
    已回滚的 batch 重复回滚返回 restored=0 幂等。"""
    c = db.conn()
    try:
        if not _cols(c, "owner_key_migration_backup"):
            return {"ok": False, "reason": "无迁移备份表，未执行过迁移"}
        rows = c.execute(
            "SELECT id, table_name, row_pk, old_owner"
            " FROM owner_key_migration_backup"
            " WHERE batch_id=? AND rolled_back_at IS NULL",
            (batch_id,)).fetchall()
        if not rows:
            return {"ok": True, "batch_id": batch_id, "restored": 0,
                    "note": "该 batch 无待恢复行（已回滚或不存在）"}
        pk_of = dict(_REWRITE_TABLES + _ADD_COLUMN_TABLES)
        restored = 0
        for bid, table, row_pk, old in rows:
            pk = pk_of.get(table)
            if not pk or "owner_id" not in _cols(c, table):
                continue
            c.execute(f"UPDATE {table} SET owner_id=? WHERE {pk}=?",
                      (old, _pk_param(c, table, pk, row_pk)))
            c.execute(
                "UPDATE owner_key_migration_backup"
                " SET rolled_back_at=? WHERE id=?", (_now(), bid))
            restored += 1
        c.commit()
        return {"ok": True, "batch_id": batch_id, "restored": restored,
                "actor": actor,
                "note": "owner 已恢复迁移前原值；新增 owner_id 列保留"
                        "（无害），双读仍可达迁移后新写入行"}
    finally:
        c.close()


def migration_batches(limit: int = 20) -> list:
    c = db.conn()
    try:
        if not _cols(c, "owner_key_migration_backup"):
            return []
        rows = c.execute(
            "SELECT batch_id, COUNT(*), MIN(created_at),"
            " SUM(CASE WHEN rolled_back_at IS NOT NULL THEN 1 ELSE 0 END)"
            " FROM owner_key_migration_backup GROUP BY batch_id"
            " ORDER BY MIN(created_at) DESC LIMIT ?",
            (int(limit),)).fetchall()
        return [{"batch_id": r[0], "rows": int(r[1]),
                 "created_at": r[2], "rolled_back_rows": int(r[3] or 0)}
                for r in rows]
    finally:
        c.close()
