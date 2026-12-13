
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
    CREATE TABLE IF NOT EXISTS analysis_runs(id TEXT PRIMARY KEY, question TEXT, market TEXT, status TEXT, parent_id TEXT, payload_json TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS trace_events(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, seq INTEGER, event_type TEXT, agent TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, owner_type TEXT, owner_id TEXT, stage TEXT, kind TEXT, status TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS playbooks(id INTEGER PRIMARY KEY AUTOINCREMENT, scene TEXT, title TEXT, steps_json TEXT, source_url TEXT, source_type TEXT, market TEXT, evidence TEXT, origin TEXT, keywords_json TEXT, created_at TEXT, UNIQUE(title, source_url));
    CREATE TABLE IF NOT EXISTS product_cache(cache_key TEXT PRIMARY KEY, keyword TEXT, platform TEXT, payload_json TEXT, fetched_at TEXT, expires_at TEXT);
    CREATE TABLE IF NOT EXISTS pipeline_runs(id TEXT PRIMARY KEY, category TEXT, market TEXT, budget_cny REAL, status TEXT, current_gate TEXT, thread_id TEXT, payload_json TEXT, created_at TEXT, updated_at TEXT);
    """)
    # 旧库增量迁移：source_status 增加 TTL 刷新所需列（已存在则跳过）
    cols = {r[1] for r in c.execute("PRAGMA table_info(source_status)").fetchall()}
    if "last_ok_at" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_ok_at TEXT")
    if "last_count" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_count INTEGER")
    # trace_events 可观测字段（v0.3 Langfuse 上报直接复用此 schema）
    tcols = {r[1] for r in c.execute("PRAGMA table_info(trace_events)").fetchall()}
    for col, typ in (("executor","TEXT"),("model","TEXT"),("duration_ms","INTEGER"),
                     ("tokens_in","INTEGER"),("tokens_out","INTEGER"),("cost_usd","REAL"),
                     ("cost_note","TEXT"),("node","TEXT")):
        if col not in tcols:
            c.execute(f"ALTER TABLE trace_events ADD COLUMN {col} {typ}")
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

def set_source_status(sid, status, last_checked, detail, last_ok_at=None, last_count=None):
    c=conn()
    prev=c.execute("SELECT last_ok_at,last_count FROM source_status WHERE id=?",(sid,)).fetchone()
    if last_ok_at is None and prev: last_ok_at=prev[0]
    if last_count is None and prev: last_count=prev[1]
    c.execute("INSERT OR REPLACE INTO source_status(id,status,last_checked,detail,last_ok_at,last_count) VALUES(?,?,?,?,?,?)",
              (sid,status,last_checked,detail,last_ok_at,last_count)); c.commit(); c.close()

def get_source_status():
    c=conn(); rows=c.execute("SELECT * FROM source_status").fetchall(); c.close()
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
    c=conn(); c.execute("INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?,?,?,?,?)",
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
