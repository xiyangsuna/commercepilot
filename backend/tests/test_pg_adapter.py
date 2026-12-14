"""PostgreSQL 适配层测试（enterprise-pg-demock）。

仅 PG 模式运行（CP_TEST_DATABASE_URL/DATABASE_URL 已设）；SQLite 模式跳过。
覆盖：identity lastrowid、INSERT OR REPLACE 唯一仲裁、布尔列、PRAGMA 翻译、
sqlite_master 视图、json_extract、连接池、pgvector 可用性、索引存在性。
"""
import os

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("CP_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="仅 PG 模式")


@pytest.fixture()
def pgdb(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "x.db"))
    from app import db
    db.init_db()
    return db


def test_identity_lastrowid_and_row_access(pgdb):
    uid = pgdb.create_user("pguser1", "hash", "operator", "2026-12-14T00:00:00Z")
    assert isinstance(uid, int) and uid >= 1
    u = pgdb.get_user_by_name("pguser1")
    assert u["id"] == uid and u["is_active"] is True and u["disabled"] == 0


def test_insert_or_replace_unique_arbiter(pgdb):
    pgdb.upsert_playbook({"scene": "s", "title": "同题", "steps": ["a"],
                          "source_url": "http://x/1", "source_type": "seed",
                          "market": "both", "evidence": "", "origin": "seed",
                          "keywords": []}, "2026-12-14T00:00:00Z")
    pgdb.upsert_playbook({"scene": "s2", "title": "同题", "steps": ["b"],
                          "source_url": "http://x/1", "source_type": "seed",
                          "market": "both", "evidence": "", "origin": "seed",
                          "keywords": []}, "2026-12-14T01:00:00Z")
    c = pgdb.conn()
    rows = c.execute("SELECT scene FROM playbooks WHERE title='同题'").fetchall()
    c.close()
    assert len(rows) == 1 and rows[0][0] == "s2"


def test_pragma_and_sqlite_master_translation(pgdb):
    c = pgdb.conn()
    cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    assert "username" in cols and "is_active" in cols
    n = c.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    assert n >= 25
    c.execute("PRAGMA journal_mode=WAL")
    assert c.execute("PRAGMA page_size").fetchone()[0] == 8192
    c.close()


def test_json_extract_translation(pgdb):
    pgdb.save_run("jr1", "t", "g", "done", {"cost_cny": 12.5},
                  "2026-12-14T00:00:00Z")
    c = pgdb.conn()
    v = c.execute(
        "SELECT CAST(json_extract(payload_json,'$.cost_cny') AS REAL) "
        "FROM runs WHERE run_id='jr1'").fetchone()[0]
    c.close()
    assert abs(float(v) - 12.5) < 1e-9


def test_boolean_where_and_update(pgdb):
    pgdb.create_user("pgbool", "h", "admin", "2026-12-14T00:00:00Z")
    c = pgdb.conn()
    n = c.execute(
        "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1").fetchone()[0]
    assert n >= 1
    c.execute("UPDATE users SET is_active=? WHERE username=?", (0, "pgbool"))
    c.commit()
    r = c.execute("SELECT is_active FROM users WHERE username='pgbool'").fetchone()
    c.close()
    assert r[0] is False


def test_indexes_exist(pgdb):
    c = pgdb.conn()
    names = {r[0] for r in c.execute(
        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")}
    c.close()
    assert "idx_trace_events_run_id_seq" in names
    assert "idx_runs_created_at" in names


def test_pgvector_available_and_search(pgdb):
    assert pgdb.pgvector_available() is True
    from app.services import knowledge
    knowledge.load_seed_playbooks()
    scores, meta = knowledge._embedding_scores(
        pgdb.list_playbooks(), "选品供应商")
    if scores is None:
        pytest.skip("embedding 模型不可用（环境）")
    assert meta.get("vector_store") == "pgvector"
    assert scores


def test_sqlite_to_pg_migration_counts(tmp_path):
    """迁移脚本真 PG 演练：源 SQLite 行数与目标 PG 行数逐表一致。"""
    import sqlite3
    import sys
    from pathlib import Path
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    sys.path.insert(0, str(scripts))
    import migrate_sqlite_to_postgres as mig

    src = tmp_path / "src.db"
    c = sqlite3.connect(str(src))
    c.executescript(
        "CREATE TABLE users(id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "username TEXT UNIQUE, is_active BOOLEAN DEFAULT 1);"
        "CREATE TABLE imports(id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT, payload TEXT, created_at TEXT);")
    c.execute("INSERT INTO users(username,is_active) VALUES('alice',1),('bob',0)")
    c.execute("INSERT INTO imports(name,payload,created_at) "
              "VALUES('a','{}','2026-12-14T00:00:00+00:00')")
    c.commit(); c.close()

    # 隔离 schema 演练，避免覆盖测试主 schema 的同名表
    import psycopg
    base = os.environ["DATABASE_URL"].split("?")[0]
    with psycopg.connect(base, autocommit=True) as adm:
        adm.execute("DROP SCHEMA IF EXISTS mig_test CASCADE")
        adm.execute("CREATE SCHEMA mig_test")
    dsn = base + "?options=-c%20search_path%3Dmig_test"
    report = mig.migrate_to_postgres(str(src), dsn, replace=True)
    assert report["all_match"] is True, report
    assert report["tables"]["users"]["target_rows"] == 2
    assert report["tables"]["imports"]["target_rows"] == 1
