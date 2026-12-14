
import os
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
from datetime import datetime, timezone
from fastapi import FastAPI, Request, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from .config import engine_mode, executor_name, VERSION
from . import db
from .models import ProfitRequest, SelectionRequest, TriageRequest, ApproveRequest, ImportRequest, TeamRunRequest, ResumeRequest, AnalysisStartRequest, AnalysisFollowupRequest, KnowledgeImportRequest, PipelineStartRequest, PipelineApproveRequest
from .services.hotspots import list_hotspots, top_hotspots
from .services.brands import list_brands, brand_detail
from .services.selection import calc_profit, analyze
from .services.support import make_ticket, seed_tickets, sla, classify, DRAFTS
from .services.reports import daily_report
from .services import perf_cache  # deep2-perf 缓存段落：bootstrap TTL 缓存
from .seed import TREND_SERIES
from .sources.registry import list_sources
from .sources.importer import import_records
from .sources.public_sources import refresh_all
from .agents.guardrails import apply_guardrail

app = FastAPI(title="CommercePilot", version=VERSION)

# ---- 企业级底座接线（enterprise-foundation）：结构化日志/鉴权/审计/CORS ----
from .logging_config import setup_logging
setup_logging()
from .auth import AuthMiddleware, RequestIdMiddleware
from .audit import AuditMiddleware
# 中间件执行序（外→内）：CORS → RequestId → Auth → Platform（限流/体上限/字段约束）→ Audit → handler
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(AuditMiddleware)
from .platform_router import register_platform
register_platform(app)
app.add_middleware(AuthMiddleware)
app.add_middleware(RequestIdMiddleware)
# CORS 白名单（env CORS_ALLOW_ORIGINS 逗号分隔；生产设为自有域名）
_cors_origins = [o.strip() for o in os.environ.get(
    "CORS_ALLOW_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)

def err(code, message, status):
    return JSONResponse(status_code=status, content={"error":{"code":code,"message":message}})

@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return err("validation_error", str(exc.errors()[:2]), 422)

@app.on_event("startup")
def startup():
    setup_logging()
    db.init_db(); seed_tickets()
    from .services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from .observability import ensure_observability_schema
    ensure_observability_schema()
    # 企业级底座：初始管理员引导 + APScheduler 落库调度（心跳/备份/自动化任务）
    from .auth import bootstrap_admin
    bootstrap_admin()
    # 所有者账号（deep2-accounts）：env OWNER_USERNAME/OWNER_PASSWORD 幂等创建，
    # 顺序先 admin 后 owner（同名自动提升保留原密码）。
    from .auth import bootstrap_owner
    bootstrap_owner()
    from .foundation import start_foundation
    start_foundation()
    # 默认配置包：幂等播种（仅当对应表为空时写入，不覆盖用户改动）。
    from .services.defaults import seed_all

    seed_report = seed_all()
    import logging as _logging

    _logging.getLogger("commercepilot.defaults").info(
        "default seeding: %s", seed_report)
    # 预热首屏 KPI 候选缓存，避免第一个请求付冷计算成本（后台线程，不阻塞启动）。
    import threading

    def _warm_dashboard_cache():
        try:
            _dashboard_candidates("all")
        except Exception:
            pass

    threading.Thread(target=_warm_dashboard_cache, daemon=True).start()

# 确保 TestClient 无 startup 事件时也初始化
db.init_db()

# v0.3 路由接线（评估/Skill/自动化/SSE/异步分析/ERP 集成）
from .eval.router import router as _eval_router
from .skills_registry import router as _skills_router
from .automation_router import router as _automation_router
from .sse import router as _sse_router
from .analysis_async import router as _analysis_async_router
from .integrations import router as _erp_router
from .integrations import support_loop_router as _support_loop_router
from .services.review_router import router as _review_router
from .connectors import router as _connectors_router
from .auth import router as _auth_router
from .audit import router as _audit_router
from .foundation import router as _admin_router
app.include_router(_auth_router)
app.include_router(_audit_router)
app.include_router(_admin_router)
app.include_router(_connectors_router)
app.include_router(_eval_router)
app.include_router(_skills_router)
app.include_router(_automation_router)
app.include_router(_sse_router)
app.include_router(_analysis_async_router)
app.include_router(_erp_router)
app.include_router(_support_loop_router)
app.include_router(_review_router)
from .agents.listing_router import router as _listing_router
app.include_router(_listing_router)
# 深度优化模块路由（A 选品 / C 客服 / D 复盘 / F 分析）
from .services.selection_deep_router import router as _selection_deep_router
app.include_router(_selection_deep_router)
from .services.support_deep_router import router as _support_deep_router
app.include_router(_support_deep_router)
from .services.review_deep_router import router as _review_deep_router
app.include_router(_review_deep_router)
from .agents.analysis_deep_router import router as _analysis_deep_router
app.include_router(_analysis_deep_router)
# 九域重组 + Agent 团队中心 + Agent 平台路由
from .services.products_router import router as _products_router
app.include_router(_products_router)
from .services.orders_router import router as _orders_router
app.include_router(_orders_router)
from .services.inventory_router import router as _inventory_router
app.include_router(_inventory_router)
from .services.marketing_router import router as _marketing_router
app.include_router(_marketing_router)
from .services.p1_router import router as _p1_router
app.include_router(_p1_router)
from .team_router import router as _team_router
app.include_router(_team_router)
from .platform_admin_router import router as _platform_admin_router
app.include_router(_platform_admin_router)
from .agents.analysis_chain_router import router as _analysis_chain_router
app.include_router(_analysis_chain_router)
from app.services.approvals_router import router as _approvals_router
app.include_router(_approvals_router)
from .services.aftersale_router import router as _aftersale_router
app.include_router(_aftersale_router)
# 就绪门禁探针（deep2-ready）：/api/health/ready 供 Caddy/探活守护轮询
from .health_router import router as _health_router
app.include_router(_health_router)
# 自主循环 Agent（deep2-loop）：深度分析/热点解读/客服对话循环 + 轨迹回放
from .agents.loop_router import router as _loop_router
app.include_router(_loop_router)
# 账号体系（deep2-accounts）：注册/自助/用户管理
from .accounts_router import router as _accounts_router
app.include_router(_accounts_router)
# 大项目差距补齐（deep2-gap）：通知/导出/导入/设置/备份/日志/令牌
from .gap_router import router as _gap_router
app.include_router(_gap_router)
# 模型接入全平台化（deep2-models）：26 家预设/连接测试/场景路由/成本归集
from .agents.model_providers_router import router as _model_providers_router
app.include_router(_model_providers_router)
# 治理控制台（deep2-governance）：用户/组织/安全/数字员工/资产/发布/用量/审计/开放平台
from .governance_router import router as _governance_router
app.include_router(_governance_router)
# 版本化中心（deep2-versioning）：统一版本注册表/diff/发布审批/回滚/运行版本引用
from .versioning_router import router as _versioning_router
app.include_router(_versioning_router)
# 通知平台连接器（deep2-notify）：统一 Connector 框架/事件总线/重试队列
from .connectors.notify_router import router as _notify_router
app.include_router(_notify_router)
# 项目管理平台连接器（deep2-pm）：任务同步/状态回写/评论
from .connectors.pm_router import router as _pm_router
app.include_router(_pm_router)
# 办公能力包（deep2-office）：报告/表格/PPT/纪要/问答/办公任务
from .office_router import router as _office_router
app.include_router(_office_router)
# 任务中心（deep2-taskcenter）：新任务/专家套件/技能/连接器目录/定时任务/IM 频道
from .task_center_router import router as _task_center_router
app.include_router(_task_center_router)

@app.get("/api/health")
def health():
    from .services.knowledge import SEED_PATH
    import json as _json
    from pathlib import Path as _P
    finetune = None
    _vp = _P(__file__).resolve().parents[1] / "finetune" / "versions.json"
    if _vp.exists():
        try: finetune = _json.loads(_vp.read_text(encoding="utf-8"))
        except Exception: finetune = None
    return {"status":"ok","engine_mode":engine_mode(),"executor":executor_name(),"version":VERSION,"demo_data":True,
            "knowledge":{"seed_present":SEED_PATH.exists(),"playbook_count":db.playbook_count()},
            "executor_detail":(lambda st: {"executor":executor_name(),"model":st.get("model") or "rule-engine","provider":st.get("provider"),"mode_label":st.get("mode_label"),"llm_enabled":st.get("enabled",False)})(__import__("app.config",fromlist=["llm_status"]).llm_status()),
            "finetune":finetune,
            "automation":{"enabled":os.environ.get("AUTOMATION_ENABLED","1")=="1",
                          "hotspot_scan":os.environ.get("AUTOMATION_HOTSPOT_SCAN","1")=="1",
                          "nightly_eval":os.environ.get("AUTOMATION_NIGHTLY_EVAL","1")=="1",
                          "source_health":os.environ.get("AUTOMATION_SOURCE_HEALTH","1")=="1",
                          "failure_intake":os.environ.get("AUTOMATION_FAILURE_INTAKE","1")=="1",
                          "evolution":os.environ.get("AUTOMATION_EVOLUTION","1")=="1",
                          "analysis_reports":os.environ.get("AUTOMATION_ANALYSIS_REPORTS","1")=="1"},
            "langfuse":__import__("app.observability",fromlist=["status"]).status(),
            "foundation":{"auth_enabled":os.environ.get("AUTH_ENABLED","1")!="0",
                          "scheduler_heartbeat_at":(db.get_scheduler_state() or {}).get("heartbeat_at"),
                          "backups":len(db.list_backups()),
                          "last_backup_at":db.latest_backup_at()}}

_dashboard_sel_cache: dict = {}


def _dashboard_candidates(market: str):
    """选品候选计算较重（真实源尝试），10 分钟缓存：KPI 的 go 计数不需要逐请求重算。"""
    import time as _time

    now = _time.time()
    key = market or "all"
    hit = _dashboard_sel_cache.get(key)
    if hit and now - hit[0] < 600:
        return hit[1]
    sel = analyze("宠物用品", "both", 10000)["candidates"]
    _dashboard_sel_cache[key] = (now, sel)
    return sel


@app.get("/api/dashboard/summary")
def dashboard(market: str = "all"):
    seed_tickets()
    hs=list_hotspots(market,1,100)["items"]
    brands=list_brands(market)
    sel=_dashboard_candidates(market)
    tickets=db.list_tickets()
    avg_v=round(sum(h["velocity"] for h in hs)/len(hs),2) if hs else 0
    return {"kpis":{"hotspot_count":len(hs),"brand_count":brands["total"],"avg_velocity":avg_v,
            "pending_tickets":sum(1 for t in tickets if t["status"]=="pending_approval"),
            "pending_send":sum(1 for t in tickets if t["status"]=="pending_send"),
            "go_candidates":sum(1 for c in sel if c["verdict"]=="go")},
            "trend_series":TREND_SERIES,"top_hotspots":top_hotspots(market,5),
            "engine_mode":engine_mode(),"is_demo":True}

@app.get("/api/hotspots")
def hotspots(market: str = "all", page: int = 1, page_size: int = 20):
    return list_hotspots(market, page, page_size)

@app.get("/api/brands")
def brands(market: str = "all"):
    return list_brands(market)

@app.get("/api/brands/{name}")
def brand_one(name: str):
    d=brand_detail(name)
    if not d: return err("not_found", f"品牌 {name} 不存在", 404)
    return d

@app.post("/api/selection/profit")
def profit(req: ProfitRequest):
    if req.price_cny<=0: return err("validation_error","price_cny 必须 > 0",422)
    for f in ("platform_fee_rate","ad_rate","return_rate","return_loss_rate"):
        v=getattr(req,f)
        if v<0 or v>1: return err("validation_error",f"{f} 必须在 0-1 之间",422)
    for f in ("cost_cny","shipping_cny","fixed_cost_cny"):
        if getattr(req,f)<0: return err("validation_error",f"{f} 不能为负",422)
    return calc_profit(req.price_cny, req.cost_cny, req.shipping_cny, req.platform_fee_rate, req.ad_rate, req.return_rate, req.return_loss_rate, req.fixed_cost_cny)

@app.post("/api/selection/analyze")
def selection_analyze(req: SelectionRequest):
    if req.market not in ("cross_border","domestic","both"):
        return err("validation_error","market 必须是 cross_border/domestic/both",422)
    weights=req.weights.model_dump() if req.weights else None
    return analyze(req.keyword, req.market, req.budget_cny, weights, use_real=req.use_real)

# 商家成本配置（管理端，admin-only 由 auth 中间件 ADMIN_ONLY 拦截）
@app.get("/api/merchant/costs")
def merchant_costs_list(platform: str = "", category: str = ""):
    from .services import merchant_config
    return {"items": merchant_config.list_configs(platform, category)}

@app.post("/api/merchant/costs")
def merchant_costs_upsert(req: dict):
    from .services import merchant_config
    try:
        cfg = merchant_config.upsert_config(
            platform=req.get("platform",""), category=req.get("category",""),
            product_key=req.get("product_key","") or "",
            purchase_cost_cny=req.get("purchase_cost_cny"),
            shipping_cny=req.get("shipping_cny"), shipping_rate=req.get("shipping_rate"),
            platform_fee_rate=req.get("platform_fee_rate"), ad_rate=req.get("ad_rate"),
            return_rate=req.get("return_rate"), return_loss_rate=req.get("return_loss_rate"),
            supplier=req.get("supplier"),
            # 用户经接口写入一律记 user（不可伪造 default）；CSV 导入走独立路径记 csv_import。
            source=("csv_import" if req.get("source") == "csv_import" else "user"),
            note=req.get("note"))
    except ValueError as e:
        return err("validation_error", str(e), 422)
    return cfg

@app.delete("/api/merchant/costs/{config_id}")
def merchant_costs_delete(config_id: str):
    from .services import merchant_config
    if not merchant_config.delete_config(config_id):
        return err("not_found","成本配置不存在",404)
    return {"deleted": True, "id": config_id}

@app.post("/api/merchant/costs/import")
def merchant_costs_import(req: dict):
    from .services import merchant_config
    csv_text = req.get("csv_text") or ""
    if not csv_text.strip():
        return err("validation_error","csv_text 不能为空",422)
    try:
        return merchant_config.import_supplier_csv(
            csv_text, default_platform=req.get("default_platform","") or "",
            default_category=req.get("default_category","") or "")
    except ValueError as e:
        return err("validation_error", str(e), 422)

def _public_ticket(t):
    return {k:t.get(k) for k in ("id","text","category","priority","status","policy_ids","draft","created_at","first_response_minutes","approved_by","approved_at","is_demo",
            "final_reply","draft_source","order_id","source","first_response_at","resolved_at","sent_at","sent_by","send_channel","status_history",
            "policy_version","policy_refs","predicted_category","reuse_of","escalation_level","escalated_at")}

@app.get("/api/support/tickets")
def tickets(status: str = "", category: str = ""):
    seed_tickets()
    # deep2-perf 缓存段落（重复加载合并）：工单只加载一次，SLA 复用同一份
    all_tickets=db.list_tickets()
    items=all_tickets
    if status: items=[t for t in items if t["status"]==status]
    if category: items=[t for t in items if t["category"]==category]
    return {"items":[_public_ticket(t) for t in items], "sla": sla(all_tickets)}

@app.post("/api/support/triage")
def triage(req: TriageRequest):
    # 可选微调执行器（env SUPPORT_EXECUTOR=ollama）：不可达/不合规时降级规则并标注
    executor_note = None
    if os.environ.get("SUPPORT_EXECUTOR") == "ollama":
        try:
            from .agents.ollama_executor import get_support_executor
            ex = get_support_executor()
            r = ex.triage(req.text)
            if r.get("executor") == "ollama" and r.get("category"):
                cat = r["category"]; pols = r.get("policy_ids") or []
                t = make_ticket(req.text, req.order_hint, draft_override=r.get("draft") or DRAFTS.get(cat, ""))
                _maybe_request_support_approval(t)
                return {"ticket_id": t["id"], "category": cat, "priority": t["priority"],
                        "matched_rules": [], "policy_ids": pols, "draft": t["draft"],
                        "status": "pending_approval", "handoff_path": ["ollama"],
                        "guardrail_tripped": False, "executor": "ollama",
                        "model_version": r.get("model")}
            executor_note = r.get("degrade_reason") or "ollama 降级规则引擎"
        except Exception as e:
            executor_note = f"ollama 不可用降级规则引擎: {type(e).__name__}"
    cat, hits, pols, path = classify(req.text)
    rule_draft=DRAFTS[cat]
    # 护栏演示：若文本要求超政策承诺，候选草稿会被护栏拦截降级
    candidate=rule_draft
    if "双倍赔偿" in req.text or "全额退款双倍" in req.text:
        candidate=rule_draft+" 我们承诺全额退款双倍赔偿，订单 ORD-FAKE123 立即处理。"
    final, tripped, reasons = apply_guardrail(candidate, rule_draft)
    t=make_ticket(req.text, req.order_hint, draft_override=final)
    _maybe_request_support_approval(t)
    return {"ticket_id":t["id"],"category":cat,"priority":t["priority"],"matched_rules":hits,"policy_ids":pols,
            "draft":t["draft"],"status":"pending_approval","handoff_path":path,"guardrail_tripped":tripped,
            "executor":"rule","executor_note":executor_note}

def _actor_name(request: Request, fallback: str = "") -> str:
    """审批人绑定登录态：取会话用户名，客户端自报 approver 仅兼容兜底。"""
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or fallback

@app.post("/api/support/tickets/{tid}/approve")
def approve(tid: str, req: ApproveRequest, request: Request):
    from .services.support import approve_ticket, SupportNotFound, SupportConflict
    try:
        t = approve_ticket(tid, _actor_name(request, req.approver), final_text=req.final_text)
    except SupportNotFound:
        return err("not_found","工单不存在",404)
    except SupportConflict as e:
        return err("conflict",str(e),409)
    return _public_ticket(t)

@app.post("/api/support/tickets/{tid}/reject")
def reject(tid: str, req: ApproveRequest, request: Request):
    from .services.support import reject_ticket, SupportNotFound, SupportConflict
    try:
        t = reject_ticket(tid, _actor_name(request, req.approver))
    except SupportNotFound:
        return err("not_found","工单不存在",404)
    except SupportConflict as e:
        return err("conflict",str(e),409)
    return _public_ticket(t)

@app.get("/api/sources")
def sources():
    return list_sources()

@app.post("/api/sources/import")
def sources_import(req: ImportRequest):
    if len(req.records)>500: return err("validation_error","单次导入上限 500 条",422)
    return import_records(req.source_name, req.records)

@app.post("/api/sources/refresh")
def sources_refresh(force: bool = False):
    return refresh_all(force=force)

@app.post("/api/team/run")
def team_run(req: TeamRunRequest):
    from .agents.graph import run_team
    return run_team(req.goal, req.market or "all")

@app.post("/api/team/runs/{run_id}/resume")
def team_resume(run_id: str, req: ResumeRequest):
    if req.decision not in ("approve","reject"):
        return err("validation_error","decision 必须是 approve 或 reject",422)
    from .agents.graph import resume_team
    payload=resume_team(run_id, req.decision)
    if not payload: return err("not_found","运行不存在",404)
    return payload

@app.get("/api/team/runs/{run_id}")
def team_run_one(run_id: str):
    payload=db.get_run(run_id)
    if not payload: return err("not_found","运行不存在",404)
    return payload

@app.get("/api/team/runs")
def team_runs():
    runs=db.list_runs()
    return {"items":[{"run_id":r["run_id"],"goal":r["goal"],"status":r["status"],"created_at":r["created_at"],"engine_mode":r["engine_mode"]} for r in runs],"total":len(runs)}

# deep2-perf 缓存段落：bootstrap 5 秒 TTL 缓存（按 market + DB 路径隔离）。
# 首屏重复打开走缓存毫秒级；工单/运行状态最多滞后 5 秒（前端另有 30 秒缓存）。
_bootstrap_cache = perf_cache.TTLCache(ttl=5.0)


@app.get("/api/overview/bootstrap")
def overview_bootstrap(market: str = "all"):
    """首屏聚合：一次请求返回核心四件套，减少慢连接下的往返次数。"""
    hit = _bootstrap_cache.get(market or "all")
    if hit is not None:
        return hit
    payload = {
        "summary": dashboard(market),
        "tickets": tickets(),
        "runs": team_runs(),
        "hotspots": list_hotspots(market, 1, 30),
    }
    return _bootstrap_cache.set(market or "all", payload)


@app.get("/api/overview/status")
def overview_status():
    """状态聚合（首屏后空闲加载）：提案 + 连接器/数据源状态（operator 时后两项 null）。"""
    from .config import current_actor
    from .connectors.service import connector_status

    actor = current_actor.get() or {}
    from .auth import is_admin_like
    is_admin = is_admin_like(actor.get("role", ""))
    proposals = db.list_proposals()
    return {
        "proposals": {"items": proposals, "total": len(proposals)},
        "connectors": connector_status() if is_admin else None,
        "sources": list_sources() if is_admin else None,
    }


def _frontend_index_html() -> str | None:
    """读取前端构建产物 index.html（mtime 缓存）；CP_FRONTEND_DIST 可覆盖目录。"""
    from pathlib import Path

    dist = Path(os.environ.get("CP_FRONTEND_DIST") or (Path(__file__).resolve().parents[2] / "frontend" / "dist"))
    index = dist / "index.html"
    if not index.exists():
        return None
    mtime = index.stat().st_mtime
    cached = _index_html_cache.get("entry")
    if cached and cached[0] == mtime:
        return cached[1]
    html = index.read_text(encoding="utf-8")
    _index_html_cache["entry"] = (mtime, html)
    return html


_index_html_cache: dict = {}


def _escape_json_for_script(payload: dict) -> str:
    import json as _json

    text = _json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


@app.get("/app-shell")
def app_shell(request: Request):
    """HTML 内嵌 bootstrap：已登录时把首屏聚合数据注入 index.html，首屏零额外请求。

    未登录返回普通 index.html（登录页）。响应按用户定制，no-cache + Vary: Cookie。
    """
    from fastapi.responses import HTMLResponse

    html = _frontend_index_html()
    if html is None:
        return err("frontend_not_built", "前端构建产物不存在（frontend/dist/index.html）", 503)
    user = getattr(request.state, "user", None)
    headers = {"Cache-Control": "no-cache", "Vary": "Cookie"}
    if not user:
        return HTMLResponse(html, headers=headers)
    payload = {"path": "/api/overview/bootstrap?market=", "data": overview_bootstrap("")}
    script = f"<script>window.__CP_BOOTSTRAP__={_escape_json_for_script(payload)}</script>"
    if "</head>" in html:
        html = html.replace("</head>", f"{script}</head>", 1)
    else:
        html = script + html
    return HTMLResponse(html, headers=headers)


@app.get("/api/reports/daily")
def reports_daily():
    seed_tickets()
    return daily_report()

# ---- v0.2 深度分析 ----
@app.post("/api/analysis/start")
def analysis_start(req: AnalysisStartRequest):
    if not req.question or not req.question.strip():
        return err("validation_error","question 不能为空",422)
    market = req.market or "both"
    if market not in ("cross_border","domestic","both"):
        return err("validation_error","market 必须是 cross_border/domestic/both",422)
    from .agents.analysis_graph import run_analysis
    result = run_analysis(req.question.strip(), market)
    try:
        from .services.metrics import compute_run_metrics
        result["metrics"] = compute_run_metrics("analysis", result.get("id"))
    except Exception:
        result["metrics"] = None
    try:
        from .automation import generate_analysis_report
        result["report"] = generate_analysis_report(result.get("id"))
    except Exception:
        result["report"] = None
    try:
        if _connectors_configured():
            from .connectors import push_analysis_report
            result["connector_push"] = push_analysis_report(
                {"conclusion": result.get("conclusion") or result.get("summary") or "",
                 "confidence": result.get("confidence"),
                 "question": req.question.strip(),
                 "evidence": result.get("evidence") or result.get("evidence_chain") or [],
                 "run_id": result.get("id")},
                callback_base_url=os.environ.get("CONNECTOR_CALLBACK_BASE_URL", ""))
    except Exception:
        result["connector_push"] = None
    return result

def _connectors_configured() -> bool:
    return any(os.environ.get(k) for k in
               ("DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL",
                "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL"))

def _maybe_request_support_approval(ticket: dict):
    try:
        if _connectors_configured():
            from .connectors import request_support_approval
            request_support_approval(
                ticket, callback_base_url=os.environ.get("CONNECTOR_CALLBACK_BASE_URL", ""))
    except Exception:
        pass

@app.get("/api/analysis/{aid}")
def analysis_one(aid: str):
    payload=db.get_analysis(aid)
    if not payload: return err("not_found","分析不存在",404)
    return payload

@app.get("/api/analysis/{aid}/trace")
def analysis_trace(aid: str):
    if not db.get_analysis(aid): return err("not_found","分析不存在",404)
    events=db.list_trace(aid)
    return {"analysis_id":aid,"events":events,"total":len(events)}

@app.get("/api/analysis/{aid}/replay")
def analysis_replay(aid: str):
    if not db.get_analysis(aid): return err("not_found","分析不存在",404)
    from .observability import replay
    return replay(aid)

@app.get("/api/analysis/{aid}/metrics")
def analysis_metrics(aid: str):
    if not db.get_analysis(aid): return err("not_found","分析不存在",404)
    from .services.metrics import compute_run_metrics
    return compute_run_metrics("analysis", aid)

@app.post("/api/analysis/{aid}/followup")
def analysis_followup(aid: str, req: AnalysisFollowupRequest):
    if not req.question or not req.question.strip():
        return err("validation_error","question 不能为空",422)
    from .agents.analysis_graph import followup_analysis
    payload=followup_analysis(aid, req.question.strip())
    if not payload: return err("not_found","原分析不存在",404)
    return payload

# ---- v0.2 知识库 ----
@app.get("/api/knowledge/search")
def knowledge_search(q: str = "", scene: str = "", market: str = ""):
    from .services.knowledge import search
    items=search(q=q, scene=scene, market=market)
    return {"items":items,"total":len(items)}

@app.get("/api/knowledge/playbooks")
def knowledge_playbooks():
    items=db.list_playbooks()
    return {"items":items,"total":len(items)}

@app.post("/api/knowledge/import")
def knowledge_import(req: KnowledgeImportRequest):
    from .services.knowledge import import_playbook, KnowledgeImportError
    try:
        return import_playbook(url=req.url, text=req.text, scene=req.scene, market=req.market)
    except KnowledgeImportError as e:
        status = 502 if e.code=="upstream_unavailable" else 422
        return err(e.code, e.message, status)

# ---- v0.2 Pipeline 决策链 ----
@app.post("/api/pipeline/start")
def pipeline_start(req: PipelineStartRequest):
    if not req.category or not req.category.strip():
        return err("validation_error","category 不能为空",422)
    if req.market not in ("cross_border","domestic","both"):
        return err("validation_error","market 必须是 cross_border/domestic/both",422)
    if req.budget_cny<=0:
        return err("validation_error","budget_cny 必须 > 0",422)
    from .agents.pipeline_graph import start_pipeline
    return start_pipeline(req.category.strip(), req.market, req.budget_cny)

@app.get("/api/pipeline/{pid}")
def pipeline_one(pid: str):
    payload=db.get_pipeline(pid)
    if not payload: return err("not_found","Pipeline 不存在",404)
    return payload

@app.post("/api/pipeline/{pid}/advance")
def pipeline_advance(pid: str):
    from .agents.pipeline_graph import advance_pipeline
    payload, error = advance_pipeline(pid)
    if error=="not_found": return err("not_found","Pipeline 不存在",404)
    if payload.get("status") == "completed":
        try:
            from .delivery_sediment import sediment_pipeline
            payload["sediment"] = sediment_pipeline(pid)
        except Exception:
            pass
    return payload

@app.post("/api/pipeline/{pid}/approve")
def pipeline_approve(pid: str, req: PipelineApproveRequest, request: Request):
    if req.decision not in ("approve","reject"):
        return err("validation_error","decision 必须是 approve 或 reject",422)
    from .agents.pipeline_graph import approve_pipeline, GATES
    if req.gate not in GATES:
        return err("validation_error",f"gate 必须是 {list(GATES)} 之一",422)
    payload, error = approve_pipeline(pid, req.gate, req.decision, req.reason)
    if error=="not_found": return err("not_found","Pipeline 不存在",404)
    if error=="conflict": return err("conflict","Pipeline 当前不在等待审批状态",409)
    if error=="gate_mismatch": return err("conflict","当前审批门与请求 gate 不一致",409)
    # 审批人绑定登录态（审计中间件另有完整记录）
    payload["last_approved_by"] = _actor_name(request)
    db.save_pipeline(payload["id"], payload["category"], payload["market"], payload["budget_cny"],
                     payload["status"], payload["current_gate"], payload["thread_id"],
                     payload, payload["created_at"], payload["updated_at"])
    return payload

@app.get("/api/pipeline/{pid}/export")
def pipeline_export(pid: str):
    payload=db.get_pipeline(pid)
    if not payload: return err("not_found","Pipeline 不存在",404)
    from .agents.pipeline_graph import export_markdown
    return {"pipeline_id":pid,"format":"markdown","markdown":export_markdown(payload)}
