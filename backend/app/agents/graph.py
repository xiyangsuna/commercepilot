
import os
import time, uuid, sqlite3
from datetime import datetime, timezone
from typing import TypedDict, Optional
# LangGraph 延迟导入：启动不得被重型框架导入阻塞，首次建图时加载
def _lg():
    from langgraph.graph import StateGraph, START, END
    return StateGraph, START, END
def _lg_types():
    from langgraph.types import interrupt, Command
    return interrupt, Command
def _lg_saver():
    from langgraph.checkpoint.sqlite import SqliteSaver
    return SqliteSaver
_saver_cache = {}

def _make_checkpointer():
    """PG 模式借用 langgraph-checkpoint-postgres 官方 PostgresSaver；否则 SqliteSaver。

    PostgresSaver 按 DATABASE_URL 缓存复用（其内部连接池不可反复创建，
    否则连接泄漏耗尽 PG 连接数）。
    """
    from ..config import database_url, is_postgres
    if is_postgres():
        url = database_url()
        if url not in _saver_cache:
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg_pool import ConnectionPool
            pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("CP_SAVER_POOL_MAX", "5")), open=True,
                                  kwargs={"autocommit": True})
            saver = PostgresSaver(pool)
            saver.setup()
            _saver_cache[url] = saver
        return _saver_cache[url]
    conn = sqlite3.connect(str(checkpoint_path()), check_same_thread=False)
    return _lg_saver()(conn)
from ..config import checkpoint_path, engine_mode, executor_name
from .. import db
from .runtime import get_executor

class TeamState(TypedDict, total=False):
    run_id: str; thread_id: str; goal: str; market: str
    route: list; steps: list; conclusions: dict; approvals: list
    status: str; decision: Optional[str]; keyword: str; support_text: str

def route_goal(goal: str) -> list:
    g=goal
    if any(k in g for k in ["客服","工单","退货","查单","投诉"]):
        return ["Scout","Support","Reporter"]
    if any(k in g for k in ["品牌","SOV","竞品"]):
        return ["Scout","Brand","Reporter"]
    if any(k in g for k in ["选品","值得做","宠物","汽车","家居","品类","露营","防晒","户外","美妆"]):
        return ["Scout","Trend","Selector","Reporter"]
    if any(k in g for k in ["热点","趋势","热卖"]):
        return ["Scout","Trend","Brand","Reporter"]
    return ["Scout","Trend","Brand","Selector","Reporter"]

def _make_node(agent_name):
    def node(state: TeamState):
        t0=time.time()
        # 数字员工停用执行侧强制（deep2-governance）：停用即跳过并明示
        try:
            from ..services.governance_assets import employee_enabled
            if not employee_enabled(agent_name):
                step={"agent":agent_name,"action":f"{agent_name} 已停用，跳过",
                      "duration_ms":0,"evidence":[],
                      "conclusion":"该数字员工已被管理员停用，本步未执行",
                      "executor":"governance","degraded":True,
                      "degrade_reason":"数字员工停用（管理后台 > 数字员工）"}
                return {"steps":list(state.get("steps",[]))+[step]}
        except Exception:
            pass
        executor=get_executor()
        task={"goal":state.get("goal",""),"market":state.get("market","all"),"keyword":state.get("keyword") or state.get("goal",""),"support_text":state.get("support_text",""),"run_id":state.get("run_id")}
        if agent_name=="Reporter":
            concl=state.get("conclusions",{})
            task["conclusions_summary"]=concl.get("summary","")
            task["evidence"]=[e for s in state.get("steps",[]) for e in s.get("evidence",[])][:3]
        out=executor.run_expert(agent_name, task)
        step={"agent":agent_name,"action":f"{agent_name} 执行","duration_ms":int((time.time()-t0)*1000),
              "evidence":out.evidence,"conclusion":out.conclusion,
              "executor":out.executor,"degraded":out.degraded}
        if out.degrade_reason: step["degrade_reason"]=out.degrade_reason
        if out.usage: step["usage"]=out.usage
        if out.guardrail_tripped: step["guardrail_tripped"]=True
        if out.handoff_path: step["handoff_path"]=out.handoff_path
        steps=list(state.get("steps",[]))+[step]
        conclusions=dict(state.get("conclusions",{}))
        approvals=list(state.get("approvals",[]))
        if agent_name=="Trend": conclusions["hotspots"]=out.data.get("hotspots",[])
        if agent_name=="Brand": conclusions["brands"]=out.data.get("brands",[])
        if agent_name=="Selector":
            conclusions["selection"]=out.data.get("selection",[])
            for c in out.data.get("selection",[]):
                if c["verdict"]=="go":
                    approvals.append({"type":"selection_order","status":"pending","ref_id":c["id"]})
        if agent_name=="Support":
            conclusions["support"]=out.data.get("ticket",{})
            approvals.append({"type":"support_send","status":"pending","ref_id":out.data.get("ticket",{}).get("id","")})
        return {"steps":steps,"conclusions":conclusions,"approvals":approvals}
    return node

def approval_node(state: TeamState):
    """人工审批门：interrupt 暂停；resume 传入 approve/reject。"""
    pending=[a for a in state.get("approvals",[]) if a["status"]=="pending"]
    if not pending:
        return {"status":"completed"}
    interrupt, _Command = _lg_types()
    decision=interrupt({"approvals":pending,"message":"等待人工审批"})
    dec = decision.get("decision") if isinstance(decision, dict) else str(decision)
    approvals=[]
    for a in state.get("approvals",[]):
        if a["status"]=="pending":
            approvals.append({**a,"status":"approved" if dec=="approve" else "rejected","decision":dec,"decided_at":datetime.now(timezone.utc).isoformat()})
        else:
            approvals.append(a)
    return {"approvals":approvals,"decision":dec,"status":"completed"}

def _next_after(state: TeamState, current: str):
    route=state.get("route",[])
    idx=route.index(current) if current in route else -1
    if idx+1 < len(route):
        return route[idx+1]
    return "approval"

def build_graph(checkpointer=None):
    StateGraph, START, END = _lg()
    g=StateGraph(TeamState)
    agents=["Scout","Trend","Brand","Selector","Support","Reporter"]
    for a in agents: g.add_node(a, _make_node(a))
    g.add_node("approval", approval_node)
    def router_from(current):
        def f(state): return _next_after(state, current)
        return f
    g.add_conditional_edges(START, lambda s: s["route"][0], {a:a for a in agents})
    for a in agents:
        targets={x:x for x in agents}; targets["approval"]="approval"
        g.add_conditional_edges(a, router_from(a), targets)
    g.add_edge("approval", END)
    if checkpointer is None:
        checkpointer=_make_checkpointer()
    return g.compile(checkpointer=checkpointer)

_graph=None
def get_graph():
    global _graph
    if _graph is None: _graph=build_graph()
    return _graph

def reset_graph():
    global _graph; _graph=None

def _summary(state):
    parts=[s["conclusion"] for s in state.get("steps",[]) if s["agent"]!="Reporter"]
    return " ".join(parts)

def _trace(run_id, event_type, agent, payload, node=None, duration_ms=None):
    """团队运行轨迹落库（trace_events，与分析图同表同 schema，供回放/指标读取）。"""
    try:
        db.add_trace(run_id, db.next_trace_seq(run_id), event_type, agent, payload,
                     datetime.now(timezone.utc).isoformat(), node=node or agent,
                     duration_ms=duration_ms)
    except Exception:
        pass  # 轨迹写入失败不阻断业务运行

def _trace_steps(run_id, steps, already=0):
    for s in steps[already:]:
        _trace(run_id, "step", s["agent"],
               {"action": s.get("action", ""), "conclusion": s.get("conclusion", ""),
                "evidence_count": len(s.get("evidence", [])),
                "guardrail_tripped": bool(s.get("guardrail_tripped")),
                "handoff_path": s.get("handoff_path", [])},
               node=s["agent"], duration_ms=s.get("duration_ms"))

def _pin_versions(run_id):
    """版本中心（deep2-versioning）：运行启动时钉住各资产当前发布版本。

    版本快照失败不阻断业务运行（返回空映射，轨迹回放将明示未记录）。
    """
    try:
        from ..services.versioning import current_versions_snapshot
        versions = current_versions_snapshot()
    except Exception:
        return {}
    _trace(run_id, "versions_pinned", "Supervisor",
           {"versions": versions}, node="versioning")
    return versions

def run_team(goal: str, market="all"):
    graph=get_graph()
    run_id=f"run-{uuid.uuid4().hex[:10]}"; thread_id=f"thread-{uuid.uuid4().hex[:10]}"
    created=datetime.now(timezone.utc).isoformat()
    versions=_pin_versions(run_id)
    route=route_goal(goal)
    init={"run_id":run_id,"thread_id":thread_id,"goal":goal,"market":market,"route":route,"steps":[],"conclusions":{},"approvals":[],"status":"running","keyword":goal}
    config={"configurable":{"thread_id":thread_id}}
    result=graph.invoke(init, config)
    snap=graph.get_state(config)
    interrupted = bool(snap.next) or "__interrupt__" in result
    state=dict(snap.values) if snap.values else result
    approvals=state.get("approvals",[])
    status="awaiting_approval" if interrupted else "completed"
    conclusions=dict(state.get("conclusions",{}))
    conclusions.setdefault("hotspots",[]); conclusions.setdefault("brands",[]); conclusions.setdefault("selection",[]); conclusions.setdefault("support",{})
    conclusions["summary"]=_summary(state)
    _trace_steps(run_id, state.get("steps",[]))
    if interrupted:
        _trace(run_id, "approval_requested", "Supervisor",
               {"approvals":[a for a in approvals if a.get("status")=="pending"],
                "message":"等待人工审批"}, node="approval")
    else:
        _trace(run_id, "run_completed", "Supervisor", {"status":status}, node="approval")
    payload={"run_id":run_id,"goal":goal,"market":market,"status":status,"engine_mode":engine_mode(),"executor":executor_name(),
             "steps":state.get("steps",[]),"conclusions":conclusions,"approvals":approvals,
             "versions":versions,
             "trace_id":run_id,"thread_id":thread_id,"created_at":created}
    db.save_run(run_id, thread_id, goal, status, payload, created)
    return payload

def resume_team(run_id: str, decision: str):
    payload=db.get_run(run_id)
    if not payload: return None
    graph=get_graph()
    config={"configurable":{"thread_id":payload["thread_id"]}}
    _interrupt, Command = _lg_types()
    result=graph.invoke(Command(resume={"decision":decision}), config)
    snap=graph.get_state(config)
    state=dict(snap.values) if snap.values else result
    approvals=state.get("approvals",payload["approvals"])
    conclusions=dict(state.get("conclusions",payload["conclusions"]))
    conclusions.setdefault("hotspots",[]); conclusions.setdefault("brands",[]); conclusions.setdefault("selection",[]); conclusions.setdefault("support",{})
    conclusions["summary"]=_summary(state) or conclusions.get("summary","")
    _trace_steps(run_id, state.get("steps",[]), already=len(payload.get("steps",[])))
    _trace(run_id, "approval_decided", "Supervisor",
           {"decision":decision,"approvals":approvals}, node="approval")
    from ..observability import record_approval
    record_approval("team_run", run_id, decision == "approve", "operator",
                    run_id=run_id, detail={"decision": decision})
    _trace(run_id, "run_completed", "Supervisor", {"status":"completed"}, node="approval")
    # 版本钉住（deep2-versioning）：恢复运行沿用启动时版本；历史运行无版本时补钉当前版本
    if not payload.get("versions"):
        payload["versions"]=_pin_versions(run_id)
    payload.update({"status":"completed","approvals":approvals,"conclusions":conclusions,"steps":state.get("steps",payload["steps"])})
    db.save_run(run_id, payload["thread_id"], payload["goal"], "completed", payload, payload["created_at"])
    return payload
