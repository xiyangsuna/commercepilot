
import sqlite3, json
from .config import db_path

def conn():
    c = sqlite3.connect(str(db_path()), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, thread_id TEXT, goal TEXT, status TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY AUTOINCREMENT, source_name TEXT, record_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS source_status(id TEXT PRIMARY KEY, status TEXT, last_checked TEXT, detail TEXT);
    CREATE TABLE IF NOT EXISTS evidence(id INTEGER PRIMARY KEY AUTOINCREMENT, record_json TEXT, created_at TEXT);
    """)
    c.commit(); c.close()

def save_run(run_id, thread_id, goal, status, payload, created_at):
    c=conn(); c.execute("INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?)",(run_id,thread_id,goal,status,json.dumps(payload,ensure_ascii=False),created_at)); c.commit(); c.close()

def get_run(run_id):
    c=conn(); r=c.execute("SELECT payload_json FROM runs WHERE run_id=?",(run_id,)).fetchone(); c.close()
    return json.loads(r[0]) if r else None

def list_runs():
    c=conn(); rows=c.execute("SELECT payload_json FROM runs ORDER BY created_at DESC").fetchall(); c.close()
    return [json.loads(r[0]) for r in rows]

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

def set_source_status(sid, status, last_checked, detail):
    c=conn(); c.execute("INSERT OR REPLACE INTO source_status VALUES(?,?,?,?)",(sid,status,last_checked,detail)); c.commit(); c.close()

def get_source_status():
    c=conn(); rows=c.execute("SELECT * FROM source_status").fetchall(); c.close()
    return {r["id"]: dict(r) for r in rows}
