
import sqlite3, json, threading
from .config import db_path

_schema_lock = threading.Lock()
_schema_ready_paths = set()

def conn():
    c = sqlite3.connect(str(db_path()), check_same_thread=False, timeout=10)
    c.row_factory = sqlite3.Row
    # WAL：并发写调优（压测实测默认日志模式会出现 database is locked）
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=5000")
    _ensure_schema(c)
    return c

def _ensure_schema(c):
    """幂等建表：连接即确保 schema 就绪（全新环境/CI 无需先调 init_db）。

    按 DB 路径记忆已初始化状态；每连接仅多一次 sqlite_master 存在性检查，
    表缺失（如文件被删重建）时自动重跑建表脚本与增量迁移。
    """
    path = str(db_path())
    if path in _schema_ready_paths:
        row = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports'").fetchone()
        if row:
            return
    with _schema_lock:
        row = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='imports'").fetchone()
        if row and path in _schema_ready_paths:
            return
        _create_schema(c)
        _schema_ready_paths.add(path)

def init_db():
    c = conn()
    c.close()

def _create_schema(c):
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
    CREATE TABLE IF NOT EXISTS tool_idempotency(idem_key TEXT PRIMARY KEY, tool_name TEXT, result_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tool_result_cache(cache_key TEXT PRIMARY KEY, tool_name TEXT, result_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS structured_counters(schema_name TEXT PRIMARY KEY, total INTEGER, first_failures INTEGER, repaired INTEGER, final_failures INTEGER, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS automation_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, started_at TEXT, finished_at TEXT, status TEXT, detail_json TEXT);
    CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, kind TEXT, report_date TEXT, markdown TEXT, payload_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY, title TEXT, pattern TEXT, detail_json TEXT, auto_eval_json TEXT, status TEXT, created_at TEXT, decided_at TEXT, decided_by TEXT);
    CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, analysis_id TEXT, question TEXT, keyword TEXT, keywords_json TEXT, conclusion TEXT, verdict TEXT, confidence REAL, created_at TEXT);
    CREATE TABLE IF NOT EXISTS eval_metrics_history(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, metrics_json TEXT, created_at TEXT);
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
    c.commit()  # 连接由 conn() 调用方持有并负责关闭，此处不 close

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

# ---- v0.3 B组: 工具健壮性 / 结构化计数 / 自动化 / 提案 / 案例 ----
def next_trace_seq(run_id):
    c=conn(); r=c.execute("SELECT COALESCE(MAX(seq),0) FROM trace_events WHERE run_id=?",(run_id,)).fetchone(); c.close()
    return (r[0] or 0) + 1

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
    c=conn(); c.execute("INSERT OR REPLACE INTO cases VALUES(?,?,?,?,?,?,?,?,?)",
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
