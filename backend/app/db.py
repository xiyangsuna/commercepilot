
import sqlite3, json, threading
from .config import db_path

_schema_lock = threading.Lock()
_schema_ready_paths = set()

def conn():
    c = sqlite3.connect(str(db_path()), check_same_thread=False, timeout=10)
    c.row_factory = sqlite3.Row
    # WAL：并发写调优（压测实测默认日志模式会出现 database is locked）
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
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
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, username TEXT UNIQUE, hashed_password TEXT, is_active BOOLEAN DEFAULT 1, is_superuser BOOLEAN DEFAULT 0, is_verified BOOLEAN DEFAULT 0, role TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER, created_at TEXT, expires_at TEXT, last_seen_at TEXT);
    CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, role TEXT, action TEXT, target_type TEXT, target_id TEXT, detail_json TEXT, ip TEXT, request_id TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS tasks(task_id TEXT PRIMARY KEY, kind TEXT, status TEXT, meta_json TEXT, result_json TEXT, error TEXT, submitted_at TEXT, started_at TEXT, finished_at TEXT);
    CREATE TABLE IF NOT EXISTS scheduler_state(id INTEGER PRIMARY KEY CHECK(id=1), heartbeat_at TEXT, started_at TEXT, detail_json TEXT);
    CREATE TABLE IF NOT EXISTS backups(id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT, size_bytes INTEGER, kind TEXT, created_at TEXT, note TEXT);
    """)
    # 旧库增量迁移：source_status 增加 TTL 刷新所需列（已存在则跳过）
    cols = {r[1] for r in c.execute("PRAGMA table_info(source_status)").fetchall()}
    if "last_ok_at" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_ok_at TEXT")
    if "last_count" not in cols:
        c.execute("ALTER TABLE source_status ADD COLUMN last_count INTEGER")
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

def create_backup(kind="manual", note=""):
    """SQLite 在线备份（backup API，不停服务）；生成后按保留策略清理。返回备份记录 dict。"""
    from datetime import datetime, timezone
    now=datetime.now(timezone.utc)
    ts=now.strftime("%Y%m%d-%H%M%S")+f"-{now.microsecond//1000:03d}"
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

def restore_backup(filename):
    """恢复指定备份为当前库：先留存当前库副本（pre_restore），再替换并重跑迁移。"""
    import shutil
    src_file=backup_dir()/filename
    if not src_file.exists():
        raise FileNotFoundError(f"备份不存在: {filename}")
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
