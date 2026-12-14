"""Agent 团队中心聚合服务（domain-team-center）。

运营端「Agent 团队中心」的数据面：按 Agent 归集今日运行/产出/
待批准/成本，协作流水线状态，运行回放，业务域驻场卡，
Supervisor 每日编排待办，协作图结构与渠道状态。

单一数据源：Agent 名册复用管理后台 platform_admin_router 的
AGENT_ROSTER（11 个 Agent），本模块只叠加业务域归属映射。

防御式读取：其他域表（库存/订单/营销/商品/分析链等）不存在或
读取失败时返回空集合，并在 sources 中明示可用性，不报错。
写操作仅限自有三表：supervisor_todos / selection_investigations /
purchase_drafts。Supervisor 批准不自动发送客服回复、不自动下单、
不自动批准选品链审批门。

日期口径：created_at 均为 UTC ISO 存储，「今日」按 Asia/Shanghai 业务日
（date(datetime(created_at,'+8 hours'))）统计，响应 date_basis 明示。
"""
import json
import uuid
from datetime import datetime, timedelta, timezone

from .. import db
from . import perf_cache

# ---------------------------------------------------------------- 名册与域归属

try:
    from ..platform_admin_router import AGENT_ROSTER
except Exception:  # pragma: no cover - 名册模块不可用时的兜底（与管理后台保持一致）
    AGENT_ROSTER = [
        {"id": "Supervisor", "role": "编排主管", "responsibilities": "制定调查计划、调度专家、审批门与重规划决策、汇总置信度结论", "service_capabilities": ["plan", "replan", "approval_gate"]},
        {"id": "Scout", "role": "证据侦察", "responsibilities": "盘点数据源、采集价格带/商品/热点证据并标注来源与演示占比", "service_capabilities": ["evidence_gather"]},
        {"id": "Trend", "role": "趋势分析", "responsibilities": "热点 velocity/佐证分解读，区分内容热度与销量信号", "service_capabilities": ["hotspot_interpretation"]},
        {"id": "Brand", "role": "品牌与竞品", "responsibilities": "价格带/集中度/卖点词频/VOC 痛点竞品拆解", "service_capabilities": ["competitor_teardown"]},
        {"id": "Selector", "role": "选品决策", "responsibilities": "五维选品评分、利润测算与 Go/No-Go 判定", "service_capabilities": ["selection_scoring"]},
        {"id": "Support", "role": "客服分流", "responsibilities": "工单五类分流、政策引用草稿、人工审批后发送", "service_capabilities": ["support_triage"]},
        {"id": "Reporter", "role": "报告汇总", "responsibilities": "汇总专家结论与证据链，生成日报/分析报告并推送", "service_capabilities": ["report_generate", "report_push"]},
        {"id": "Listing", "role": "上架物料", "responsibilities": "生成标题/卖点/详情文案等上架物料并做合规校验", "service_capabilities": ["listing_generate"]},
        {"id": "Launch", "role": "开店可行性", "responsibilities": "平台对比、资质与成本可行性分析、开店计划", "service_capabilities": ["launch_feasibility"]},
        {"id": "Critic", "role": "质疑审查", "responsibilities": "对专家结论提出结构化质疑（证据不足/口径不一致/幸存者偏差等），触发补查", "service_capabilities": ["critic_challenge"]},
        {"id": "Knowledge", "role": "知识库", "responsibilities": "playbook 检索与引用、案例沉淀与先例召回", "service_capabilities": ["knowledge_search", "case_precedents"]},
    ]

AGENT_IDS = [a["id"] for a in AGENT_ROSTER]
_ROSTER = {a["id"]: a for a in AGENT_ROSTER}

DOMAIN_LABELS = {
    "today": "今日运营", "products": "商品中心", "orders": "交易中心",
    "inventory": "库存履约", "customers": "客户中心", "marketing": "营销中心",
    "insight": "市场洞察", "analysis": "数据分析", "knowledge": "知识库",
}

DOMAIN_OF_AGENT = {
    "Supervisor": "today", "Scout": "products", "Trend": "insight",
    "Brand": "insight", "Selector": "products", "Support": "customers",
    "Reporter": "analysis", "Listing": "products", "Launch": "products",
    "Critic": "products", "Knowledge": "knowledge",
}

# 驻场映射（refactor-rc 校正，对照真实产品调研 P0-7/放置错误 10）：
# 交易中心=Order Agent、库存履约=Inventory Agent、营销中心=
# Campaign Agent、商品中心=Selector（Scout/PriceWatch 为其下属
# 动作）、客户中心=Support、市场洞察=Trend/Brand、数据分析=
# Reporter、今日运营=Supervisor。Order/Inventory/Campaign 不在
# 管理名册内，以域数据合成驻场条目（见 _domain_agent_entry）。
DOMAIN_AGENTS = {
    "products": ["Selector"],
    "orders": ["Order"],
    "inventory": ["Inventory"],
    "customers": ["Support"],
    "marketing": ["Campaign"],
    "insight": ["Trend", "Brand"],
    "analysis": ["Reporter"],
    "knowledge": ["Knowledge"],
    "today": ["Supervisor"],
}

DOMAIN_AGENT_META = {
    "Order": {"label": "Order Agent", "role": "订单处置",
              "responsibilities": "待发货/退款中订单巡检、异常订单转工单与处置跟进"},
    "Inventory": {"label": "Inventory Agent", "role": "库存巡检",
                  "responsibilities": "低库存预警、补货建议与采购草稿生成"},
    "Campaign": {"label": "Campaign Agent", "role": "活动运营",
                 "responsibilities": "活动排期提醒、优惠测算与活动效果复盘"},
}

# 主驻场 Agent 的下属动作（商品中心：Scout 证据侦察、PriceWatch
# 调价巡检为 Selector 的下属动作，不单独驻场）。
DOMAIN_SUB_ACTIONS = {
    "products": [
        {"agent": "Scout", "label": "证据侦察", "route": "selection",
         "detail": "采集价格带/商品/热点证据并标注来源"},
        {"agent": "PriceWatch", "label": "调价巡检", "route": "products",
         "detail": "监控在售商品价格带，生成调价提议待批准"},
    ],
}

RESIDENT_DOMAINS = ["products", "orders", "inventory", "customers",
                    "marketing", "insight", "analysis"]

# 选品链审批门 → 归属 Agent
GATE_AGENT = {"selection_go": "Selector", "listing_final": "Listing",
              "launch_plan": "Launch"}
GATE_LABEL = {"selection_go": "选品 Go/No-Go 审批", "listing_final": "上架物料定稿审批",
              "launch_plan": "开店计划审批"}

COST_BASIS = ("成本台账 trace_events.llm_usage 按 agent 字段归集"
              "（与 /api/llm/costs 同口径）；规则引擎模式 cost=0（rule_zero）如实呈现")
DATE_BASIS = "今日按 Asia/Shanghai 业务日统计（created_at 为 UTC 存储，统计时换算）"


class TeamNotFound(Exception):
    pass


class TeamConflict(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def today_str():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def _is_today(ts):
    if not ts:
        return False
    try:
        from zoneinfo import ZoneInfo
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat() == today_str()
    except Exception:
        return str(ts)[:10] == today_str()


def _loads(v, default=None):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def _short(text, n=200):
    t = str(text or "").strip()
    return t[:n] + ("…" if len(t) > n else "")


# ---------------------------------------------------------------- 防御式读取层

def _table_exists(c, name):
    try:
        return c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone() is not None
    except Exception:
        return False


def _rows(sql, params=()):
    """防御式查询：表不存在/异常返回 []，不向上抛。

    deep2-perf：走线程复用连接（原每查询新建连接 + PRAGMA）。"""
    try:
        return [dict(r) for r in perf_cache.thread_conn().execute(sql, params).fetchall()]
    except Exception:
        return []


def _table_available(name):
    return name in perf_cache.table_set()


_SOURCE_TABLES = {
    "trace": "trace_events", "team_runs": "runs", "analysis_runs": "analysis_runs",
    "analysis_chain": "analysis_chain_runs", "pipelines": "pipeline_runs",
    "tickets": "tickets", "proposals": "proposals", "artifacts": "artifacts",
    "reports": "reports", "playbooks": "playbooks",
    "inventory": "inventory_skus", "orders": "orders",
    "marketing": "marketing_campaigns", "products": "products",
    "product_cache": "product_cache",
}


def sources_status():
    out = {}
    for key, table in _SOURCE_TABLES.items():
        ok = _table_available(table)
        out[key] = {"available": ok,
                    "note": "可用" if ok else f"表 {table} 不存在或不可读，相关计数为空"}
    return out


def ensure_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("team", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS supervisor_todos(
        id TEXT PRIMARY KEY, todo_date TEXT, type TEXT, title TEXT,
        detail TEXT, source_agent TEXT, domain TEXT, refs_json TEXT,
        dedupe_key TEXT, status TEXT, action_result_json TEXT,
        created_at TEXT, decided_at TEXT, decided_by TEXT, decision_note TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_supervisor_todos_dedupe
        ON supervisor_todos(todo_date, dedupe_key);
    CREATE TABLE IF NOT EXISTS selection_investigations(
        id TEXT PRIMARY KEY, keyword TEXT, source_todo_id TEXT,
        source_ref TEXT, status TEXT, detail_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS purchase_drafts(
        id TEXT PRIMARY KEY, sku_id TEXT, sku_code TEXT, product_name TEXT,
        quantity_at_alert INTEGER, alert_threshold INTEGER,
        suggested_qty INTEGER, status TEXT, source_todo_id TEXT,
        note TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS proposal_ignores(
        id TEXT PRIMARY KEY, proposal_id TEXT, reason TEXT,
        actor TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


# ---------------------------------------------------------------- 数据装载（防御式）

def _tickets():
    try:
        return db.list_tickets()
    except Exception:
        return []


def _team_runs():
    try:
        return db.list_runs()
    except Exception:
        return []


def _pipelines():
    rows = _rows("SELECT id, category, market, status, current_gate,"
                 " payload_json, created_at, updated_at FROM pipeline_runs"
                 " ORDER BY created_at DESC")
    out = []
    for r in rows:
        p = _loads(r.get("payload_json"))
        p.setdefault("id", r["id"])
        p.setdefault("category", r["category"])
        p.setdefault("status", r["status"])
        p.setdefault("current_gate", r["current_gate"])
        p.setdefault("created_at", r["created_at"])
        p.setdefault("updated_at", r["updated_at"])
        out.append(p)
    return out


def _chain_runs():
    """深度分析链运行 + 阶段（表不存在返回 []）。"""
    runs = _rows("SELECT id, question, market, status, decision_type, keyword,"
                 " conclusion_json, created_at, updated_at, finished_at"
                 " FROM analysis_chain_runs ORDER BY created_at DESC LIMIT 50")
    if not runs:
        return []
    stages = _rows("SELECT run_id, stage, seq, status, started_at, finished_at,"
                   " duration_ms, output_json, evidence_refs_json, error"
                   " FROM analysis_stages ORDER BY run_id, seq")
    by_run = {}
    for s in stages:
        by_run.setdefault(s["run_id"], []).append(s)
    for r in runs:
        r["conclusion"] = _loads(r.get("conclusion_json"))
        r["stages"] = by_run.get(r["id"], [])
    return runs


def _artifacts():
    return _rows("SELECT id, owner_type, owner_id, stage, kind, status,"
                 " payload_json, created_at FROM artifacts"
                 " ORDER BY created_at DESC LIMIT 500")


def _trace_agent_stats():
    """每 Agent 的 trace 聚合：今日运行数/事件数、最近活动、成本。"""
    today = today_str()
    stats = {a: {"today_runs": 0, "today_events": 0, "total_events": 0,
                 "last_at": None, "today_steps": 0,
                 "cost_today": _zero_cost(), "cost_total": _zero_cost()}
             for a in AGENT_IDS}
    rows = _rows(
        "SELECT agent, COUNT(DISTINCT CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN run_id END) AS tr,"
        " SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN 1 ELSE 0 END) AS te,"
        " COUNT(*) AS tot, MAX(created_at) AS last_at,"
        " SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? AND event_type='step' THEN 1 ELSE 0 END) AS steps"
        " FROM trace_events GROUP BY agent", (today, today, today))
    for r in rows:
        a = r.get("agent")
        if a in stats:
            stats[a].update({"today_runs": r["tr"] or 0, "today_events": r["te"] or 0,
                             "total_events": r["tot"] or 0, "last_at": r["last_at"],
                             "today_steps": r["steps"] or 0})
    # 今日分事件类型计数（产出口径：judgment/structured_output 等专家产出事件）
    for r in _rows("SELECT agent, event_type, COUNT(*) AS n FROM trace_events"
                   " WHERE date(datetime(created_at,'+8 hours'))=? GROUP BY agent, event_type",
                   (today,)):
        if r["agent"] in stats:
            stats[r["agent"]].setdefault("today_event_types", {})[r["event_type"]] = r["n"]
    # 成本台账：llm_usage 按 agent 归集（CNY 在 payload）
    # deep2-perf：SQL 聚合替代全量拉取逐行解析（trace 量级增长时线性恶化）
    usage = _rows(
        "SELECT agent, COUNT(*) AS calls,"
        " COALESCE(SUM(tokens_in),0) AS ti, COALESCE(SUM(tokens_out),0) AS to_,"
        " COALESCE(SUM(cost_usd),0) AS usd,"
        " COALESCE(SUM(CAST(json_extract(payload_json,'$.cost_cny') AS REAL)),0) AS cny,"
        " SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN 1 ELSE 0 END) AS t_calls,"
        " COALESCE(SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN tokens_in ELSE 0 END),0) AS t_ti,"
        " COALESCE(SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN tokens_out ELSE 0 END),0) AS t_to,"
        " COALESCE(SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=? THEN cost_usd ELSE 0 END),0) AS t_usd,"
        " COALESCE(SUM(CASE WHEN date(datetime(created_at,'+8 hours'))=?"
        " THEN CAST(json_extract(payload_json,'$.cost_cny') AS REAL) ELSE 0 END),0) AS t_cny"
        " FROM trace_events WHERE event_type='llm_usage' GROUP BY agent",
        (today, today, today, today, today))
    for u in usage:
        a = u.get("agent")
        if a not in stats:
            continue
        _add_cost(stats[a]["cost_total"], {
            "calls": u["calls"] or 0, "tokens_in": u["ti"] or 0,
            "tokens_out": u["to_"] or 0, "cost_usd": float(u["usd"] or 0),
            "cost_cny": float(u["cny"] or 0)})
        _add_cost(stats[a]["cost_today"], {
            "calls": u["t_calls"] or 0, "tokens_in": u["t_ti"] or 0,
            "tokens_out": u["t_to"] or 0, "cost_usd": float(u["t_usd"] or 0),
            "cost_cny": float(u["t_cny"] or 0)})
    return stats


def _zero_cost():
    return {"calls": 0, "tokens_in": 0, "tokens_out": 0,
            "cost_usd": 0.0, "cost_cny": 0.0}


def _add_cost(bucket, entry):
    bucket["calls"] += entry["calls"]
    bucket["tokens_in"] += entry["tokens_in"]
    bucket["tokens_out"] += entry["tokens_out"]
    bucket["cost_usd"] = round(bucket["cost_usd"] + entry["cost_usd"], 6)
    bucket["cost_cny"] = round(bucket["cost_cny"] + entry["cost_cny"], 6)


def _inventory_alerts():
    """库存预警（表不存在返回 None 明示不可用）。"""
    if not _table_available("inventory_skus"):
        return None
    try:
        from . import inventory as inv
        return inv.alerts()
    except Exception:
        return None


def _orders(limit=500):
    if not _table_available("orders"):
        return None
    try:
        from . import orders as orders_svc
        return orders_svc.list_orders(limit=limit)
    except Exception:
        return None


def _campaigns():
    if not _table_available("marketing_campaigns"):
        return None
    try:
        from . import marketing as mkt
        return mkt.list_campaigns()
    except Exception:
        return None


def _hotspots(n=5):
    try:
        from .hotspots import top_hotspots
        return top_hotspots("all", n)
    except Exception:
        return []


def _todos(status=""):
    ensure_schema()
    rows = _rows("SELECT * FROM supervisor_todos WHERE (?='' OR status=?)"
                 " ORDER BY created_at DESC", (status, status))
    return [_todo_row(r) for r in rows]


def _todo_row(r):
    return {"id": r["id"], "todo_date": r["todo_date"], "type": r["type"],
            "title": r["title"], "detail": r["detail"],
            "source_agent": r["source_agent"], "domain": r["domain"],
            "domain_label": DOMAIN_LABELS.get(r["domain"], r["domain"]),
            "refs": _loads(r.get("refs_json"), []),
            "status": r["status"],
            "action_result": _loads(r.get("action_result_json"), None),
            "created_at": r["created_at"], "decided_at": r["decided_at"],
            "decided_by": r["decided_by"], "decision_note": r["decision_note"]}


def _load_ctx():
    """一次装载各域数据供聚合复用（避免重复查询）。"""
    return {
        "tickets": _tickets(), "team_runs": _team_runs(),
        "pipelines": _pipelines(), "chain_runs": _chain_runs(),
        "artifacts": _artifacts(), "trace": _trace_agent_stats(),
        "proposals_pending": _safe(lambda: db.list_proposals(status="pending"), []),
        "reports": _rows("SELECT id, kind, report_date, created_at FROM reports"
                         " ORDER BY created_at DESC LIMIT 100"),
        "playbooks": _rows("SELECT id, scene, title, created_at FROM playbooks"
                           " ORDER BY id DESC LIMIT 100"),
        "todos": _todos(),
    }


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default



def _ticket_category_label(t):
    try:
        from .support import CATEGORY_LABELS_ZH
        return CATEGORY_LABELS_ZH.get(t.get("category"), t.get("category") or "咨询")
    except Exception:
        return t.get("category") or "咨询"


def _ticket_status_label(t):
    try:
        from .support import STATUS_LABELS_ZH, effective_status
        st = effective_status(t)
        return STATUS_LABELS_ZH.get(st, st or "")
    except Exception:
        return t.get("status") or ""

# ---------------------------------------------------------------- 待批准归集

def _pending_items(agent, ctx):
    """某 Agent 的待批准事项（带可跳转目标引用）。"""
    items = []
    if agent == "Support":
        for t in ctx["tickets"]:
            if t.get("status") == "pending_approval":
                items.append({"type": "support_approval", "id": t["id"],
                              "title": f"客服工单待批准（{_ticket_category_label(t)}）：{_short(t.get('text'), 60)}",
                              "created_at": t.get("created_at"),
                              "target": {"kind": "ticket", "id": t["id"],
                                         "api": "/api/support/tickets"}})
            elif t.get("status") == "pending_send":
                items.append({"type": "support_pending_send", "id": t["id"],
                              "title": f"客服回复待发送（已批准）：{_short(t.get('text'), 60)}",
                              "created_at": t.get("created_at"),
                              "target": {"kind": "ticket", "id": t["id"],
                                         "api": "/api/support/tickets"}})
    for p in ctx["pipelines"]:
        gate = p.get("current_gate")
        if p.get("status") == "awaiting_approval" and GATE_AGENT.get(gate) == agent:
            items.append({"type": f"pipeline_gate:{gate}", "id": p["id"],
                          "title": f"{GATE_LABEL.get(gate, gate)}：「{p.get('category')}」选品链",
                          "created_at": p.get("updated_at") or p.get("created_at"),
                          "target": {"kind": "pipeline", "id": p["id"],
                                     "api": f"/api/pipeline/{p['id']}"}})
    for run in ctx["team_runs"]:
        for ap in run.get("approvals") or []:
            if ap.get("status") != "pending":
                continue
            owner = {"selection_order": "Selector",
                     "support_send": "Support"}.get(ap.get("type"))
            if owner == agent:
                items.append({"type": f"team_run_approval:{ap.get('type')}",
                              "id": ap.get("ref_id") or run.get("run_id"),
                              "title": f"团队运行待批准（{ap.get('type')}）：{_short(run.get('goal'), 60)}",
                              "created_at": run.get("created_at"),
                              "target": {"kind": "team_run", "id": run.get("run_id"),
                                         "api": f"/api/team/runs/{run.get('run_id')}"}})
    if agent == "Supervisor":
        for pr in ctx["proposals_pending"]:
            items.append({"type": "automation_proposal", "id": pr["id"],
                          "title": f"自动化提案待决策：{_short(pr.get('title'), 60)}",
                          "created_at": pr.get("created_at"),
                          "target": {"kind": "proposal", "id": pr["id"],
                                     "api": "/api/automation/proposals"}})
        for td in ctx["todos"]:
            if td["status"] == "pending":
                items.append({"type": f"supervisor_todo:{td['type']}", "id": td["id"],
                              "title": f"今日待办待批准：{_short(td['title'], 60)}",
                              "created_at": td["created_at"],
                              "target": {"kind": "supervisor_todo", "id": td["id"],
                                         "api": "/api/team/supervisor/todos"}})
    return items


def _pending_count(agent, ctx, items=None):
    """待批准数口径：Support 只计待批准工单（待发送单列 detail）。"""
    items = _pending_items(agent, ctx) if items is None else items
    if agent == "Support":
        return sum(1 for i in items if i["type"] != "support_pending_send")
    return len(items)


# ---------------------------------------------------------------- 产出口径

_OUTPUT_BASIS = {
    "Supervisor": "今日调查计划事件（plan）+ 编排待办 + 审批门事件",
    "Scout": "今日证据采集产出事件（tool_call/judgment/step）",
    "Trend": "今日趋势判断产出事件（judgment/structured_output/step）",
    "Brand": "今日竞品判断产出事件（judgment/structured_output/step）",
    "Selector": "今日选品判断产出事件（judgment/structured_output/step）+ 今日新建选品链运行数",
    "Support": "今日新建客服工单数（含草稿产出）",
    "Reporter": "今日结论合成事件（decision/step）+ 今日报告数",
    "Listing": "今日上架物料产物数（artifacts listing_material/listing_strategy）",
    "Launch": "今日开店计划产物数（artifacts launch_plan）",
    "Critic": "今日质疑产出事件（critic_challenge/judgment）+ 今日完成的分析链 critic 阶段数",
    "Knowledge": "今日新增 playbook 数 + 今日知识步骤数",
}


def _events_today(tr, types):
    counts = tr.get("today_event_types") or {}
    return sum(counts.get(t, 0) for t in types), {t: counts.get(t, 0) for t in types}


def _agent_outputs(agent, ctx):
    tr = ctx["trace"][agent]
    if agent == "Supervisor":
        n_ev, detail = _events_today(tr, ("plan", "approval_requested",
                                          "approval_decided"))
        todos_today = sum(1 for t in ctx["todos"] if _is_today(t["created_at"]))
        return n_ev + todos_today, {**detail, "todos_today": todos_today}
    if agent == "Scout":
        return _events_today(tr, ("tool_call", "judgment", "step"))
    if agent in ("Trend", "Brand"):
        return _events_today(tr, ("judgment", "structured_output", "step"))
    if agent == "Selector":
        n_ev, detail = _events_today(tr, ("judgment", "structured_output", "step"))
        pipes = sum(1 for p in ctx["pipelines"] if _is_today(p.get("created_at")))
        return n_ev + pipes, {**detail, "pipelines_created": pipes}
    if agent == "Support":
        n = sum(1 for t in ctx["tickets"] if _is_today(t.get("created_at")))
        return n, {"tickets_created": n}
    if agent == "Reporter":
        n_ev, detail = _events_today(tr, ("decision", "step"))
        reps = sum(1 for r in ctx["reports"] if _is_today(r.get("created_at")))
        return n_ev + reps, {**detail, "reports": reps}
    if agent == "Listing":
        n = sum(1 for a in ctx["artifacts"]
                if a["kind"] in ("listing_material", "listing_strategy")
                and _is_today(a.get("created_at")))
        return n, {"listing_artifacts": n}
    if agent == "Launch":
        n = sum(1 for a in ctx["artifacts"] if a["kind"] == "launch_plan"
                and _is_today(a.get("created_at")))
        return n, {"launch_artifacts": n}
    if agent == "Critic":
        n_ev, detail = _events_today(tr, ("critic_challenge", "judgment", "step"))
        stages = sum(1 for r in ctx["chain_runs"] for s in r["stages"]
                     if s["stage"] == "critic" and s["status"] == "completed"
                     and _is_today(s.get("finished_at")))
        return n_ev + stages, {**detail, "critic_stages_completed": stages}
    if agent == "Knowledge":
        pbs = sum(1 for p in ctx["playbooks"] if _is_today(p.get("created_at")))
        return pbs + tr["today_steps"], {"playbooks_added": pbs,
                                         "step_events": tr["today_steps"]}
    return tr["today_steps"], {"step_events": tr["today_steps"]}


def _last_run_status(agent, ctx):
    """最近一次涉及该 Agent 的运行状态与时间。"""
    last_at = ctx["trace"][agent]["last_at"]
    status = None
    best = None
    for run in ctx["team_runs"]:
        if any(s.get("agent") == agent for s in run.get("steps") or []):
            if best is None or str(run.get("created_at")) > str(best.get("created_at")):
                best = run
    if best:
        status = best.get("status")
        if not last_at or str(best.get("created_at")) > str(last_at):
            last_at = best.get("created_at")
    if agent == "Support":
        for t in ctx["tickets"]:
            if not last_at or str(t.get("created_at")) > str(last_at):
                last_at, status = t.get("created_at"), t.get("status")
    if agent in ("Selector", "Listing", "Launch", "Critic", "Supervisor"):
        for p in ctx["pipelines"]:
            ts = p.get("updated_at") or p.get("created_at")
            if not last_at or str(ts) > str(last_at):
                last_at, status = ts, p.get("status")
    if agent in ("Supervisor", "Critic", "Reporter"):
        for r in ctx["chain_runs"]:
            ts = r.get("updated_at") or r.get("created_at")
            if not last_at or str(ts) > str(last_at):
                last_at, status = ts, r.get("status")
    # 域产物活动（无 trace 事件的 Agent 也能反映真实最近活动）
    domain_ts = []
    if agent == "Knowledge":
        domain_ts = [p.get("created_at") for p in ctx["playbooks"]]
    elif agent == "Listing":
        domain_ts = [a["created_at"] for a in ctx["artifacts"]
                     if a["kind"] in ("listing_material", "listing_strategy")]
    elif agent == "Launch":
        domain_ts = [a["created_at"] for a in ctx["artifacts"]
                     if a["kind"] == "launch_plan"]
    elif agent == "Reporter":
        domain_ts = [r["created_at"] for r in ctx["reports"]]
    for ts in domain_ts:
        if ts and (not last_at or str(ts) > str(last_at)):
            last_at = ts
            status = status or "completed"
    return last_at, status


def _agent_overview(agent, ctx):
    meta = _ROSTER[agent]
    tr = ctx["trace"][agent]
    outputs, detail = _agent_outputs(agent, ctx)
    items = _pending_items(agent, ctx)
    pending = _pending_count(agent, ctx, items)
    last_at, last_status = _last_run_status(agent, ctx)
    if pending > 0:
        state = "awaiting_approval"
    elif _is_today(last_at):
        state = "active"
    else:
        state = "idle"
    pending_detail = {}
    for i in items:
        pending_detail[i["type"]] = pending_detail.get(i["type"], 0) + 1
    return {
        "id": agent, "role": meta.get("role"),
        "responsibilities": meta.get("responsibilities"),
        "service_capabilities": meta.get("service_capabilities") or [],
        "domain": DOMAIN_OF_AGENT[agent],
        "domain_label": DOMAIN_LABELS[DOMAIN_OF_AGENT[agent]],
        "today_runs": tr["today_runs"], "today_outputs": outputs,
        "output_basis": _OUTPUT_BASIS[agent], "output_detail": detail,
        "pending_approvals": pending, "pending_detail": pending_detail,
        "status": {"state": state, "last_run_at": last_at,
                   "last_run_status": last_status,
                   "total_events": tr["total_events"]},
        "cost_today": tr["cost_today"],
    }


def overview():
    ctx = _load_ctx()
    agents = [_agent_overview(a, ctx) for a in AGENT_IDS]
    today_completed = (
        sum(1 for r in ctx["team_runs"] if r.get("status") == "completed"
            and _is_today(r.get("created_at")))
        + sum(1 for r in ctx["chain_runs"] if r.get("status") == "completed"
              and _is_today(r.get("finished_at") or r.get("updated_at")))
        + sum(1 for p in ctx["pipelines"] if p.get("status") == "completed"
              and _is_today(p.get("updated_at") or p.get("created_at"))))
    cost_today = _zero_cost()
    for a in agents:
        _add_cost(cost_today, a["cost_today"])
    running = _running_tasks(ctx)
    return {
        "date": today_str(), "date_basis": DATE_BASIS,
        "agents": agents,
        "running": running,
        "summary": {
            "total_agents": len(agents),
            "on_duty": sum(1 for a in agents if a["status"]["state"] != "idle"),
            "today_completed_runs": today_completed,
            "running_count": len(running),
            "pending_total": sum(a["pending_approvals"] for a in agents),
            "today_outputs_total": sum(a["today_outputs"] for a in agents),
            "cost_today": cost_today, "cost_basis": COST_BASIS,
        },
        "sources": sources_status(),
        "generated_at": _now(),
    }


# ---------------------------------------------------------------- 工作台

def _run_kind(run_id, ctx):
    if any(r.get("run_id") == run_id for r in ctx["team_runs"]):
        return "team_run"
    if any(r["id"] == run_id for r in ctx["chain_runs"]):
        return "analysis_chain"
    if any(p["id"] == run_id for p in ctx["pipelines"]):
        return "pipeline"
    row = _rows("SELECT 1 FROM analysis_runs WHERE id=?", (run_id,))
    return "analysis" if row else "trace"


def _run_status(run_id, ctx):
    for r in ctx["team_runs"]:
        if r.get("run_id") == run_id:
            return r.get("status")
    for r in ctx["chain_runs"]:
        if r["id"] == run_id:
            return r.get("status")
    for p in ctx["pipelines"]:
        if p["id"] == run_id:
            return p.get("status")
    payload = _safe(lambda: db.get_analysis(run_id), None)
    return payload.get("status") if isinstance(payload, dict) else None


def _agent_runs(agent, ctx, limit=50):
    rows = _rows(
        "SELECT run_id, COUNT(*) AS events, MIN(created_at) AS first_at,"
        " MAX(created_at) AS last_at FROM trace_events WHERE agent=?"
        " GROUP BY run_id ORDER BY last_at DESC LIMIT ?", (agent, limit))
    return [{"run_id": r["run_id"], "kind": _run_kind(r["run_id"], ctx),
             "events": r["events"], "first_at": r["first_at"],
             "last_at": r["last_at"], "status": _run_status(r["run_id"], ctx),
             "replay_api": f"/api/team/runs/{r['run_id']}/replay"} for r in rows]


def _agent_outputs_list(agent, ctx, limit=20):
    out = []
    # 团队运行步骤结论
    for run in ctx["team_runs"]:
        for s in run.get("steps") or []:
            if s.get("agent") == agent:
                out.append({"kind": "step_conclusion", "ref_id": run.get("run_id"),
                            "title": _short(s.get("action") or f"{agent} 步骤", 80),
                            "summary": _short(s.get("conclusion"), 240),
                            "created_at": run.get("created_at"),
                            "target": {"kind": "team_run", "id": run.get("run_id"),
                                       "api": f"/api/team/runs/{run.get('run_id')}"}})
    if agent == "Support":
        for t in ctx["tickets"][:limit]:
            out.append({"kind": "support_draft", "ref_id": t["id"],
                        "title": f"工单草稿（{t.get('category')}）",
                        "summary": _short(t.get("draft"), 240),
                        "status": t.get("status"),
                        "created_at": t.get("created_at"),
                        "target": {"kind": "ticket", "id": t["id"],
                                   "api": "/api/support/tickets"}})
    if agent in ("Selector", "Listing", "Launch"):
        kinds = {"Selector": ("selection_report",),
                 "Listing": ("listing_material", "listing_strategy"),
                 "Launch": ("launch_plan",)}[agent]
        for a in ctx["artifacts"]:
            if a["kind"] in kinds:
                out.append({"kind": a["kind"], "ref_id": a["id"],
                            "title": f"{a['kind']}（{a['stage']}）",
                            "summary": _short(_artifact_summary(a), 240),
                            "status": a["status"], "created_at": a["created_at"],
                            "target": {"kind": "pipeline", "id": a["owner_id"],
                                       "api": f"/api/pipeline/{a['owner_id']}"}
                            if a["owner_type"] == "pipeline" else
                            {"kind": "artifact", "id": a["id"], "api": None}})
    if agent == "Reporter":
        for r in ctx["reports"][:limit]:
            out.append({"kind": "report", "ref_id": r["id"],
                        "title": f"{r['kind']} 报告（{r['report_date']}）",
                        "summary": "", "created_at": r["created_at"],
                        "target": {"kind": "report", "id": r["id"],
                                   "api": "/api/reports/daily"}})
    if agent in ("Supervisor", "Critic", "Reporter"):
        for r in ctx["chain_runs"][:limit]:
            concl = r.get("conclusion") or {}
            if agent == "Critic":
                st = next((s for s in r["stages"] if s["stage"] == "critic"), None)
                if st and st["status"] == "completed":
                    out.append({"kind": "critic_review", "ref_id": r["id"],
                                "title": f"Critic 质疑：「{_short(r.get('keyword') or r.get('question'), 40)}」",
                                "summary": _short(_stage_summary(st), 240),
                                "created_at": st.get("finished_at"),
                                "target": {"kind": "analysis_chain", "id": r["id"],
                                           "api": f"/api/team/runs/{r['id']}/replay"}})
            elif concl.get("conclusion"):
                out.append({"kind": "chain_conclusion", "ref_id": r["id"],
                            "title": f"分析结论（{concl.get('verdict_label') or concl.get('verdict')}）："
                                     f"「{_short(r.get('keyword') or r.get('question'), 40)}」",
                            "summary": _short(concl.get("conclusion"), 240),
                            "created_at": r.get("finished_at") or r.get("updated_at"),
                            "target": {"kind": "analysis_chain", "id": r["id"],
                                       "api": f"/api/team/runs/{r['id']}/replay"}})
    if agent == "Knowledge":
        for p in ctx["playbooks"][:limit]:
            out.append({"kind": "playbook", "ref_id": str(p["id"]),
                        "title": p["title"], "summary": f"场景：{p['scene']}",
                        "created_at": p.get("created_at"),
                        "target": {"kind": "playbook", "id": str(p["id"]),
                                   "api": "/api/knowledge/playbooks"}})
    if agent == "Supervisor":
        for td in ctx["todos"][:limit]:
            out.append({"kind": "supervisor_todo", "ref_id": td["id"],
                        "title": td["title"], "summary": _short(td["detail"], 240),
                        "status": td["status"], "created_at": td["created_at"],
                        "target": {"kind": "supervisor_todo", "id": td["id"],
                                   "api": "/api/team/supervisor/todos"}})
    out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return out[:limit]


def _artifact_summary(a):
    p = _loads(a.get("payload_json"))
    if not isinstance(p, dict):
        return ""
    for key in ("title", "summary", "conclusion", "product_name", "name"):
        if p.get(key):
            return str(p[key])
    sel = p.get("selection") or {}
    cand = p.get("candidate") or {}
    if cand.get("name"):
        return f"候选：{cand['name']}（{cand.get('verdict')}）"
    if sel.get("keyword"):
        return f"关键词：{sel['keyword']}"
    return ""


def _stage_summary(stage_row):
    out = _loads(stage_row.get("output_json"))
    if isinstance(out, dict):
        for key in ("summary", "conclusion", "text", "verdict"):
            if out.get(key):
                return str(out[key])
        ch = out.get("challenges") or []
        if ch:
            return f"{len(ch)} 条质疑：" + "；".join(
                _short(c.get("detail"), 60) for c in ch[:3] if isinstance(c, dict))
    return ""


def workbench(agent_id):
    if agent_id not in _ROSTER:
        raise TeamNotFound(f"Agent {agent_id} 不存在")
    ctx = _load_ctx()
    meta = _ROSTER[agent_id]
    tr = ctx["trace"][agent_id]
    outputs, detail = _agent_outputs(agent_id, ctx)
    items = _pending_items(agent_id, ctx)
    last_at, last_status = _last_run_status(agent_id, ctx)
    return {
        "agent": {"id": agent_id, "role": meta.get("role"),
                  "responsibilities": meta.get("responsibilities"),
                  "service_capabilities": meta.get("service_capabilities") or [],
                  "domain": DOMAIN_OF_AGENT[agent_id],
                  "domain_label": DOMAIN_LABELS[DOMAIN_OF_AGENT[agent_id]],
                  "today_runs": tr["today_runs"], "today_outputs": outputs,
                  "output_basis": _OUTPUT_BASIS[agent_id], "output_detail": detail,
                  "status": {"state": "awaiting_approval"
                             if _pending_count(agent_id, ctx, items) > 0
                             else ("active" if _is_today(last_at) else "idle"),
                             "last_run_at": last_at, "last_run_status": last_status}},
        "runs": _agent_runs(agent_id, ctx),
        "outputs": _agent_outputs_list(agent_id, ctx),
        "pending": items,
        "pending_count": _pending_count(agent_id, ctx, items),
        "cost": {"today": tr["cost_today"], "total": tr["cost_total"],
                 "basis": COST_BASIS},
        "sources": sources_status(),
        "generated_at": _now(),
    }


# ---------------------------------------------------------------- 流水线

_STAGE_STATUS = {"completed": "completed", "running": "running",
                 "failed": "failed", "pending": "waiting", "skipped": "skipped"}


def _step(key, label, agent, status, detail="", ref_id=None, last_at=None):
    return {"key": key, "label": label, "agent": agent, "status": status,
            "detail": detail, "ref_id": ref_id, "last_at": last_at}


def _idle_step(key, label, agent):
    return _step(key, label, agent, "idle", "无运行记录")


def _latest_team_step(ctx, agent):
    for run in ctx["team_runs"]:
        for s in run.get("steps") or []:
            if s.get("agent") == agent:
                return run, s
    return None, None


def _pipeline_art(pipeline, stage):
    return ((pipeline or {}).get("artifacts") or {}).get(stage)


def _selection_chain(ctx):
    pipe = ctx["pipelines"][0] if ctx["pipelines"] else None
    steps = []
    run, s = _latest_team_step(ctx, "Scout")
    if run:
        steps.append(_step("scout", "证据侦察", "Scout", "completed",
                           _short(s.get("conclusion"), 120), run.get("run_id"),
                           run.get("created_at")))
    elif pipe and _pipeline_art(pipe, "selection"):
        steps.append(_step("scout", "证据侦察", "Scout", "completed",
                           "选品链运行内含证据采集（真实商品/价格带）",
                           pipe["id"], pipe.get("created_at")))
    else:
        steps.append(_idle_step("scout", "证据侦察", "Scout"))
    run, s = _latest_team_step(ctx, "Selector")
    sel_art = _pipeline_art(pipe, "selection") if pipe else None
    if sel_art:
        cand = (sel_art.get("payload") or {}).get("candidate") or {}
        steps.append(_step("selector", "选品评分", "Selector", "completed",
                           f"候选：{cand.get('name')}（{cand.get('verdict')}）"
                           if cand else "选品报告已产出",
                           pipe["id"], pipe.get("created_at")))
    elif run:
        steps.append(_step("selector", "选品评分", "Selector", "completed",
                           _short(s.get("conclusion"), 120), run.get("run_id"),
                           run.get("created_at")))
    else:
        steps.append(_idle_step("selector", "选品评分", "Selector"))
    chain = ctx["chain_runs"][0] if ctx["chain_runs"] else None
    critic_stage = next((x for x in (chain or {}).get("stages", [])
                         if x["stage"] == "critic"), None)
    if critic_stage:
        steps.append(_step("critic", "Critic 质疑", "Critic",
                           _STAGE_STATUS.get(critic_stage["status"], "idle"),
                           _short(_stage_summary(critic_stage), 120),
                           chain["id"], critic_stage.get("finished_at")))
    else:
        steps.append(_idle_step("critic", "Critic 质疑", "Critic"))
    if pipe and pipe.get("status") == "awaiting_approval" \
            and pipe.get("current_gate") == "selection_go":
        steps.append(_step("conclusion", "结论（Go/No-Go）", "Selector",
                           "waiting_approval", "等待选品审批门决策",
                           pipe["id"], pipe.get("updated_at")))
    elif pipe and pipe.get("status") == "completed":
        steps.append(_step("conclusion", "结论（Go/No-Go）", "Selector",
                           "completed", "选品链已完成", pipe["id"],
                           pipe.get("updated_at")))
    elif pipe and pipe.get("status") == "rejected":
        steps.append(_step("conclusion", "结论（Go/No-Go）", "Selector",
                           "rejected", "选品链已被驳回", pipe["id"],
                           pipe.get("updated_at")))
    elif chain and chain.get("status") == "completed":
        concl = chain.get("conclusion") or {}
        steps.append(_step("conclusion", "结论（Go/No-Go）", "Selector",
                           "completed",
                           f"分析链结论：{concl.get('verdict_label') or concl.get('verdict')}",
                           chain["id"], chain.get("finished_at")))
    elif sel_art:
        steps.append(_step("conclusion", "结论（Go/No-Go）", "Selector",
                           "running", "选品报告已产出，结论推进中",
                           pipe["id"], pipe.get("updated_at")))
    else:
        steps.append(_idle_step("conclusion", "结论（Go/No-Go）", "Selector"))
    return {"id": "selection_chain", "name": "选品链", "steps": steps,
            "last_run_id": (pipe or {}).get("id") or (chain or {}).get("id"),
            "basis": "最近一次选品链运行（pipeline_runs）与深度分析链的阶段状态"}


def _support_chain(ctx):
    tickets = ctx["tickets"]
    steps = []
    if not tickets:
        return {"id": "support_chain", "name": "客服链",
                "steps": [_idle_step("triage", "分流与草稿", "Support"),
                          _idle_step("approval", "人工审批", "Supervisor"),
                          _idle_step("send", "发送", "Support")],
                "last_run_id": None, "basis": "最近工单状态；无工单记录"}
    latest = tickets[0]
    steps.append(_step("triage", "分流与草稿", "Support", "completed",
                       f"最近工单分类 {latest.get('category')}，草稿已生成",
                       latest["id"], latest.get("created_at")))
    pending = [t for t in tickets if t.get("status") == "pending_approval"]
    approved = [t for t in tickets if t.get("status") in
                ("pending_send", "sent", "resolved", "approved")]
    if pending:
        steps.append(_step("approval", "人工审批", "Supervisor",
                           "waiting_approval",
                           f"{len(pending)} 张工单等待批准",
                           pending[0]["id"], pending[0].get("created_at")))
    elif approved:
        steps.append(_step("approval", "人工审批", "Supervisor", "completed",
                           "最近工单已通过审批", approved[0]["id"],
                           approved[0].get("approved_at") or approved[0].get("created_at")))
    else:
        steps.append(_idle_step("approval", "人工审批", "Supervisor"))
    pending_send = [t for t in tickets if t.get("status") == "pending_send"]
    sent = [t for t in tickets if t.get("status") in ("sent", "resolved")]
    if pending_send:
        steps.append(_step("send", "发送", "Support", "waiting",
                           f"{len(pending_send)} 条回复待发送",
                           pending_send[0]["id"], pending_send[0].get("created_at")))
    elif sent:
        steps.append(_step("send", "发送", "Support", "completed",
                           "最近回复已发送", sent[0]["id"],
                           sent[0].get("sent_at") or sent[0].get("created_at")))
    else:
        steps.append(_step("send", "发送", "Support", "idle",
                           "尚无已发送回复（批准后才发送）"))
    return {"id": "support_chain", "name": "客服链", "steps": steps,
            "last_run_id": latest["id"],
            "basis": "最近工单状态（tickets）；批准前不自动发送"}


def _analysis_chain_view(ctx):
    try:
        from ..agents.analysis_chain import STAGES
    except Exception:
        STAGES = [("understand", "任务理解"), ("plan", "调查计划"),
                  ("gather", "取证"), ("experts", "多专家分析"),
                  ("critic", "Critic 质疑"), ("synthesize", "结论合成")]
    agent_of = {"understand": "Supervisor", "plan": "Supervisor",
                "gather": "Scout", "experts": "Selector",
                "critic": "Critic", "synthesize": "Reporter"}
    chain = ctx["chain_runs"][0] if ctx["chain_runs"] else None
    steps = []
    for key, label in STAGES:
        if not chain:
            steps.append(_idle_step(key, label, agent_of.get(key, "Supervisor")))
            continue
        st = next((x for x in chain["stages"] if x["stage"] == key), None)
        if not st:
            steps.append(_idle_step(key, label, agent_of.get(key, "Supervisor")))
            continue
        detail = _short(_stage_summary(st), 120)
        if st["status"] == "failed" and st.get("error"):
            detail = _short(st["error"], 120)
        steps.append(_step(key, label, agent_of.get(key, "Supervisor"),
                           _STAGE_STATUS.get(st["status"], "idle"), detail,
                           chain["id"], st.get("finished_at") or st.get("started_at")))
    return {"id": "analysis_chain", "name": "深度分析链（六阶段）",
            "steps": steps, "last_run_id": (chain or {}).get("id"),
            "basis": "最近一次深度分析链运行的 analysis_stages 状态"}


def _listing_chain(ctx):
    pipe = ctx["pipelines"][0] if ctx["pipelines"] else None
    # 物料步取最近一次含 listing 产物的运行（最新运行可能还停在选品门）
    lst_pipe = next((p for p in ctx["pipelines"]
                     if _pipeline_art(p, "listing")), None)
    steps = []
    sel_art = _pipeline_art(pipe, "selection") if pipe else None
    if sel_art:
        steps.append(_step("selector", "选品结论", "Selector", "completed",
                           "选品报告已产出", pipe["id"], pipe.get("created_at")))
    else:
        steps.append(_idle_step("selector", "选品结论", "Selector"))
    lst_art = _pipeline_art(lst_pipe, "listing") if lst_pipe else None
    lst_payload = (lst_art or {}).get("payload") or {}
    if lst_art:
        steps.append(_step("listing", "物料生成", "Listing", "completed",
                           f"物料状态：{lst_art.get('status')}"
                           + ("（需 LLM 配置）" if lst_payload.get("needs_llm") else ""),
                           lst_pipe["id"], lst_pipe.get("updated_at")))
        guard = lst_payload.get("guardrail") or lst_payload.get("quality") \
            or lst_payload.get("guardrail_result")
        if guard is not None:
            steps.append(_step("guardrail", "护栏校验", "Listing", "completed",
                               _short(json.dumps(guard, ensure_ascii=False, default=str), 120),
                               lst_pipe["id"], lst_pipe.get("updated_at")))
        else:
            steps.append(_step("guardrail", "护栏校验", "Listing", "completed",
                               "护栏随物料生成执行（产物未单列护栏结果）",
                               lst_pipe["id"], lst_pipe.get("updated_at")))
    else:
        steps.append(_idle_step("listing", "物料生成", "Listing"))
        steps.append(_idle_step("guardrail", "护栏校验", "Listing"))
    exp_pipe = lst_pipe or pipe
    if exp_pipe and exp_pipe.get("status") == "completed":
        steps.append(_step("export", "导出", "Listing", "completed",
                           "选品链已完成，物料可导出", exp_pipe["id"],
                           exp_pipe.get("updated_at")))
    elif lst_art and lst_art.get("status") == "finalized":
        steps.append(_step("export", "导出", "Listing", "completed",
                           "物料已定稿，可导出", lst_pipe["id"],
                           lst_pipe.get("updated_at")))
    elif exp_pipe and exp_pipe.get("status") == "awaiting_approval" \
            and exp_pipe.get("current_gate") == "listing_final":
        steps.append(_step("export", "导出", "Listing", "waiting_approval",
                           "等待物料定稿审批后导出", exp_pipe["id"],
                           exp_pipe.get("updated_at")))
    elif lst_art:
        steps.append(_step("export", "导出", "Listing", "waiting",
                           "物料为草稿，定稿后可导出", lst_pipe["id"],
                           lst_pipe.get("updated_at")))
    else:
        steps.append(_idle_step("export", "导出", "Listing"))
    return {"id": "listing_chain", "name": "上架链", "steps": steps,
            "last_run_id": (lst_pipe or pipe or {}).get("id"),
            "basis": "物料步取最近一次含 listing 产物的选品链运行；导出步按其定稿/审批门状态"}


def pipelines():
    ctx = _load_ctx()
    return {"items": [_selection_chain(ctx), _support_chain(ctx),
                      _analysis_chain_view(ctx), _listing_chain(ctx)],
            "sources": sources_status(), "generated_at": _now()}


# ---------------------------------------------------------------- 运行回放

def _payload_summaries(payload):
    if not isinstance(payload, dict):
        return "", _short(payload, 200)
    inp = ""
    for key in ("goal", "question", "action", "message", "input", "tool"):
        if payload.get(key):
            inp = _short(payload[key], 200)
            break
    out = ""
    for key in ("conclusion", "summary", "status", "verdict", "output",
                "decision", "gate_label"):
        if payload.get(key):
            out = _short(payload[key], 200)
            break
    if not out and payload.get("approvals"):
        out = f"{len(payload['approvals'])} 项待批准"
    return inp, out


def replay(run_id):
    ctx = _load_ctx()
    events = _safe(lambda: db.list_trace(run_id), [])
    chain = next((r for r in ctx["chain_runs"] if r["id"] == run_id), None)
    if chain is None:
        rows = _rows("SELECT id, question, market, status, decision_type, keyword,"
                     " conclusion_json, created_at, updated_at, finished_at"
                     " FROM analysis_chain_runs WHERE id=?", (run_id,))
        if rows:
            chain = rows[0]
            chain["conclusion"] = _loads(chain.get("conclusion_json"))
            chain["stages"] = _rows(
                "SELECT run_id, stage, seq, status, started_at, finished_at,"
                " duration_ms, input_json, output_json, evidence_refs_json, error"
                " FROM analysis_stages WHERE run_id=? ORDER BY seq", (run_id,))
    pipe = next((p for p in ctx["pipelines"] if p["id"] == run_id), None)
    team_run = _safe(lambda: db.get_run(run_id), None)
    analysis = _safe(lambda: db.get_analysis(run_id), None)
    if not events and not chain and not pipe and not team_run and not analysis:
        raise TeamNotFound(f"运行 {run_id} 不存在")

    timeline = []
    for e in events:
        payload = e.get("payload") or {}
        inp, out = _payload_summaries(payload)
        tool = payload.get("tool") or payload.get("tool_name") \
            if e["event_type"] in ("tool_call", "tool_audit") else None
        timeline.append({
            "source": "trace", "seq": e.get("seq"), "at": e.get("created_at"),
            "event_type": e["event_type"], "agent": e.get("agent"),
            "node": e.get("node"), "tool": tool,
            "duration_ms": e.get("duration_ms"),
            "tokens_in": e.get("tokens_in") or 0,
            "tokens_out": e.get("tokens_out") or 0,
            "cost_usd": e.get("cost_usd") or 0.0,
            "cost_note": e.get("cost_note"),
            "executor": e.get("executor"), "model": e.get("model"),
            "input_summary": inp, "output_summary": out,
        })
    if chain:
        try:
            from ..agents.analysis_chain import STAGE_LABELS
        except Exception:
            STAGE_LABELS = {}
        for s in chain["stages"]:
            out_obj = _loads(s.get("output_json"))
            in_obj = _loads(s.get("input_json"))
            refs = _loads(s.get("evidence_refs_json"), [])
            timeline.append({
                "source": "analysis_stage", "seq": 1000 + (s.get("seq") or 0),
                "at": s.get("started_at"), "finished_at": s.get("finished_at"),
                "event_type": f"stage:{s['stage']}",
                "stage": s["stage"],
                "stage_label": STAGE_LABELS.get(s["stage"], s["stage"]),
                "status": s["status"], "agent": None, "node": s["stage"],
                "tool": None, "duration_ms": s.get("duration_ms"),
                "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
                "cost_note": None,
                "input_summary": _short(_stage_summary({"output_json": json.dumps(in_obj, ensure_ascii=False, default=str)}) if in_obj else "", 200),
                "output_summary": _short(_stage_summary(s), 240),
                "evidence_refs": refs if isinstance(refs, list) else [],
                "evidence_count": len(refs) if isinstance(refs, list) else 0,
                "error": s.get("error"),
            })
    if pipe:
        for stage, art in (pipe.get("artifacts") or {}).items():
            timeline.append({
                "source": "pipeline_artifact", "seq": 2000, "at": pipe.get("updated_at"),
                "event_type": f"artifact:{art.get('kind')}", "stage": stage,
                "status": art.get("status"), "agent": None, "node": stage,
                "tool": None, "duration_ms": None, "tokens_in": 0,
                "tokens_out": 0, "cost_usd": 0.0, "cost_note": None,
                "input_summary": "", "output_summary": _short(
                    _artifact_summary({"payload_json": json.dumps(art.get("payload") or {}, ensure_ascii=False, default=str)}), 240),
            })
    timeline.sort(key=lambda x: (str(x.get("at") or ""), x.get("seq") or 0))

    kind = ("analysis_chain" if chain else "pipeline" if pipe
            else "team_run" if team_run else "analysis" if analysis else "trace")
    status = ((chain or {}).get("status") or (pipe or {}).get("status")
              or (team_run or {}).get("status") or (analysis or {}).get("status"))
    total_cost = round(sum(t["cost_usd"] for t in timeline), 6)
    total_ms = sum(t["duration_ms"] or 0 for t in timeline)
    agents = sorted({t["agent"] for t in timeline if t.get("agent")})
    return {
        "run_id": run_id, "kind": kind, "status": status,
        "timeline": timeline, "total": len(timeline),
        "summary": {"total_duration_ms": total_ms, "total_cost_usd": total_cost,
                    "agents": agents,
                    "trace_events": len(events),
                    "stage_records": len((chain or {}).get("stages") or []),
                    "cost_basis": COST_BASIS},
        "conclusion": (chain or {}).get("conclusion") if chain else None,
        "generated_at": _now(),
    }


# ---------------------------------------------------------------- 驻场卡

def _domain_pending(domain, ctx):
    """业务域原生待批准/待处理事项。"""
    items = []
    if domain == "products":
        for a in ("Selector", "Listing", "Launch"):
            items += [i for i in _pending_items(a, ctx)
                      if i["type"].startswith(("pipeline_gate", "team_run_approval"))]
    elif domain == "customers":
        items = _pending_items("Support", ctx)
    elif domain == "orders":
        data = _orders()
        if data:
            for o in data["items"]:
                if o["status"] == "pending_ship":
                    items.append({"type": "order_pending_ship", "id": str(o["id"]),
                                  "title": f"订单待发货：{o.get('order_no')}「{_short(o.get('product_name'), 40)}」",
                                  "created_at": o.get("ordered_at"),
                                  "target": {"kind": "order", "id": str(o["id"]),
                                             "api": f"/api/orders/{o['id']}"}})
                elif o["status"] == "refunding":
                    items.append({"type": "order_refunding", "id": str(o["id"]),
                                  "title": f"订单退款中：{o.get('order_no')}「{_short(o.get('product_name'), 40)}」",
                                  "created_at": o.get("ordered_at"),
                                  "target": {"kind": "order", "id": str(o["id"]),
                                             "api": f"/api/orders/{o['id']}"}})
    elif domain == "inventory":
        data = _inventory_alerts()
        if data:
            for s in data["items"]:
                items.append({"type": "inventory_alert", "id": str(s["id"]),
                              "title": f"低库存：{s.get('product_name')}（{s.get('sku_code')}）"
                                       f" 现存 {s.get('quantity')} ≤ 阈值 {s.get('alert_threshold')}",
                              "created_at": s.get("updated_at"),
                              "target": {"kind": "inventory_sku", "id": str(s["id"]),
                                         "api": "/api/inventory/alerts"}})
    elif domain == "marketing":
        campaigns = _campaigns() or []
        soon = (datetime.now(timezone.utc).date() + timedelta(days=7)).isoformat()
        for cp in campaigns:
            if cp.get("status") == "preparing" and str(cp.get("start_date") or "") <= soon:
                items.append({"type": "campaign_upcoming", "id": str(cp["id"]),
                              "title": f"活动待启动：{cp.get('name')}（{cp.get('start_date')} 开始）",
                              "created_at": cp.get("created_at"),
                              "target": {"kind": "campaign", "id": str(cp["id"]),
                                         "api": "/api/marketing/campaigns"}})
    elif domain == "today":
        items = _pending_items("Supervisor", ctx)
    return items[:20]


def _domain_outputs(domain, ctx):
    out = []
    if domain == "products":
        for p in ctx["pipelines"][:5]:
            sel = _pipeline_art(p, "selection") or {}
            cand = (sel.get("payload") or {}).get("candidate") or {}
            out.append({"kind": "pipeline", "ref_id": p["id"],
                        "title": f"选品链：「{p.get('category')}」{p.get('status')}",
                        "summary": f"候选 {cand.get('name')}（{cand.get('verdict')}）" if cand else "",
                        "created_at": p.get("updated_at") or p.get("created_at")})
        for a in ctx["artifacts"]:
            if a["kind"] in ("listing_material", "listing_strategy", "launch_plan"):
                out.append({"kind": a["kind"], "ref_id": a["id"],
                            "title": f"{a['kind']}（{a['status']}）",
                            "summary": _short(_artifact_summary(a), 160),
                            "created_at": a["created_at"]})
    elif domain == "customers":
        for t in ctx["tickets"][:5]:
            out.append({"kind": "ticket", "ref_id": t["id"],
                        "title": f"工单（{_ticket_category_label(t)}）{_ticket_status_label(t)}",
                        "summary": _short(t.get("draft"), 160),
                        "created_at": t.get("created_at")})
    elif domain == "orders":
        data = _orders(limit=5)
        if data:
            for o in data["items"][:5]:
                out.append({"kind": "order", "ref_id": str(o["id"]),
                            "title": f"{o.get('order_no')}「{_short(o.get('product_name'), 40)}」",
                            "summary": f"状态 {o.get('status_label') or o.get('status')}，金额 {o.get('amount')}",
                            "created_at": o.get("ordered_at")})
    elif domain == "inventory":
        rows = _rows("SELECT id, sku_code, product_name, quantity, updated_at"
                     " FROM inventory_skus ORDER BY updated_at DESC LIMIT 5")
        for s in rows:
            out.append({"kind": "inventory_sku", "ref_id": str(s["id"]),
                        "title": f"{s['product_name']}（{s['sku_code']}）",
                        "summary": f"现存 {s['quantity']}", "created_at": s["updated_at"]})
    elif domain == "marketing":
        for cp in (_campaigns() or [])[:5]:
            out.append({"kind": "campaign", "ref_id": str(cp["id"]),
                        "title": cp.get("name"),
                        "summary": f"{cp.get('start_date')} ~ {cp.get('end_date')}，{cp.get('status_label') or cp.get('status')}",
                        "created_at": cp.get("created_at")})
    elif domain == "insight":
        for h in _hotspots(5):
            out.append({"kind": "hotspot", "ref_id": str(h.get("id") or h.get("title")),
                        "title": _short(h.get("title"), 80),
                        "summary": f"velocity {h.get('velocity')}，佐证 {h.get('corroboration')}",
                        "created_at": h.get("fetched_at") or h.get("created_at")})
    elif domain == "analysis":
        for r in ctx["chain_runs"][:5]:
            concl = r.get("conclusion") or {}
            out.append({"kind": "analysis_chain", "ref_id": r["id"],
                        "title": f"「{_short(r.get('keyword') or r.get('question'), 50)}」{r.get('status')}",
                        "summary": _short(concl.get("conclusion"), 160),
                        "created_at": r.get("finished_at") or r.get("updated_at")})
        for r in ctx["reports"][:3]:
            out.append({"kind": "report", "ref_id": r["id"],
                        "title": f"{r['kind']} 报告（{r['report_date']}）",
                        "summary": "", "created_at": r["created_at"]})
    elif domain == "knowledge":
        for p in ctx["playbooks"][:5]:
            out.append({"kind": "playbook", "ref_id": str(p["id"]),
                        "title": p["title"], "summary": f"场景：{p['scene']}",
                        "created_at": p.get("created_at")})
    elif domain == "today":
        for td in ctx["todos"][:5]:
            out.append({"kind": "supervisor_todo", "ref_id": td["id"],
                        "title": td["title"], "summary": _short(td["detail"], 160),
                        "created_at": td["created_at"]})
    out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return out[:5]


# ---- refactor-rc：驻场工作面板可操作字段（outputs/pending.action/主动作） ----

DOMAIN_ALIASES = {
    "selection": "products", "listing": "products", "product": "products",
    "support": "customers", "customer": "customers",
    "hotspots": "insight", "hotspot": "insight", "market": "insight",
    "review": "analysis", "data": "analysis",
    "order": "orders",
}

# 产出物 kind → 前端处理页路由（RouteKey）；未知 kind 回团队中心工作台。
_OUTPUT_ROUTE = {
    "pipeline": "selection", "selection_report": "selection",
    "listing_material": "listing", "listing_strategy": "listing",
    "launch_plan": "products", "ticket": "support",
    "order": "orders", "inventory_sku": "inventory",
    "campaign": "marketing", "hotspot": "hotspots",
    "analysis_chain": "analysis", "report": "review",
    "playbook": "knowledge", "supervisor_todo": "today",
}

# 每域主动作：Supervisor 巡检（POST /api/team/supervisor/today 汇总各域
# 真实数据生成今日待办，同日去重）+ 域内直达路由。
_PRIMARY_ACTION = {
    "products": ("选品巡检", "selection"),
    "orders": ("订单巡检", "orders"),
    "inventory": ("库存巡检", "inventory"),
    "customers": ("客服巡检", "support"),
    "marketing": ("活动巡检", "marketing"),
    "insight": ("热点巡检", "hotspots"),
    "analysis": ("经营巡检", "review"),
    "knowledge": ("知识巡检", "knowledge"),
    "today": ("生成今日编排", "today"),
}


def _pending_action(item, domain):
    """为 pending 项补可操作标识：前端据 action.kind 调已有批准接口。

    actionable=True 的 kind：ticket_approve（工单批准）、pipeline_gate
    （选品链审批门，含 gate）、team_run_resume（团队运行审批）、
    proposal_decide（自动化提案）、supervisor_todo_decide（编排待办）。
    其余为 navigate（跳转对应域页人工处理），actionable=False。
    """
    type_ = str(item.get("type") or "")
    target = item.get("target") or {}
    tid = str(item.get("id") or target.get("id") or "")
    if type_ == "support_approval":
        return {"kind": "ticket_approve", "id": tid, "actionable": True,
                "api": "/api/support/tickets", "route": "support"}
    if type_.startswith("pipeline_gate:"):
        return {"kind": "pipeline_gate", "id": tid, "actionable": True,
                "gate": type_.split(":", 1)[1],
                "api": f"/api/pipeline/{tid}", "route": "selection"}
    if type_.startswith("team_run_approval:"):
        run_id = str(target.get("id") or tid)
        return {"kind": "team_run_resume", "id": run_id, "actionable": True,
                "api": f"/api/team/runs/{run_id}", "route": "today"}
    if type_ == "automation_proposal":
        return {"kind": "proposal_decide", "id": tid, "actionable": True,
                "api": "/api/automation/proposals", "route": "today"}
    if type_.startswith("supervisor_todo:"):
        return {"kind": "supervisor_todo_decide", "id": tid,
                "actionable": True, "api": "/api/team/supervisor/todos",
                "route": "today"}
    route = {"order_pending_ship": "orders", "order_refunding": "orders",
             "inventory_alert": "inventory",
             "campaign_upcoming": "marketing",
             "support_pending_send": "support"}.get(type_, "team")
    return {"kind": "navigate", "id": tid, "actionable": False,
            "api": target.get("api"), "route": route}


def _pending_source_agent(item, domain):
    type_ = str(item.get("type") or "")
    if type_.startswith("pipeline_gate:"):
        return GATE_AGENT.get(type_.split(":", 1)[1], "Selector")
    if type_.startswith("order_"):
        return "Order"
    if type_.startswith("support_"):
        return "Support"
    if type_.startswith("team_run_approval:selection"):
        return "Selector"
    if type_.startswith("team_run_approval:support"):
        return "Support"
    if type_ == "inventory_alert":
        return "Inventory"
    if type_ == "campaign_upcoming":
        return "Campaign"
    agents = DOMAIN_AGENTS.get(domain) or ["Supervisor"]
    return agents[0]


def _normalize_outputs(raw_outputs):
    """recent_outputs → outputs：统一 kind/title/at/ref（保留旧字段）。"""
    out = []
    for o in raw_outputs or []:
        kind = str(o.get("kind") or "output")
        ref_id = str(o.get("ref_id") or o.get("id") or "")
        out.append({
            "kind": kind,
            "title": _short(o.get("title") or kind, 120),
            "at": o.get("created_at") or o.get("at"),
            "ref": {"kind": kind, "id": ref_id,
                    "route": _OUTPUT_ROUTE.get(kind, "team")},
            "summary": _short(o.get("summary"), 240),
            # 向后兼容旧字段
            "ref_id": ref_id, "created_at": o.get("created_at") or o.get("at"),
        })
    return out


_RUNNING_STATUSES = ("running", "in_progress", "executing", "processing")
_STAGE_LABELS = {"understand": "任务理解", "plan": "调查计划",
                 "gather": "证据采集", "experts": "多专家分析",
                 "critic": "Critic 质疑", "synthesize": "结论合成"}


def _elapsed_seconds(started_at):
    dt = _parse_dt(started_at) if started_at else None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))


def _running_tasks(ctx, domain=None):
    """运行中任务实时行：Agent/当前工具或阶段/已耗时（真实运行数据）。

    来源：团队运行（runs，status=running 类）取最近步骤动作为当前
    工具；深度分析链（analysis_chain_runs）取第一个未完成阶段；
    选品链（pipeline_runs）取当前阶段。domain 非空时只取该域
    驻场 Agent 相关任务。
    """
    domain_agents = set(DOMAIN_AGENTS.get(domain) or []) if domain else None
    out = []
    for run in ctx["team_runs"]:
        if str(run.get("status")) not in _RUNNING_STATUSES:
            continue
        steps = run.get("steps") or []
        agent = (steps[-1].get("agent") if steps else None) or "Supervisor"
        if domain_agents is not None and agent not in domain_agents \
                and DOMAIN_OF_AGENT.get(agent) != domain:
            continue
        tool = _short((steps[-1] or {}).get("action"), 80) if steps else "团队协作运行"
        started = run.get("created_at")
        out.append({"agent": agent, "task": _short(run.get("goal"), 100),
                    "current_tool": tool or "团队协作运行",
                    "started_at": started,
                    "elapsed_seconds": _elapsed_seconds(started),
                    "ref": {"kind": "team_run", "id": run.get("run_id"),
                            "route": "today"}})
    for r in ctx["chain_runs"]:
        if str(r.get("status")) not in _RUNNING_STATUSES:
            continue
        stage = next((s for s in r["stages"]
                      if s["status"] in ("running", "pending")), None)
        stage_key = (stage or {}).get("stage") or "gather"
        agent = {"understand": "Supervisor", "plan": "Supervisor",
                 "gather": "Scout", "experts": "Selector",
                 "critic": "Critic", "synthesize": "Reporter"}.get(stage_key, "Supervisor")
        if domain_agents is not None and agent not in domain_agents \
                and DOMAIN_OF_AGENT.get(agent) != domain \
                and domain not in ("products", "analysis", "today"):
            continue
        started = (stage or {}).get("started_at") or r.get("created_at")
        out.append({"agent": agent,
                    "task": _short(r.get("keyword") or r.get("question"), 100),
                    "current_tool": _STAGE_LABELS.get(stage_key, stage_key),
                    "started_at": started,
                    "elapsed_seconds": _elapsed_seconds(started),
                    "ref": {"kind": "analysis_chain", "id": r["id"],
                            "route": "analysis"}})
    for p in ctx["pipelines"]:
        if str(p.get("status")) not in _RUNNING_STATUSES:
            continue
        if domain_agents is not None and domain not in ("products", "today"):
            continue
        started = p.get("updated_at") or p.get("created_at")
        out.append({"agent": "Selector",
                    "task": f"选品链：「{p.get('category')}」",
                    "current_tool": "选品链推进",
                    "started_at": started,
                    "elapsed_seconds": _elapsed_seconds(started),
                    "ref": {"kind": "pipeline", "id": p["id"],
                            "route": "selection"}})
    out.sort(key=lambda x: str(x.get("started_at") or ""), reverse=True)
    return out[:10]


def _domain_agent_entry(agent, domain, ctx, pending_count, outputs_count):
    """驻场 Agent 条目：名册 Agent 走 _agent_overview；Order/
    Inventory/Campaign 以域待批准/产出合成（state 由真实计数推导）。"""
    if agent in _ROSTER:
        ov = _agent_overview(agent, ctx)
        return {"id": agent, "label": agent, "role": ov["role"],
                "responsibilities": ov["responsibilities"],
                "state": ov["status"]["state"],
                "last_run_at": ov["status"]["last_run_at"],
                "last_run_status": ov["status"]["last_run_status"],
                "today_outputs": ov["today_outputs"]}, ov
    meta = DOMAIN_AGENT_META.get(agent, {"label": agent, "role": "",
                                         "responsibilities": ""})
    state = "awaiting_approval" if pending_count > 0 else "idle"
    return {"id": agent, "label": meta["label"], "role": meta["role"],
            "responsibilities": meta["responsibilities"],
            "state": state, "last_run_at": None, "last_run_status": None,
            "today_outputs": outputs_count}, None


def resident(domain):
    requested = domain
    domain = DOMAIN_ALIASES.get(domain, domain)
    if domain not in DOMAIN_AGENTS:
        raise TeamNotFound(f"业务域 {requested} 不存在")
    ctx = _load_ctx()
    pending = _domain_pending(domain, ctx)
    recent = _domain_outputs(domain, ctx)
    running = _running_tasks(ctx, domain)
    agents = []
    doing = None
    for a in DOMAIN_AGENTS[domain]:
        entry, ov = _domain_agent_entry(a, domain, ctx,
                                        len(pending), len(recent))
        if running and entry["state"] == "idle":
            entry["state"] = "running"
        agents.append(entry)
        last_at = entry["last_run_at"]
        if ov is not None and last_at and (doing is None or str(last_at) > str(doing["at"])):
            run, s = _latest_team_step(ctx, a)
            _st = ov["status"]["last_run_status"] or ""
            _st_cn = {"resolved": "已处理", "completed": "已完成", "done": "已完成",
                      "running": "运行中", "failed": "失败", "error": "异常",
                      "awaiting_approval": "待批准", "approved": "已批准",
                      "rejected": "已驳回", "blocked": "已拦截"}.get(_st, _st or "—")
            doing = {"agent": a, "at": last_at,
                     "action": _short((s or {}).get("action") or
                                      f"{a} 最近活动（{_st_cn}）", 120),
                     "ref_id": (run or {}).get("run_id")}
    if running:
        doing = {"agent": running[0]["agent"],
                 "at": running[0]["started_at"],
                 "action": f"正在{running[0]['current_tool']}：{running[0]['task']}",
                 "ref_id": running[0]["ref"]["id"]}
    native_ids = {i["id"] for i in pending}
    todo_items = []
    for td in ctx["todos"]:
        if td["status"] == "pending" and td["domain"] == domain:
            refs = {str(r.get("id")) for r in td["refs"] if isinstance(r, dict)}
            if refs & native_ids:
                continue
            todo_items.append({"type": f"supervisor_todo:{td['type']}", "id": td["id"],
                               "title": td["title"], "created_at": td["created_at"],
                               "target": {"kind": "supervisor_todo", "id": td["id"],
                                          "api": "/api/team/supervisor/todos"}})
    all_pending = pending + todo_items
    for item in all_pending:
        item["action"] = _pending_action(item, domain)
        item["source_agent"] = _pending_source_agent(item, domain)
    label, route = _PRIMARY_ACTION.get(domain, ("巡检", "today"))
    visible = len(all_pending) > 0 or len(running) > 0
    return {
        "domain": domain, "requested_domain": requested,
        "domain_label": DOMAIN_LABELS[domain],
        "agents": agents, "doing": doing,
        "doing_text": (doing or {}).get("action") or "",
        "sub_actions": DOMAIN_SUB_ACTIONS.get(domain, []),
        "recent_outputs": recent,
        "outputs": _normalize_outputs(recent),
        "pending": all_pending, "pending_count": len(all_pending),
        "running": running, "running_count": len(running),
        # 显形规则（P0-7）：仅有待批准或运行中任务时前端显形横幅。
        "visible": visible,
        "visibility_basis": "有待批准事项或运行中任务时显形，无事不显示",
        "primary_action": {
            "key": "supervisor_scan", "label": label,
            "api": "/api/team/supervisor/today", "method": "POST",
            "route": route,
            "basis": "Supervisor 汇总各域真实数据生成今日待办（同日去重），"
                     "不自动发送/下单/批准审批门",
        },
        "sources": sources_status(), "generated_at": _now(),
    }


IGNORE_REASONS = ("不适合我的店铺", "时机不对", "证据不足", "已用其他方式处理", "其他")


def ignore_proposal(proposal_id, reason, actor="human"):
    """忽略自动化提案并记录反馈原因（refactor-rc 建议卡商家化）。

    复用提案决策通道置 rejected；忽略原因单独留痕于
    proposal_ignores，供后续挖掘质量复盘。
    """
    reason = _short(reason, 60) or "其他"
    proposal = _safe(lambda: db.get_proposal(proposal_id), None)
    if not proposal:
        raise TeamNotFound("提案不存在")
    if proposal.get("status") != "pending":
        raise TeamConflict("提案已被处理，不能重复忽略")
    ensure_schema()
    now = _now()
    if not db.decide_proposal(proposal_id, "rejected", actor, now):
        raise TeamConflict("提案状态已变更，请刷新后重试")
    c = db.conn()
    c.execute("INSERT INTO proposal_ignores(id, proposal_id, reason, actor,"
              " created_at) VALUES(?,?,?,?,?)",
              (f"ign-{uuid.uuid4().hex[:10]}", proposal_id, reason, actor, now))
    c.commit()
    c.close()
    return {"proposal_id": proposal_id, "status": "rejected",
            "ignore_reason": reason, "decided_by": actor, "decided_at": now}


# ---------------------------------------------------------------- Supervisor 编排

def _insert_todo(todo_date, type_, title, detail, agent, domain, refs, dedupe_key):
    ensure_schema()
    tid = f"todo-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    cur = c.execute(
        "INSERT OR IGNORE INTO supervisor_todos(id,todo_date,type,title,detail,"
        "source_agent,domain,refs_json,dedupe_key,status,action_result_json,"
        "created_at,decided_at,decided_by,decision_note)"
        " VALUES(?,?,?,?,?,?,?,?,?,'pending',NULL,?,NULL,NULL,NULL)",
        (tid, todo_date, type_, title, detail, agent, domain,
         json.dumps(refs, ensure_ascii=False), dedupe_key, _now()))
    c.commit()
    created = cur.rowcount > 0
    c.close()
    return tid if created else None


def _parse_dt(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def generate_today():
    """Supervisor 每日编排：汇总各域真实数据生成今日待办（同日去重）。"""
    ctx = _load_ctx()
    date = today_str()
    created, skipped = [], 0
    by_type = {}

    def add(type_, title, detail, agent, domain, refs, dedupe_key):
        nonlocal skipped
        tid = _insert_todo(date, type_, title, detail, agent, domain, refs, dedupe_key)
        if tid:
            created.append({"id": tid, "type": type_, "title": title,
                            "source_agent": agent, "domain": domain, "refs": refs})
            by_type[type_] = by_type.get(type_, 0) + 1
        else:
            skipped += 1

    # 1) 客服待批
    for t in ctx["tickets"]:
        if t.get("status") == "pending_approval":
            add("support_approval",
                f"客服工单待批准：{_short(t.get('text'), 50)}",
                f"分类 {t.get('category')}，优先级 {t.get('priority')}；"
                f"草稿已生成，批准后需在工单处人工确认发送",
                "Support", "customers",
                [{"kind": "ticket", "id": t["id"]}], f"support_approval:{t['id']}")
    # 2) 选品链审批门
    gate_type = {"selection_go": "selection_gate", "listing_final": "listing_gate",
                 "launch_plan": "launch_gate"}
    for p in ctx["pipelines"]:
        gate = p.get("current_gate")
        if p.get("status") == "awaiting_approval" and gate in gate_type:
            add(gate_type[gate],
                f"{GATE_LABEL[gate]}：「{p.get('category')}」选品链",
                "选品链停在审批门，批准本待办仅表示跟进处理，"
                "审批门本身仍需在选品链处人工决策",
                GATE_AGENT[gate], "products",
                [{"kind": "pipeline", "id": p["id"], "gate": gate}],
                f"{gate_type[gate]}:{p['id']}:{gate}")
    # 3) 分析链 Go 结论 → 选品建议
    for r in ctx["chain_runs"]:
        concl = r.get("conclusion") or {}
        if r.get("status") == "completed" and concl.get("verdict") == "go":
            add("selection_suggestion",
                f"选品建议：「{r.get('keyword') or _short(r.get('question'), 30)}」分析结论 Go",
                _short(concl.get("conclusion"), 200),
                "Selector", "products",
                [{"kind": "analysis_chain", "id": r["id"],
                  "keyword": r.get("keyword")}],
                f"selection_suggestion:chain:{r['id']}")
    # 4) 团队运行 Go 候选 → 选品建议
    for run in ctx["team_runs"]:
        if not _is_today(run.get("created_at")):
            continue
        for cand in (run.get("conclusions") or {}).get("selection") or []:
            if cand.get("verdict") == "go":
                add("selection_suggestion",
                    f"选品建议：{cand.get('name')}（团队运行 Go 候选）",
                    f"来自团队运行 {run.get('run_id')} 的选品结论，待批准后生成调查任务",
                    "Selector", "products",
                    [{"kind": "team_run", "id": run.get("run_id"),
                      "candidate_id": cand.get("id"), "keyword": cand.get("name")}],
                    f"selection_suggestion:run:{run.get('run_id')}:{cand.get('id')}")
    # 5) 热点 → 选品建议（Trend）
    for h in _hotspots(3):
        title = h.get("title") or ""
        if not title:
            continue
        add("selection_suggestion",
            f"热点选品建议：{_short(title, 50)}",
            f"热点 velocity {h.get('velocity')}，佐证分 {h.get('corroboration')}；"
            "内容热度不等于销量，批准后生成选品调查任务核实",
            "Trend", "insight",
            [{"kind": "hotspot", "id": str(h.get("id") or title), "keyword": title}],
            f"selection_suggestion:hotspot:{title}")
    # 6) 库存预警（防御式）
    inv = _inventory_alerts()
    if inv:
        for s in inv["items"][:10]:
            suggested = max((s.get("alert_threshold") or 0) * 2 - (s.get("quantity") or 0),
                            s.get("alert_threshold") or 0, 1)
            add("inventory_alert",
                f"库存预警：{s.get('product_name')}（{s.get('sku_code')}）",
                f"现存 {s.get('quantity')} ≤ 预警阈值 {s.get('alert_threshold')}；"
                f"建议补货 {suggested}（启发式：阈值×2−现存，待人工确认）",
                "Supervisor", "inventory",
                [{"kind": "inventory_sku", "id": str(s["id"]),
                  "sku_code": s.get("sku_code")}],
                f"inventory_alert:{s['id']}")
    # 7) 订单异常（防御式）：超时未发货 / 退款中
    orders_data = _orders()
    if orders_data:
        now = datetime.now(timezone.utc)
        for o in orders_data["items"]:
            if o["status"] == "pending_ship":
                ordered = _parse_dt(o.get("ordered_at"))
                if ordered and (now - ordered) > timedelta(hours=48):
                    add("order_anomaly",
                        f"订单超时未发货：{o.get('order_no')}",
                        f"下单 {o.get('ordered_at')}，已超过 48 小时未发货；"
                        f"商品「{_short(o.get('product_name'), 40)}」",
                        "Support", "orders",
                        [{"kind": "order", "id": str(o["id"]),
                          "order_no": o.get("order_no")}],
                        f"order_anomaly:overdue:{o['id']}")
            elif o["status"] == "refunding":
                add("order_anomaly",
                    f"订单退款处理中：{o.get('order_no')}",
                    f"商品「{_short(o.get('product_name'), 40)}」，金额 {o.get('amount')}；"
                    "请跟进退款进度，必要时转客服工单",
                    "Support", "orders",
                    [{"kind": "order", "id": str(o["id"]),
                      "order_no": o.get("order_no")}],
                    f"order_anomaly:refunding:{o['id']}")
    # 8) 活动提醒（防御式）
    campaigns = _campaigns()
    if campaigns:
        today_d = datetime.now(timezone.utc).date()
        for cp in campaigns:
            start = _parse_dt(cp.get("start_date"))
            end = _parse_dt(cp.get("end_date"))
            if cp.get("status") == "preparing" and start \
                    and today_d <= start.date() <= today_d + timedelta(days=3):
                add("campaign_reminder",
                    f"活动即将开始：{cp.get('name')}",
                    f"{cp.get('start_date')} 开始（{cp.get('platform_label') or cp.get('platform')}），"
                    "请确认商品与库存准备",
                    "Supervisor", "marketing",
                    [{"kind": "campaign", "id": str(cp["id"])}],
                    f"campaign_reminder:start:{cp['id']}")
            elif end and today_d <= end.date() <= today_d + timedelta(days=2) \
                    and cp.get("status") in ("running", "active", "ongoing"):
                add("campaign_reminder",
                    f"活动即将结束：{cp.get('name')}",
                    f"{cp.get('end_date')} 结束，结束后请做活动复盘",
                    "Supervisor", "marketing",
                    [{"kind": "campaign", "id": str(cp["id"])}],
                    f"campaign_reminder:end:{cp['id']}")

    return {"date": date, "created": created, "created_count": len(created),
            "skipped_existing": skipped, "by_type": by_type,
            "pending_total": len(_todos(status="pending")),
            "sources": sources_status(), "generated_at": _now()}


def list_todos(status="", todo_date=""):
    items = _todos(status=status)
    if todo_date:
        items = [t for t in items if t["todo_date"] == todo_date]
    return {"items": items, "total": len(items),
            "pending_total": sum(1 for t in _todos() if t["status"] == "pending"),
            "generated_at": _now()}


def _get_todo(todo_id):
    ensure_schema()
    rows = _rows("SELECT * FROM supervisor_todos WHERE id=?", (todo_id,))
    return _todo_row(rows[0]) if rows else None


def _decide_todo(todo_id, status, actor, note, action_result=None):
    c = db.conn()
    cur = c.execute(
        "UPDATE supervisor_todos SET status=?, decided_at=?, decided_by=?,"
        " decision_note=?, action_result_json=? WHERE id=? AND status='pending'",
        (status, _now(), actor, note,
         json.dumps(action_result, ensure_ascii=False) if action_result else None,
         todo_id))
    c.commit()
    n = cur.rowcount
    c.close()
    return n > 0


def _ref(todo, kind=None):
    for r in todo["refs"]:
        if isinstance(r, dict) and (kind is None or r.get("kind") == kind):
            return r
    return {}


def approve_todo(todo_id, actor="operator", note=""):
    todo = _get_todo(todo_id)
    if not todo:
        raise TeamNotFound(f"待办 {todo_id} 不存在")
    if todo["status"] != "pending":
        raise TeamConflict(f"待办已决策（{todo['status']}），不能重复批准")
    t = todo["type"]
    if t == "support_approval":
        ref = _ref(todo, "ticket")
        action = {"kind": "manual_jump", "handling": "manual_pending",
                  "target": {"kind": "ticket", "id": ref.get("id"),
                             "api": "/api/support/tickets"},
                  "note": "已批准跟进：请在客服工单处人工批准并发送，系统未自动发送回复"}
    elif t == "selection_suggestion":
        ref = _ref(todo)
        keyword = ref.get("keyword") or _short(todo["title"], 60)
        inv_id = f"inv-{uuid.uuid4().hex[:10]}"
        c = db.conn()
        c.execute("INSERT INTO selection_investigations(id,keyword,source_todo_id,"
                  "source_ref,status,detail_json,created_at) VALUES(?,?,?,?,?,?,?)",
                  (inv_id, keyword, todo_id,
                   json.dumps(ref, ensure_ascii=False), "queued",
                   json.dumps({"basis": todo["detail"],
                               "source_agent": todo["source_agent"]},
                              ensure_ascii=False), _now()))
        c.commit()
        c.close()
        action = {"kind": "selection_investigation_created", "handling": "auto",
                  "investigation_id": inv_id, "keyword": keyword,
                  "note": "已生成选品调查任务记录（queued），等待选品链执行"}
    elif t == "inventory_alert":
        ref = _ref(todo, "inventory_sku")
        sku = None
        inv = _inventory_alerts()
        if inv:
            sku = next((s for s in inv["items"] if str(s["id"]) == str(ref.get("id"))), None)
        qty = (sku or {}).get("quantity") or 0
        threshold = (sku or {}).get("alert_threshold") or 0
        suggested = max(threshold * 2 - qty, threshold, 1)
        draft_id = f"pd-{uuid.uuid4().hex[:10]}"
        c = db.conn()
        c.execute("INSERT INTO purchase_drafts(id,sku_id,sku_code,product_name,"
                  "quantity_at_alert,alert_threshold,suggested_qty,status,"
                  "source_todo_id,note,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (draft_id, str(ref.get("id")), (sku or {}).get("sku_code") or ref.get("sku_code"),
                   (sku or {}).get("product_name"), qty, threshold, suggested,
                   "draft", todo_id,
                   "建议量=阈值×2−现存（启发式），待人工确认后下单；"
                   "库存域暂无采购单接口，本草稿为团队中心记录", _now()))
        c.commit()
        c.close()
        action = {"kind": "purchase_draft_created", "handling": "auto",
                  "draft_id": draft_id, "suggested_qty": suggested,
                  "note": "已生成采购草稿（draft），未自动下单，待人工确认"}
    elif t in ("selection_gate", "listing_gate", "launch_gate"):
        ref = _ref(todo, "pipeline")
        action = {"kind": "manual_jump", "handling": "manual_pending",
                  "target": {"kind": "pipeline", "id": ref.get("id"),
                             "api": f"/api/pipeline/{ref.get('id')}"},
                  "note": "已批准跟进：审批门本身未被自动批准，请在选品链处人工决策"}
    elif t == "order_anomaly":
        ref = _ref(todo, "order")
        action = {"kind": "manual_jump", "handling": "manual_pending",
                  "target": {"kind": "order", "id": ref.get("id"),
                             "api": f"/api/orders/{ref.get('id')}"},
                  "note": "已批准跟进：请人工处理发货/退款，必要时转客服工单"}
    else:
        action = {"kind": "manual_pending", "handling": "manual_pending",
                  "note": "已批准，无自动动作，待人工处理"}
    if not _decide_todo(todo_id, "approved", actor, note, action):
        raise TeamConflict("待办状态已变更，不能重复批准")
    return {"todo": _get_todo(todo_id), "action": action}


def reject_todo(todo_id, actor="operator", note=""):
    todo = _get_todo(todo_id)
    if not todo:
        raise TeamNotFound(f"待办 {todo_id} 不存在")
    if todo["status"] != "pending":
        raise TeamConflict(f"待办已决策（{todo['status']}），不能重复驳回")
    action = {"kind": "rejected", "handling": "none",
              "note": note or "已驳回，留痕保留"}
    if not _decide_todo(todo_id, "rejected", actor, note, action):
        raise TeamConflict("待办状态已变更，不能重复驳回")
    return {"todo": _get_todo(todo_id), "action": action}


# ---------------------------------------------------------------- 协作图

def _agent_node_status(agent, ctx):
    last_at = ctx["trace"][agent]["last_at"]
    return {"status": "active_today" if _is_today(last_at) else "idle",
            "last_at": last_at}


def _team_graph(ctx):
    """团队路由图：边由 agents.graph.route_goal 内省推导（真实路由逻辑）。"""
    agents = ["Scout", "Trend", "Brand", "Selector", "Support", "Reporter"]
    edges = []
    seen = set()
    try:
        from ..agents.graph import route_goal
        routes = [route_goal(g) for g in
                  ("客服工单退货", "品牌竞品 SOV", "选品宠物用品值得做",
                   "热点趋势热卖", "综合运营分析")]
        source = "agents/graph.py route_goal 内省 + build_graph 节点定义"
    except Exception:
        routes = [["Scout", "Trend", "Brand", "Selector", "Reporter"]]
        source = "agents/graph.py build_graph 节点定义（route_goal 内省失败回退）"
    for route in routes:
        seq = ["START"] + route + ["approval", "END"]
        for a, b in zip(seq, seq[1:]):
            if (a, b) not in seen:
                seen.add((a, b))
                edges.append({"from": a, "to": b,
                              "kind": "conditional" if a == "START" else "sequence"})
    nodes = [{"id": "START", "label": "开始", "agent": None,
              "status": "idle", "last_at": None}]
    for a in agents:
        nodes.append({"id": a, "label": f"{a}（{_ROSTER[a]['role']}）",
                      "agent": a, **_agent_node_status(a, ctx)})
    nodes.append({"id": "approval", "label": "人工审批门", "agent": "Supervisor",
                  **_agent_node_status("Supervisor", ctx)})
    nodes.append({"id": "END", "label": "结束", "agent": None,
                  "status": "idle", "last_at": None})
    return {"id": "team_graph", "name": "团队路由图（LangGraph）",
            "source": source, "nodes": nodes, "edges": edges}


def _analysis_graph(ctx):
    # 节点/边与 agents/analysis_graph.py build_analysis_graph 定义一致
    agent_of = {"plan": "Supervisor", "gather": "Scout", "analyze": "Selector",
                "critic": "Critic", "replan": "Supervisor", "synthesize": "Reporter"}
    labels = {"plan": "调查计划", "gather": "取证", "analyze": "多专家分析",
              "critic": "Critic 质疑", "replan": "重规划", "synthesize": "结论合成"}
    latest = _rows("SELECT id FROM analysis_runs ORDER BY created_at DESC LIMIT 1")
    node_status = {}
    if latest:
        for e in _safe(lambda: db.list_trace(latest[0]["id"]), []):
            if e.get("node") in labels:
                node_status[e["node"]] = e.get("created_at")
    nodes = [{"id": "START", "label": "开始", "agent": None,
              "status": "idle", "last_at": None}]
    for nid, label in labels.items():
        at = node_status.get(nid)
        nodes.append({"id": nid, "label": label, "agent": agent_of[nid],
                      "status": "completed" if at else "idle", "last_at": at})
    nodes.append({"id": "END", "label": "结束", "agent": None,
                  "status": "idle", "last_at": None})
    edges = [{"from": a, "to": b, "kind": k} for a, b, k in [
        ("START", "plan", "sequence"), ("plan", "gather", "sequence"),
        ("gather", "analyze", "sequence"), ("analyze", "critic", "sequence"),
        ("critic", "replan", "conditional"), ("critic", "synthesize", "conditional"),
        ("replan", "gather", "sequence"), ("synthesize", "END", "sequence")]]
    return {"id": "analysis_graph", "name": "深度分析图（LangGraph）",
            "source": "agents/analysis_graph.py build_analysis_graph 节点/边定义；"
                      "节点状态取最近一次 analysis_runs 的 trace node 记录",
            "nodes": nodes, "edges": edges}


def _pipeline_graph(ctx):
    # 节点/边与 agents/pipeline_graph.py build_pipeline_graph 定义一致
    agent_of = {"selection": "Selector", "gate_selection": "Supervisor",
                "sourcing": "Scout", "profit": "Selector", "listing": "Listing",
                "gate_listing": "Supervisor", "launch": "Launch",
                "gate_launch": "Supervisor", "finalize": "Reporter",
                "finalize_rejected": "Supervisor"}
    labels = {"selection": "选品", "gate_selection": "审批门·选品",
              "sourcing": "货源", "profit": "利润复核", "listing": "上架物料",
              "gate_listing": "审批门·物料", "launch": "开店计划",
              "gate_launch": "审批门·开店", "finalize": "定稿",
              "finalize_rejected": "驳回定稿"}
    pipe = ctx["pipelines"][0] if ctx["pipelines"] else None
    done_stages = set((pipe or {}).get("artifacts") or {})
    gate_node = {"selection_go": "gate_selection", "listing_final": "gate_listing",
                 "launch_plan": "gate_launch"}
    nodes = [{"id": "START", "label": "开始", "agent": None,
              "status": "idle", "last_at": None}]
    for nid, label in labels.items():
        if pipe and nid in done_stages:
            status = "completed"
        elif pipe and pipe.get("status") == "awaiting_approval" \
                and gate_node.get(pipe.get("current_gate")) == nid:
            status = "waiting_approval"
        elif pipe and pipe.get("status") == "completed" and nid == "finalize":
            status = "completed"
        elif pipe and pipe.get("status") == "rejected" and nid == "finalize_rejected":
            status = "completed"
        else:
            status = "idle"
        nodes.append({"id": nid, "label": label, "agent": agent_of[nid],
                      "status": status,
                      "last_at": (pipe or {}).get("updated_at") if status != "idle" else None})
    nodes.append({"id": "END", "label": "结束", "agent": None,
                  "status": "idle", "last_at": None})
    edges = [{"from": a, "to": b, "kind": k} for a, b, k in [
        ("START", "selection", "sequence"), ("selection", "gate_selection", "sequence"),
        ("gate_selection", "sourcing", "conditional"),
        ("gate_selection", "selection", "conditional"),
        ("gate_selection", "finalize_rejected", "conditional"),
        ("sourcing", "profit", "sequence"), ("profit", "listing", "sequence"),
        ("listing", "gate_listing", "sequence"),
        ("gate_listing", "launch", "conditional"),
        ("gate_listing", "listing", "conditional"),
        ("gate_listing", "finalize_rejected", "conditional"),
        ("launch", "gate_launch", "sequence"),
        ("gate_launch", "finalize", "conditional"),
        ("gate_launch", "launch", "conditional"),
        ("gate_launch", "finalize_rejected", "conditional"),
        ("finalize", "END", "sequence"), ("finalize_rejected", "END", "sequence")]]
    return {"id": "pipeline_graph", "name": "选品上架图（LangGraph）",
            "source": "agents/pipeline_graph.py build_pipeline_graph 节点/边定义；"
                      "节点状态取最近一次 pipeline_runs 的产物与审批门",
            "nodes": nodes, "edges": edges}


def _chain_graph(ctx):
    view = _analysis_chain_view(ctx)
    nodes = [{"id": s["key"], "label": s["label"], "agent": s["agent"],
              "status": s["status"], "last_at": s["last_at"]} for s in view["steps"]]
    edges = [{"from": a["key"], "to": b["key"], "kind": "sequence"}
             for a, b in zip(view["steps"], view["steps"][1:])]
    return {"id": "analysis_chain_graph", "name": "深度分析链阶段图",
            "source": "agents/analysis_chain.py STAGES 定义；状态取最近一次分析链运行",
            "nodes": nodes, "edges": edges}


def graph():
    ctx = _load_ctx()
    agents = []
    for a in AGENT_IDS:
        ov = _agent_overview(a, ctx)
        agents.append({"id": a, "role": ov["role"], "domain": ov["domain"],
                       "state": ov["status"]["state"],
                       "last_at": ov["status"]["last_run_at"]})
    return {"graphs": [_team_graph(ctx), _analysis_graph(ctx),
                       _pipeline_graph(ctx), _chain_graph(ctx)],
            "agents": agents, "generated_at": _now()}


# ---------------------------------------------------------------- 渠道

CHANNELS = [("taobao", "淘宝"), ("pinduoduo", "拼多多"), ("douyin", "抖音"),
            ("jd", "京东"), ("cross_border", "跨境")]


def _platform_counts(table):
    if not _table_available(table):
        return None
    rows = _rows(f"SELECT platform, COUNT(*) AS n FROM {table} GROUP BY platform")
    return {r["platform"]: r["n"] for r in rows}


def channels():
    prod_adapters = {}
    order_adapters = {}
    try:
        from . import products as products_svc
        prod_adapters = {a["platform"]: a
                         for a in products_svc.adapters_status()["items"]}
    except Exception:
        pass
    try:
        from . import orders as orders_svc
        order_adapters = {a["platform"]: a
                          for a in orders_svc.adapters_status()["items"]}
    except Exception:
        pass
    prod_counts = _platform_counts("products")
    order_counts = _platform_counts("orders")
    cache_rows = _rows("SELECT COUNT(*) AS n FROM product_cache")
    cache_n = cache_rows[0]["n"] if cache_rows else 0
    items = []
    for key, label in CHANNELS:
        if key == "cross_border":
            items.append({
                "channel": key, "label": label, "adapter_status": "needs_config",
                "access_path": "跨境数据源经数据源管理接入（真实源 API Key/商家授权）；"
                               "订单实体暂不支持跨境平台，跨境订单以导入/手工口径管理",
                "products": (prod_counts or {}).get("cross_border", 0),
                "product_cache": cache_n,
                "orders": 0,
                "counts_basis": "商品取 products 表 platform=cross_border 计数；"
                                "product_cache 为跨境商品搜索缓存；跨境订单实体未建，计数如实为 0",
                "data_source": "cache" if cache_n else "none"})
            continue
        pa = prod_adapters.get(key) or {}
        oa = order_adapters.get(key) or {}
        status = pa.get("status") or oa.get("status") or "needs_config"
        p_n = (prod_counts or {}).get(key, 0)
        o_n = (order_counts or {}).get(key, 0)
        items.append({
            "channel": key, "label": label, "adapter_status": status,
            "access_path": pa.get("access_path") or oa.get("access_path") or "",
            "sync_note": pa.get("sync_note") or "",
            "products": p_n, "orders": o_n,
            "counts_basis": ("products/orders 表按 platform 防御式计数"
                             if prod_counts is not None or order_counts is not None
                             else "商品/订单表不可用，计数为空"),
            "data_source": "csv_import" if (p_n or o_n) else "none",
        })
    return {"items": items, "total": len(items),
            "note": "平台 API 直连均需商家本人授权，未配置前如实标 needs_config；"
                    "已有计数来自后台导出 CSV 导入",
            "sources": sources_status(), "generated_at": _now()}
