"""可观测层（v0.3）：Langfuse env 门控上报 + 本地 SQLite trace 同 schema。

设计（见 openspec design 决策 1）：
- 配置 LANGFUSE_PUBLIC_KEY + LANGFUSE_SECRET_KEY（HOST 可选，默认
  https://cloud.langfuse.com）时，经 langfuse SDK（锁定 3.15.0）上报
  trace / observation / score；未配置时零依赖路径：不 import langfuse，
  只写本地 trace_events（与上报同 schema：executor/model/duration_ms/
  tokens/cost_usd/cost_note/node + trace_id/parent_id 关联）。
- 双执行器都产 trace；Rule 模式 cost_usd=0 且 cost_note="rule_zero"。
- 观测失败绝不打断业务运行：Langfuse 调用全部 try/except 吞错并在本地
  trace 记录 langfuse_error 事件。

新表/新列由 ensure_observability_schema() 独立创建（不改 db.py）：
- trace_events 增列 trace_id / parent_id / observation_type
- trace_scores（评估分数本地落库，与 Langfuse scores API 同步）
- eval_runs（评估运行历史，供趋势 API）
协调者接线时在启动处调用一次即可；本模块首次使用时亦会惰性调用。
"""
import json
import os
import time
import uuid
from datetime import datetime, timezone

from . import db

LANGFUSE_DEFAULT_HOST = "https://cloud.langfuse.com"

_schema_ready = None  # 已初始化的 DB 路径（测试换库时自动重建）
_client = None
_client_tried = False


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_observability_schema():
    """创建观测/评估所需的新列与新表（幂等）。协调者接线时调用。"""
    global _schema_ready
    from .config import db_path
    if _schema_ready == str(db_path()):
        return
    db.init_db()
    c = db.conn()
    cols = {r[1] for r in c.execute("PRAGMA table_info(trace_events)").fetchall()}
    for col, typ in (("trace_id", "TEXT"), ("parent_id", "TEXT"), ("observation_type", "TEXT")):
        if col not in cols:
            c.execute(f"ALTER TABLE trace_events ADD COLUMN {col} {typ}")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS trace_scores(
        id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT, run_id TEXT,
        name TEXT, value REAL, comment TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS eval_runs(
        id TEXT PRIMARY KEY, created_at TEXT, suites_json TEXT,
        metrics_json TEXT, report_json TEXT);
    """)
    c.commit()
    c.close()
    _schema_ready = str(db_path())


def langfuse_enabled() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def get_langfuse_client():
    """惰性构造 Langfuse 客户端；无 key 或 SDK 缺失时返回 None（零依赖路径）。"""
    global _client, _client_tried
    if _client_tried:
        return _client
    _client_tried = True
    if not langfuse_enabled():
        return None
    try:
        from langfuse import Langfuse
        _client = Langfuse(
            public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
            secret_key=os.environ["LANGFUSE_SECRET_KEY"],
            host=os.environ.get("LANGFUSE_HOST") or LANGFUSE_DEFAULT_HOST,
        )
    except Exception:
        _client = None
    return _client


def set_client_for_tests(client):
    """测试注入假 Langfuse 客户端（传 None 恢复惰性构造）。"""
    global _client, _client_tried
    _client = client
    _client_tried = client is not None


def _next_seq(run_id) -> int:
    c = db.conn()
    row = c.execute("SELECT COALESCE(MAX(seq),0) FROM trace_events WHERE run_id=?", (run_id,)).fetchone()
    c.close()
    return int(row[0]) + 1


def _insert_event(run_id, trace_id, parent_id, observation_type, event_type, agent,
                  payload, node=None, duration_ms=None, executor="rule",
                  model="rule-engine", tokens_in=0, tokens_out=0,
                  cost_usd=0.0, cost_note="rule_zero"):
    ensure_observability_schema()
    if executor == "rule":
        cost_usd, cost_note = 0.0, "rule_zero"
    seq = _next_seq(run_id)
    c = db.conn()
    c.execute(
        "INSERT INTO trace_events(run_id,seq,event_type,agent,payload_json,created_at,"
        "executor,model,duration_ms,tokens_in,tokens_out,cost_usd,cost_note,node,"
        "trace_id,parent_id,observation_type) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, seq, event_type, agent, json.dumps(payload, ensure_ascii=False, default=str),
         _now(), executor, model, duration_ms, tokens_in, tokens_out, cost_usd,
         cost_note, node or agent, trace_id, parent_id, observation_type))
    c.commit()
    c.close()
    return seq


class TraceContext:
    """一次运行的 trace 上下文：本地落库 + 可选 Langfuse 上报。"""

    def __init__(self, run_id, name, trace_id=None, metadata=None):
        self.run_id = run_id
        self.name = name
        self.trace_id = trace_id or uuid.uuid4().hex
        self.metadata = metadata or {}
        self.started_at = time.time()
        self._lf_root = None
        self._ended = False

    def event(self, event_type, agent, payload=None, **kw):
        return record_event(self, event_type, agent, payload or {}, **kw)

    def score(self, name, value, comment=None):
        return record_score(self.trace_id, name, value, comment=comment, run_id=self.run_id)

    def end(self, status="completed", output=None):
        return end_trace(self, status=status, output=output)


def start_trace(run_id, name="run", trace_id=None, metadata=None,
                executor="rule", model="rule-engine") -> TraceContext:
    """开启一条 trace：写本地 trace_start 事件；有 key 时同步开 Langfuse observation。"""
    ctx = TraceContext(run_id, name, trace_id=trace_id, metadata=metadata)
    _insert_event(run_id, ctx.trace_id, None, "trace", "trace_start", "observability",
                  {"name": name, "metadata": ctx.metadata, "langfuse": langfuse_enabled()},
                  node="observability", executor=executor, model=model)
    lf = get_langfuse_client()
    if lf is not None:
        try:
            ctx._lf_root = lf.start_observation(
                name=name, as_type="span",
                trace_context={"trace_id": ctx.trace_id},
                metadata={**ctx.metadata, "run_id": run_id})
        except Exception as e:  # 上报失败不打断运行，本地留痕
            _insert_event(run_id, ctx.trace_id, None, "event", "langfuse_error",
                          "observability", {"stage": "start_trace", "error": str(e)[:200]},
                          node="observability", executor=executor, model=model)
    return ctx


def record_event(ctx_or_run_id, event_type, agent, payload=None, node=None,
                 duration_ms=None, executor="rule", model="rule-engine",
                 tokens_in=0, tokens_out=0, cost_usd=0.0, cost_note="rule_zero",
                 parent_id=None, observation_type="event", trace_id=None):
    """记录一个轨迹事件（节点/工具/模型/审批门等），本地落库并按需上报。"""
    if isinstance(ctx_or_run_id, TraceContext):
        ctx = ctx_or_run_id
        run_id, tid = ctx.run_id, ctx.trace_id
    else:
        ctx, run_id, tid = None, ctx_or_run_id, trace_id
    payload = payload or {}
    seq = _insert_event(run_id, tid, parent_id, observation_type, event_type, agent,
                        payload, node=node, duration_ms=duration_ms, executor=executor,
                        model=model, tokens_in=tokens_in, tokens_out=tokens_out,
                        cost_usd=cost_usd, cost_note=cost_note)
    lf = get_langfuse_client()
    if lf is not None and tid:
        try:
            as_type = "generation" if observation_type == "generation" else "span"
            obs = lf.start_observation(
                name=f"{agent}:{event_type}", as_type=as_type,
                trace_context={"trace_id": tid},
                input=payload, metadata={"node": node or agent, "seq": seq,
                                         "executor": executor, "model": model})
            if as_type == "generation":
                try:
                    obs.update(model=model, usage_details={
                        "input": tokens_in, "output": tokens_out})
                except Exception:
                    pass
            obs.end()
        except Exception as e:
            _insert_event(run_id, tid, parent_id, "event", "langfuse_error",
                          "observability", {"stage": "record_event", "error": str(e)[:200]},
                          node="observability", executor=executor, model=model)
    return seq


def end_trace(ctx: TraceContext, status="completed", output=None):
    """结束 trace：写 trace_end（含总耗时），Langfuse 侧 end + flush。"""
    if ctx._ended:
        return ctx
    ctx._ended = True
    duration_ms = int((time.time() - ctx.started_at) * 1000)
    _insert_event(ctx.run_id, ctx.trace_id, None, "trace", "trace_end", "observability",
                  {"name": ctx.name, "status": status, "output": output},
                  node="observability", duration_ms=duration_ms)
    lf = get_langfuse_client()
    if lf is not None:
        try:
            if ctx._lf_root is not None:
                ctx._lf_root.update(output=output, metadata={"status": status})
                ctx._lf_root.end()
            lf.flush()
        except Exception as e:
            _insert_event(ctx.run_id, ctx.trace_id, None, "event", "langfuse_error",
                          "observability", {"stage": "end_trace", "error": str(e)[:200]},
                          node="observability")
    return ctx


def record_score(trace_id, name, value, comment=None, run_id=None):
    """记录评估分数：本地 trace_scores 落库 + Langfuse scores API 同步。"""
    ensure_observability_schema()
    c = db.conn()
    c.execute("INSERT INTO trace_scores(trace_id,run_id,name,value,comment,created_at) "
              "VALUES(?,?,?,?,?,?)", (trace_id, run_id, name, float(value), comment, _now()))
    c.commit()
    c.close()
    lf = get_langfuse_client()
    if lf is not None and trace_id:
        try:
            lf.create_score(name=name, value=float(value), trace_id=trace_id,
                            comment=comment)
        except Exception:
            pass  # 分数已本地落库，上报失败静默（本地为权威回放源）
    return {"trace_id": trace_id, "run_id": run_id, "name": name, "value": float(value)}


def replay(run_id):
    """按运行 id 回放全部轨迹事件 + 分数（本地 schema 与 Langfuse 同构）。"""
    ensure_observability_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT seq,event_type,agent,payload_json,created_at,executor,model,duration_ms,"
        "tokens_in,tokens_out,cost_usd,cost_note,node,trace_id,parent_id,observation_type "
        "FROM trace_events WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    scores = c.execute(
        "SELECT name,value,comment,created_at FROM trace_scores WHERE run_id=? ORDER BY id",
        (run_id,)).fetchall()
    c.close()
    events = [{"seq": r[0], "event_type": r[1], "agent": r[2],
               "payload": json.loads(r[3]), "created_at": r[4], "executor": r[5],
               "model": r[6], "duration_ms": r[7], "tokens_in": r[8],
               "tokens_out": r[9], "cost_usd": r[10], "cost_note": r[11],
               "node": r[12], "trace_id": r[13], "parent_id": r[14],
               "observation_type": r[15]} for r in rows]
    # db.add_trace 路径（分析图/团队图/Pipeline）不写 trace_id 列：回退为 run_id，
    # 保证回放样本始终带可关联的 trace 标识（Langfuse 路径则用其真实 trace_id）
    trace_id = next((e["trace_id"] for e in events if e["trace_id"]), None) or (run_id if events else None)
    # 五指标随回放一并产出（成功率/幻觉近似/延迟/成本/结构化失败率）
    metrics = None
    try:
        from .services.metrics import compute_metrics_from_events
        claims, status = None, None
        payload = db.get_analysis(run_id)
        if payload:
            claims, status = payload.get("claims"), payload.get("status")
        else:
            run = db.get_run(run_id)
            if run:
                status = run.get("status")
        metrics = compute_metrics_from_events(events, claims=claims, run_status=status)
    except Exception:
        metrics = None
    return {"run_id": run_id,
            "trace_id": trace_id,
            "events": events, "total": len(events),
            "scores": [{"name": s[0], "value": s[1], "comment": s[2],
                        "created_at": s[3]} for s in scores],
            "metrics": metrics,
            "langfuse_enabled": langfuse_enabled()}


def save_eval_run(run_id, suites, metrics, report):
    """评估运行历史落库（趋势 API 数据源）。"""
    ensure_observability_schema()
    c = db.conn()
    c.execute("INSERT OR REPLACE INTO eval_runs(id,created_at,suites_json,metrics_json,report_json) "
              "VALUES(?,?,?,?,?)",
              (run_id, _now(), json.dumps(suites, ensure_ascii=False),
               json.dumps(metrics, ensure_ascii=False, default=str),
               json.dumps(report, ensure_ascii=False, default=str)))
    c.commit()
    c.close()


def list_eval_runs(limit=50):
    ensure_observability_schema()
    c = db.conn()
    rows = c.execute("SELECT id,created_at,suites_json,metrics_json FROM eval_runs "
                     "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    c.close()
    return [{"id": r[0], "created_at": r[1], "suites": json.loads(r[2]),
             "metrics": json.loads(r[3])} for r in rows]


def latest_eval_run():
    runs = list_eval_runs(limit=1)
    if not runs:
        return None
    ensure_observability_schema()
    c = db.conn()
    row = c.execute("SELECT report_json FROM eval_runs WHERE id=?", (runs[0]["id"],)).fetchone()
    c.close()
    return json.loads(row[0]) if row else None
