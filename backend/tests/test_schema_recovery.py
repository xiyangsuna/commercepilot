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
