"""Schema 部分缺失自愈回归（CI #59 no such table: playbooks 根治）。

场景：DB 中只有 imports 表（部分 schema / 文件重建残留），init_db 必须
补齐核心表全集，而不是被路径缓存短路。SQLite 与 PG 两模式都跑。
"""
import os
import sqlite3

import pytest


def _is_pg():
    return bool(os.environ.get("CP_TEST_DATABASE_URL")
                or os.environ.get("DATABASE_URL"))


def test_partial_schema_recovers(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "partial.db"))
    if not _is_pg():
        # 预置部分 schema：只有 imports 表
        c = sqlite3.connect(str(tmp_path / "partial.db"))
        c.execute("CREATE TABLE imports(id INTEGER PRIMARY KEY AUTOINCREMENT,"
                  " source_name TEXT, record_json TEXT, created_at TEXT)")
        c.commit()
        c.close()
    from app import db
    db.init_db()
    if _is_pg():
        # PG：删掉 playbooks 后 init_db 必须补回
        c = db.conn()
        c.execute("DROP TABLE IF EXISTS playbooks CASCADE")
        c.commit()
        c.close()
        db.init_db()
    # 核心表全集可写读（playbooks 为 CI 偶发缺失表）
    from app.services.knowledge import load_seed_playbooks
    r = load_seed_playbooks()
    assert r["loaded"] >= 1
    c = db.conn()
    n = c.execute("SELECT COUNT(*) FROM playbooks").fetchone()[0]
    c.close()
    assert n >= 1


def test_schema_generation_bumps_on_rebuild(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "gen.db"))
    from app import db
    db.init_db()
    g1 = db.schema_generation()
    db.init_db()  # 幂等：核心表齐备时不重建、不递增
    assert db.schema_generation() == g1
    if _is_pg():
        c = db.conn()
        c.execute("DROP TABLE IF EXISTS tickets CASCADE")
        c.commit()
        c.close()
    else:
        c = sqlite3.connect(str(tmp_path / "gen.db"))
        c.execute("DROP TABLE tickets")
        c.commit()
        c.close()
    db.init_db()
    assert db.schema_generation() > g1
    c = db.conn()
    assert c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
    c.close()


def test_legacy_source_status_columns_migrated(tmp_path, monkeypatch):
    """旧库 source_status 缺增量列时 init_db 必须补列（2026-12-17 试用栈事故：
    SQLite→PG 迁移库核心表齐备但缺 last_latency_ms，迁移被短路，
    set_source_status 报错并耗尽连接池）。"""
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "legacy.db"))
    from app import db
    db.init_db()
    # 模拟旧库：删掉增量列
    c = db.conn()
    if _is_pg():
        for col in ("last_ok_at", "last_count", "last_latency_ms", "last_error"):
            c.execute(f"ALTER TABLE source_status DROP COLUMN IF EXISTS {col}")
        c.commit()
    else:
        c.execute("CREATE TABLE source_status_old(id TEXT PRIMARY KEY,"
                  " status TEXT, last_checked TEXT, detail TEXT)")
        c.execute("DROP TABLE source_status")
        c.execute("ALTER TABLE source_status_old RENAME TO source_status")
        c.commit()
    c.close()
    db.init_db()
    c = db.conn()
    cols = {r[1] for r in c.execute("PRAGMA table_info(source_status)").fetchall()}
    c.close()
    assert {"last_ok_at", "last_count", "last_latency_ms", "last_error"} <= cols
    # 事故点函数可正常读写
    db.set_source_status("probe-x", "connected", "2026-12-17T00:00:00",
                         "ok", last_latency_ms=12.5)
    st = db.get_source_status()
    assert st["probe-x"]["last_latency_ms"] == 12.5
