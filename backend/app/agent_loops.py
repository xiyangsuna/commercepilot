"""Agent-first 双闭环执行逻辑（方案 §3.1 闭环 A/B）。

闭环 A：经营异常巡检 → 处置建议 → 人工确认 → 站内工单回执。
闭环 B：选品研究 → 证据补查 → 利润测算 → 物料草稿 → 审批交付。

纪律：数值全部来自确定性服务（orders.anomaly_scan /
inventory.list_inventory / selection.analyze / calc_profit），模型
不编造数字；工具调用全部经 tools_robust 网关并带
idem_key=f"{run_id}:{step_id}:{tool}:{args_hash}"；数据为空诚实
降级 partial + 缺失项（终态两档制，无证据不足拒绝终态），证据
缺项步降级执行产出区间/草稿产物不整步跳过；commit 动作只在
审批通过后经 execute_*_commit 执行。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from . import tools_robust
from .agent_dto import content_hash_of
from .context import sanitize_payload


def _now():
    return datetime.now(timezone.utc).isoformat()


def _args_hash(args: dict) -> str:
    raw = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def idem_key(run_id: str, step_id: str, tool: str, args: dict) -> str:
    return f"{run_id}:{step_id}:{tool}:{_args_hash(args)}"


# ---------------------------------------------------------------- 工具注册

def _tool_anomaly_scan(days: int = 7) -> dict:
    from .services.orders import anomaly_scan
    return anomaly_scan(refund_window_days=int(days or 7))


def _tool_low_stock() -> dict:
    from .services.inventory import list_inventory
    return list_inventory(low_only=True, page=1, page_size=100, sort="shortage")


def _tool_inventory_overview() -> dict:
    from .services.inventory import list_inventory
    r = list_inventory(page=1, page_size=1)
    return {"total_skus": r["total"], "low_stock_count": r["low_stock_count"],
            "data_as_of": r.get("data_as_of")}


def _tool_selection_analyze(keyword: str, market: str = "both") -> dict:
    from .services.selection import analyze
    return analyze(keyword, market or "both", 10000)


def _tool_calc_profit(price_cny: float, cost_cny: float,
                      shipping_cny: float = 0.0) -> dict:
    from .services.selection import calc_profit
    price = float(price_cny)
    shipping = float(shipping_cny) if shipping_cny else round(price * 0.06, 2)
    return calc_profit(price, float(cost_cny), shipping,
                       0.08, 0.10, 0.08, 0.5, 10000)


def _tool_create_anomaly_ticket(order_id: int, anomaly_type: str = "") -> dict:
    from .services.orders import create_anomaly_ticket
    return create_anomaly_ticket(int(order_id), anomaly_type or "")


def _tool_create_support_ticket(text: str, order_hint: str = "") -> dict:
    from .services.support import make_ticket
    t = make_ticket(text, order_hint=order_hint or None, source="agent_run")
    return {"ticket_id": t["id"], "status": t.get("status"),
            "category": t.get("category"), "external_ref": t["id"]}


def register_loop_tools() -> None:
    """注册双闭环工具（幂等：重复注册覆盖同名规格）。"""
    R = tools_robust.register_tool
    S = tools_robust.ToolSpec
    R(S(name="orders.anomaly_scan", fn=_tool_anomaly_scan,
        description="订单异常巡检：超时未发货/地址异常/退款激增（确定性规则扫描）",
        timeout_s=15.0, max_retries=1, category="perception",
        permission_scope=("Supervisor", "Orders", "Analyst"),
        side_effect="read", risk_level="low",
        result_provenance="services.orders.anomaly_scan",
        input_schema={"type": "object", "properties": {
            "days": {"type": "integer"}}, "required": []}))
    R(S(name="inventory.low_stock", fn=_tool_low_stock,
        description="低库存/缺货 SKU 清单（确定性库存查询）",
        timeout_s=10.0, max_retries=1, category="perception",
        permission_scope=("Supervisor", "Inventory", "Analyst"),
        side_effect="read", risk_level="low",
        result_provenance="services.inventory.list_inventory"))
    R(S(name="inventory.overview", fn=_tool_inventory_overview,
        description="库存总览：SKU 总数与低库存计数",
        timeout_s=10.0, max_retries=1, category="perception",
        permission_scope=("Supervisor", "Inventory", "Analyst"),
        side_effect="read", risk_level="low",
        result_provenance="services.inventory.list_inventory"))
    R(S(name="selection.analyze", fn=_tool_selection_analyze,
        description="选品五维评分与 Go/No-Go（真实数据源优先）",
        timeout_s=30.0, max_retries=1, category="execution",
        permission_scope=("Supervisor", "Selector", "Scout"),
        side_effect="read", risk_level="low",
        result_provenance="services.selection.analyze",
        input_schema={"type": "object", "properties": {
            "keyword": {"type": "string"}, "market": {"type": "string"}},
            "required": ["keyword"]}))
    R(S(name="selection.calc_profit", fn=_tool_calc_profit,
        description="利润测算：单件利润/毛利率/回本单量（确定性计算）",
        timeout_s=5.0, max_retries=1, category="execution",
        permission_scope=("Supervisor", "Selector"),
        side_effect="read", risk_level="low",
        result_provenance="services.selection.calc_profit",
        input_schema={"type": "object", "properties": {
            "price_cny": {"type": "number"}, "cost_cny": {"type": "number"},
            "shipping_cny": {"type": "number"}},
            "required": ["price_cny", "cost_cny"]}))
    R(S(name="orders.create_anomaly_ticket", fn=_tool_create_anomaly_ticket,
        description="异常订单转站内售后工单（写动作，须审批）",
        timeout_s=10.0, max_retries=0, idempotent=True, category="execution",
        permission_scope=("Supervisor", "Support", "Orders"),
        side_effect="commit", risk_level="medium", approval_required=True,
        idempotency_policy="atomic",
        result_provenance="services.orders.create_anomaly_ticket",
        input_schema={"type": "object", "properties": {
            "order_id": {"type": "integer"}, "anomaly_type": {"type": "string"}},
            "required": ["order_id"]}))
    R(S(name="support.create_ticket", fn=_tool_create_support_ticket,
        description="创建站内客服工单草稿（写动作，须审批；不对外发送）",
        timeout_s=10.0, max_retries=0, idempotent=True, category="execution",
        permission_scope=("Supervisor", "Support"),
        side_effect="commit", risk_level="medium", approval_required=True,
        idempotency_policy="atomic",
        result_provenance="services.support.make_ticket",
        input_schema={"type": "object", "properties": {
            "text": {"type": "string"}, "order_hint": {"type": "string"}},
            "required": ["text"]}))
    # 审批引擎站内写动作注册为 commit 工具：approval.tool_name 与
    # tool_executions.tool_name 同名，会话授权（grants）可按名创建
    R(S(name="listing.deliver_draft", fn=_tool_deliver_listing_draft,
        description="上架物料草稿交付商家确认（写动作，须审批；不自动上架）",
        timeout_s=10.0, max_retries=0, idempotent=True, category="execution",
        permission_scope=("Supervisor", "Selector"),
        side_effect="commit", risk_level="low", approval_required=True,
        idempotency_policy="atomic",
        result_provenance="agent_approvals._write_deliver_listing_draft",
        input_schema={"type": "object", "properties": {
            "artifact_id": {"type": "string"}}, "required": []}))
    R(S(name="station.write_draft", fn=_tool_write_station_draft,
        description="站内草稿写入（写动作，须审批；不对外发送）",
        timeout_s=10.0, max_retries=0, idempotent=True, category="execution",
        permission_scope=("Supervisor", "Support", "Selector"),
        side_effect="commit", risk_level="low", approval_required=True,
        idempotency_policy="atomic",
        result_provenance="agent_approvals._write_station_draft",
        input_schema={"type": "object", "properties": {
            "kind": {"type": "string"}}, "required": []}))



def _tool_deliver_listing_draft(artifact_id=None, **_kw):
    """草稿交付商家确认（与审批引擎 writer 同语义：不自动上架）。"""
    return {"listed": False,
            "note": "草稿已交付商家确认；平台上架须商家手动完成",
            "business_ref": {"type": "listing_draft", "id": artifact_id,
                             "deep_link": "/listing/drafts"}}


def _tool_write_station_draft(kind="station_draft", content=None,
                              run_id=None, **_kw):
    """站内草稿写入：有 run 上下文时落版本化 artifact。"""
    if run_id:
        from . import agent_run_store as store
        created = store.create_artifact(run_id, kind or "station_draft",
                                        content, [])
        return {"artifact_id": created.get("artifact_id") or created.get("id"),
                "business_ref": {"type": "station_draft",
                                 "id": created.get("artifact_id")
                                 or created.get("id")}}
    return {"artifact_id": None,
            "business_ref": {"type": "station_draft", "id": None},
            "note": "无 run 上下文，未落 artifact"}



register_loop_tools()

LOOP_TOOL_NAMES = {"orders.anomaly_scan", "inventory.low_stock",
                   "inventory.overview", "selection.analyze",
                   "selection.calc_profit", "orders.create_anomaly_ticket",
                   "support.create_ticket", "listing.deliver_draft",
                   "station.write_draft"}


# ---------------------------------------------------------------- 闭环 A

def _thinking_register_claim(ctx, step_id, metric, value,
                             evidence_ids=None):
    """思考层断言登记（守卫式：ctx 无思考层时静默跳过）。

    前步结论（价格中位/利润/异常数）登记为可核查断言；后续新
    证据与之冲突时，步末结构化反思触发修正事件（agent_thinking）。
    """
    reg = getattr(ctx, "thinking_claims", None)
    if reg is None or value is None:
        return
    try:
        reg.register(step_id, metric, value,
                     evidence_ids=list(evidence_ids or []))
    except Exception:
        pass


def _thinking_register_assumption(ctx, key, label, value,
                                  source="memory_fill"):
    """思考层假设登记：自动填充值入登记表，后续证据可验证/推翻。"""
    reg = getattr(ctx, "thinking_assumptions", None)
    if reg is None:
        return
    try:
        reg.register(key, label, value=value, source=source)
    except Exception:
        pass


def _days_of(plan) -> int:
    tr = (plan.scope or {}).get("time_range") or {}
    try:
        return max(1, min(90, int(tr.get("days") or 7)))
    except Exception:
        return 7


def run_anomaly_inspection(run: dict, plan, ctx) -> dict:
    """闭环 A 只读+草稿阶段：巡检 → 报告/补货建议/客服草稿 → 待审批动作。

    ctx 由 agent_supervisor 提供：begin_step/end_step/call_tool/
    add_evidence/create_artifact/constraints/completed_steps。
    """
    run_id = run["id"] if "id" in run else run.get("run_id")
    constraints = ctx.constraints or {}
    days = _days_of(plan)
    evidence_ids = []

    # 步骤1：订单异常扫描
    ctx.begin_step("scan_orders")
    scan = ctx.call_tool("scan_orders", "orders.anomaly_scan", {"days": days},
                         agent="Orders")
    scan_val = scan.value if scan.ok and isinstance(scan.value, dict) else {}
    anomalies = scan_val.get("anomalies") or []
    total_scanned = scan_val.get("total_orders_scanned") or 0
    clean_anomalies, _hits = sanitize_payload(anomalies)
    ev_id = ctx.add_evidence("scan_orders", {
        "source": "orders.anomaly_scan", "domain": "orders",
        "resource_ref": f"orders:last_{days}d",
        "fetched_at": scan_val.get("scanned_at") or _now(),
        "content_hash": content_hash_of(clean_anomalies),
        "is_demo": False, "quality_scope": f"近{days}天订单规则巡检",
        "summary": (f"扫描订单 {total_scanned} 条，异常 {len(anomalies)} 条"
                    f"（{scan_val.get('summary', {})}）"),
        "payload": {"total_orders_scanned": total_scanned,
                    "anomaly_count": len(anomalies),
                    "summary": scan_val.get("summary") or {},
                    "params": scan_val.get("params") or {}}})
    evidence_ids.append(ev_id)
    _thinking_register_claim(ctx, "scan_orders", "anomaly_count",
                             len(anomalies), [ev_id])
    ctx.end_step("scan_orders", f"异常 {len(anomalies)} 条 / 扫描 {total_scanned} 条")

    # 步骤2：库存缺口扫描
    ctx.begin_step("scan_inventory")
    low = ctx.call_tool("scan_inventory", "inventory.low_stock", {},
                        agent="Inventory")
    low_val = low.value if low.ok and isinstance(low.value, dict) else {}
    low_items = low_val.get("items") or []
    ov = ctx.call_tool("scan_inventory", "inventory.overview", {},
                       agent="Inventory")
    ov_val = ov.value if ov.ok and isinstance(ov.value, dict) else {}
    total_skus = ov_val.get("total_skus") or 0
    ev_id = ctx.add_evidence("scan_inventory", {
        "source": "inventory.low_stock", "domain": "inventory",
        "resource_ref": "inventory:low_stock",
        "fetched_at": low_val.get("data_as_of") or _now(),
        "content_hash": content_hash_of(low_items),
        "is_demo": False, "quality_scope": "低库存 SKU 清单",
        "summary": f"SKU 总数 {total_skus}，低库存 {len(low_items)} 个",
        "payload": {"total_skus": total_skus, "low_stock": len(low_items),
                    "in_stock": len(low_items) == 0}})
    evidence_ids.append(ev_id)
    _thinking_register_claim(ctx, "scan_inventory", "low_stock",
                             len(low_items), [ev_id])
    ctx.end_step("scan_inventory", f"低库存 {len(low_items)} 个 SKU")

    # 数据为空 → 诚实降级 partial + 缺项清单（不造假、不拒绝终态）
    missing_items = []
    if total_scanned == 0:
        missing_items.append({"item": "订单数据",
                              "import_hint": "在「订单」页导入平台订单导出表或手工补录后重跑巡检"})
    if total_skus == 0:
        missing_items.append({"item": "库存数据",
                              "import_hint": "在「库存」页创建 SKU 或导入库存表后重跑巡检"})

    # 缺货影响订单：低库存商品名与异常订单商品名交叉（确定性匹配）
    low_names = {str(i.get("product_name") or "") for i in low_items}
    affected = [a for a in clean_anomalies
                if a.get("product_name") and a["product_name"] in low_names]

    # 步骤3：风险审查（约束校验：禁止动作绝不产生）
    ctx.begin_step("review")
    allow_send = bool(constraints.get("allow_external_send"))
    allow_purchase = bool(constraints.get("allow_purchase"))
    review_notes = []
    if not allow_send:
        review_notes.append("约束 allow_external_send=False：客服内容仅生成草稿，不发送")
    if not allow_purchase:
        review_notes.append("约束 allow_purchase=False：补货仅建议，不下采购单")
    ctx.end_step("review", "；".join(review_notes) or "约束校验通过")

    # 步骤4：产物（异常报告/补货建议/客服草稿）
    ctx.begin_step("drafts")
    report = {
        "scope": {"days": days, "shop_id": (plan.scope or {}).get("shop_id")},
        "data_as_of": scan_val.get("scanned_at") or _now(),
        "total_orders_scanned": total_scanned,
        "total_skus": total_skus,
        "anomalies": clean_anomalies,
        "summary": scan_val.get("summary") or {"total": len(anomalies)},
        "stock_affected_orders": affected,
        "missing_items": missing_items,
        "constraints_applied": {"allow_external_send": allow_send,
                                "allow_purchase": allow_purchase},
    }
    report_art = ctx.create_artifact("drafts", "anomaly_report", report,
                                     evidence_ids)
    replenishment = {
        "suggestion_only": not allow_purchase,
        "note": ("仅补货建议，未下采购单" if not allow_purchase
                 else "已允许采购仍须人工确认下单"),
        "items": [{"sku_id": i.get("id"), "sku_code": i.get("sku_code"),
                   "product_name": i.get("product_name"),
                   "quantity": i.get("quantity"),
                   "alert_threshold": i.get("alert_threshold"),
                   "shortage": i.get("shortage_to_threshold"),
                   "suggested_qty": i.get("shortage_to_threshold")}
                  for i in low_items],
    }
    repl_art = ctx.create_artifact("drafts", "replenishment_suggestion",
                                   replenishment, evidence_ids)
    drafts = []
    for a in clean_anomalies:
        if a.get("type") == "refund_spike":
            continue
        drafts.append({
            "order_id": a.get("order_id"), "order_no": a.get("order_no"),
            "anomaly_type": a.get("type"),
            "text": (f"您好，您的订单 {a.get('order_no')} "
                     f"{a.get('suggestion') or '我们正在跟进处理，请稍候。'}"),
            "status": "draft_not_sent" if not allow_send else "draft_pending_send_approval",
        })
    draft_art = ctx.create_artifact("drafts", "support_draft",
                                    {"drafts": drafts,
                                     "external_send": False,
                                     "note": "草稿未发送；发送须单独批准"},
                                    evidence_ids)
    ctx.end_step("drafts", f"报告/补货建议/客服草稿（{len(drafts)} 条）已生成")

    if missing_items and total_scanned == 0 and total_skus == 0:
        # 无订单/库存数据：报告产物已降级产出（明示缺项），终态
        # partial 而非证据不足拒绝（终态两档制）
        return {"result_quality": "partial",
                "missing_items": missing_items, "pending_approval": None,
                "artifacts": [report_art, repl_art, draft_art],
                "stop_reason": "evidence_gap_downgraded"}

    # 待审批动作：高严重度异常转站内工单（commit，审批后执行）
    ticket_targets = [a for a in clean_anomalies
                      if a.get("severity") == "high" and a.get("order_id")]
    pending = None
    if ticket_targets:
        pending = {"step_id": "commit_tickets",
                   "artifact_id": report_art.get("id") or report_art.get("artifact_id"),
                   "action": "create_anomaly_tickets",
                   "risk_level": "medium",
                   "resource_ref": ",".join(str(a["order_id"]) for a in ticket_targets),
                   "resource_version": content_hash_of(
                       [a["order_id"] for a in ticket_targets])[:16],
                   "targets": [{"order_id": a["order_id"],
                                "anomaly_type": a.get("type")}
                               for a in ticket_targets]}
    quality = "verified" if not missing_items else "partial"
    return {"result_quality": quality, "missing_items": missing_items,
            "pending_approval": pending,
            "artifacts": [report_art, repl_art, draft_art],
            "skipped_steps": [] if pending else ["commit_tickets"],
            "skip_reason": "无高严重度异常，无需转工单",
            "stop_reason": None}


def execute_anomaly_commit(run: dict, plan, ctx, action: dict) -> dict:
    """审批通过后执行：异常订单转站内工单，逐单回执（幂等网关）。"""
    ctx.begin_step("commit_tickets")
    receipts = []
    for t in action.get("targets") or []:
        args = {"order_id": t["order_id"], "anomaly_type": t.get("anomaly_type") or ""}
        res = ctx.call_tool("commit_tickets", "orders.create_anomaly_ticket",
                            args, agent="Support", approved=True)
        if res.ok:
            v = res.value or {}
            receipts.append({"order_id": t["order_id"],
                             "ticket_id": v.get("ticket_id"),
                             "status": "succeeded",
                             "business_ref": {
                                 "type": "ticket", "id": v.get("ticket_id"),
                                 "deep_link": f"/support/tickets/{v.get('ticket_id')}"}})
        else:
            receipts.append({"order_id": t["order_id"], "ticket_id": None,
                             "status": res.status or "failed",
                             "error": res.error})
    art = ctx.create_artifact("commit_tickets", "action_receipt",
                              {"action": "create_anomaly_tickets",
                               "receipts": receipts,
                               "external_send": False},
                              [], business_ref={"type": "ticket_batch",
                                                "count": len(receipts)})
    ctx.end_step("commit_tickets", f"工单回执 {len(receipts)} 条")
    ok_n = sum(1 for r in receipts if r["status"] == "succeeded")
    return {"receipts": receipts, "artifact": art,
            "result_quality": "verified" if ok_n == len(receipts) else "partial"}


# ---------------------------------------------------------------- 闭环 B

def _selection_sufficiency(result: dict, user_cost, user_price=None) -> tuple:
    """证据充分性判定：(sufficient, missing_items)。

    统一口径唯一实现在 agent_thinking.selection_sufficiency_from_result
    （反思/终局/执行线同口径，thinking-chain 统一充分性要求）：
    真实价格样本 + 非演示成本口径才算充分；用户补充售价+成本构成
    user_provided 带价依据（结论质量 partial 明示，不冒充外部真实
    价格源，方案 §8.2）。
    """
    from .agent_thinking import selection_sufficiency_from_result
    return selection_sufficiency_from_result(result, user_cost,
                                             user_price)


# ---------------------------------------------------------------- 降级测算
# 假设区间利润测算（degraded-step-execution）：缺售价带时以已取到的
# 需求/竞争信号与成本假设做区间测算——售价取同类目可得价格带，或
# 以成本反推盈亏平衡价与目标毛利率场景价；全部数字标「假设·待
# 确认」，逐项列出假设来源。费率结构与 selection.calc_profit 工具
# 默认参数一致（运费 6% + 平台费 8% + 推广 10% + 退货损耗 8%×50%）。

_FEE_VARIABLE_RATE = 0.06 + 0.08 + 0.10 + 0.08 * 0.5  # 0.28


def _price_band_of(candidates: list) -> dict:
    prices = []
    for c in candidates or []:
        p = c.get("price_cny") or (c.get("provenance") or {}).get(
            "price_median")
        try:
            if p:
                prices.append(float(p))
        except (TypeError, ValueError):
            continue
    if not prices:
        return {}
    prices.sort()
    mid = prices[len(prices) // 2] if len(prices) % 2 else \
        (prices[len(prices) // 2 - 1] + prices[len(prices) // 2]) / 2
    return {"min": prices[0], "median": round(mid, 2),
            "max": prices[-1], "sample_count": len(prices)}


def _priced_count_of(candidates: list) -> int:
    n = 0
    for c in candidates or []:
        prov = c.get("provenance") or {}
        if (prov.get("priced_samples") or prov.get("priced_count")
                or c.get("priced_count") or c.get("price_cny")):
            n += 1
    return n


def estimate_profit_interval(ctx, *, keyword, candidates, cost,
                             cost_source_label, user_price=None) -> dict:
    """假设区间利润测算：返回区间产物内容（不落 artifact，调用方落）。

    场景价来源优先级：用户售价（单点）> 同类目价格带（低/中/高）>
    成本反推（盈亏平衡 + 毛利率 15%/30% 场景）。每场景经
    selection.calc_profit 工具确定性计算；成本与价格均缺时如实
    返回 insufficient_basis，不编造数字。
    """
    band = _price_band_of(candidates)
    assumptions = [
        {"item": "费率结构",
         "value": "运费6%+平台费8%+推广10%+退货损耗4%",
         "source": "测算默认参数·待确认", "pending_confirmation": True}]
    if cost is not None:
        assumptions.append({"item": "单件成本", "value": float(cost),
                            "source": cost_source_label,
                            "pending_confirmation": (
                                "待确认" in cost_source_label
                                or "默认" in cost_source_label)})
    scenarios_spec = []
    breakeven_price = None
    if user_price:
        scenarios_spec = [("用户补充售价", float(user_price),
                           "用户补充")]
    elif band:
        scenarios_spec = [
            ("价格带低位", band["min"], f"同类目价格带（样本 {band['sample_count']} 个）"),
            ("价格带中位", band["median"], f"同类目价格带（样本 {band['sample_count']} 个）"),
            ("价格带高位", band["max"], f"同类目价格带（样本 {band['sample_count']} 个）"),
        ]
        assumptions.append({"item": "售价带", "value": band,
                            "source": "同类目可得价格带·待核验",
                            "pending_confirmation": True})
    elif cost is not None:
        denom = 1 - _FEE_VARIABLE_RATE
        breakeven_price = round(float(cost) / denom, 2)
        scenarios_spec = [
            ("盈亏平衡价", breakeven_price, "成本反推（毛利率 0%）"),
            ("目标毛利率15%价", round(float(cost) / (denom - 0.15), 2),
             "成本反推（假设毛利率 15%）"),
            ("目标毛利率30%价", round(float(cost) / (denom - 0.30), 2),
             "成本反推（假设毛利率 30%）"),
        ]
        assumptions.append({"item": "售价场景", "value": breakeven_price,
                            "source": "成本反推盈亏平衡价·待确认",
                            "pending_confirmation": True})
    scenarios = []
    if cost is not None and scenarios_spec:
        for label, price, src in scenarios_spec:
            pres = ctx.call_tool("profit", "selection.calc_profit",
                                 {"price_cny": float(price),
                                  "cost_cny": float(cost)},
                                 agent="Selector")
            profit = pres.value if pres.ok else None
            scenarios.append({
                "label": label, "price_cny": float(price),
                "price_source": src,
                "unit_profit": (profit or {}).get("unit_profit"),
                "margin_rate": (profit or {}).get("margin_rate"),
                "assumption_label": "假设·待确认"})
        if breakeven_price is None and scenarios:
            denom = 1 - _FEE_VARIABLE_RATE
            breakeven_price = round(float(cost) / denom, 2)
    margins = [s["margin_rate"] for s in scenarios
               if s.get("margin_rate") is not None]
    if scenarios and margins:
        conservative, optimistic = min(margins), max(margins)
        mid = sorted(margins)[len(margins) // 2]
        if conservative >= 0.15:
            verdict, lean = "go", "go"
        elif optimistic < 0:
            verdict, lean = "no_go", "no_go"
        else:
            verdict = "undetermined"
            lean = "go" if mid >= 0.15 else ("no_go" if mid < 0
                                             else "neutral")
        outcome = "interval_computed"
    else:
        verdict, lean = "undetermined", "neutral"
        conservative = optimistic = None
        outcome = "insufficient_basis"
    return {
        "keyword": keyword, "degraded": True,
        "assumption_label": "假设·待确认",
        "price_band": band or None,
        "breakeven_price_cny": breakeven_price,
        "cost_cny": (float(cost) if cost is not None else None),
        "scenarios": scenarios,
        "margin_range": ({"min": conservative, "max": optimistic}
                         if margins else None),
        "assumptions": assumptions,
        "directional_verdict": verdict, "lean": lean,
        "outcome": outcome,
        "note": ("利润区间测算（降级）：全部数字为假设·待确认，"
                 "结论为方向性判断而非精确利润断言"
                 if outcome == "interval_computed" else
                 "成本与售价依据均缺，利润不可测算；补齐成本或带价"
                 "样本后可反推盈亏平衡价"),
    }


def run_selection_research(run: dict, plan, ctx) -> dict:
    """闭环 B：选品研究 → 证据门禁 → 利润测算 → go/no-go → 物料草稿。"""
    scope = plan.scope or {}
    keyword = scope.get("keyword") or ""
    selection_ctx = scope.get("selection") or {}
    user_cost = selection_ctx.get("cost_cny")
    user_price = selection_ctx.get("price_cny")
    evidence_ids = []

    # 先例检索（案例记忆命中写入证据）
    try:
        from .cases import precedent_evidence
        for pev in precedent_evidence(keyword or run.get("instruction", ""),
                                      keyword, limit=3,
                                      exclude_run_id=run.get("id")):
            evidence_ids.append(ctx.add_evidence("research", {
                "source": "case_precedent", "domain": "selection",
                "resource_ref": f"case:{pev.get('case_id')}",
                "fetched_at": _now(), "content_hash": content_hash_of(pev),
                "is_demo": False, "quality_scope": "历史案例先例（须交叉验证）",
                "summary": pev["title"], "payload": pev}))
    except Exception:
        pass

    ctx.begin_step("research")
    res = ctx.call_tool("research", "selection.analyze",
                        {"keyword": keyword, "market": scope.get("market") or "both"},
                        agent="Selector")
    result = res.value if res.ok and isinstance(res.value, dict) else {}
    candidates = result.get("candidates") or []
    clean_candidates, _hits = sanitize_payload(candidates)
    ev_id = ctx.add_evidence("research", {
        "source": "selection.analyze", "domain": "selection",
        "resource_ref": f"selection:{keyword}",
        "fetched_at": _now(), "content_hash": content_hash_of(clean_candidates),
        "is_demo": result.get("data_status") in ("demo_only", "insufficient_data"),
        "quality_scope": f"data_status={result.get('data_status')}",
        "summary": (f"候选 {len(candidates)} 个，data_status={result.get('data_status')}，"
                    f"selection_status={result.get('selection_status')}"),
        "payload": {"data_status": result.get("data_status"),
                    "candidate_count": len(candidates),
                    # 统一充分性口径事实（反思/终局同源判定带价/成本）
                    "priced_count": _priced_count_of(clean_candidates),
                    "price_band": _price_band_of(clean_candidates),
                    "cost_basis": ((clean_candidates[0].get("provenance")
                                    or {}).get("cost_basis")
                                   if clean_candidates else None),
                    # 思考层冲突核查指标：补查轮新证据与首轮断言比对
                    "price_median": ((clean_candidates[0].get("provenance")
                                      or {}).get("price_median")
                                     if clean_candidates else None),
                    "top_verdict": (clean_candidates[0].get("verdict")
                                    if clean_candidates else None)}})
    evidence_ids.append(ev_id)
    if clean_candidates:
        _top_prov = clean_candidates[0].get("provenance") or {}
        _thinking_register_claim(ctx, "research", "price_median",
                                 _top_prov.get("price_median"), [ev_id])
        _thinking_register_claim(ctx, "research", "top_verdict",
                                 clean_candidates[0].get("verdict"),
                                 [ev_id])

    sufficient, missing = _selection_sufficiency(result, user_cost, user_price)

    # 证据不足处置：先诊断缺因、自动修复（最多 3 轮补查），修不了才
    # 带行动卡收尾——不直接拒绝、不把排查负担推给用户。
    from .agent_evidence_repair import (
        GAP_CACHE_STALE, GAP_COST_MISSING, MAX_REPAIR_ROUNDS,
        build_action_required, classify_selection_gaps,
        expansion_variants, lookup_cost, touchpoint)

    gaps, repair_attempts = [], []
    cost_source, cost_pending = None, False

    def _emit_repair(etype, payload):
        fn = getattr(ctx, "emit_event", None)
        if callable(fn):
            fn(etype, payload, step_id="research", agent_role="Selector")

    def _priced_count(cands):
        n = 0
        for c in cands or []:
            prov = c.get("provenance") or {}
            if (prov.get("priced_samples") or prov.get("priced_count")
                    or c.get("price_cny")):
                n += 1
        return n

    if not sufficient:
        gaps = classify_selection_gaps(
            result, missing, tool_ok=res.ok,
            tool_error=getattr(res, "error", "") or "")
        _emit_repair("evidence.gap_diagnosed", {
            "gaps": gaps, "missing_items": missing, "keyword": keyword,
            "data_status": result.get("data_status"),
            "repair_plan": [a for g in gaps for a in g["repair_actions"]],
            "max_repair_rounds": MAX_REPAIR_ROUNDS,
            "touchpoint": touchpoint("none", False, True, "自动排查")})
        tried_variants, cost_tried, alt_source_tried = [], False, False
        tried_markets = {scope.get("market") or "both"}
        # 预算预留：修复轮计入 repair 阶段子预算（≤总预算 60%），
        # 触顶即停补查、保结论步（降级测算/判定）额度
        if hasattr(ctx, "budget_phase"):
            ctx.budget_phase = "repair"
        for round_no in range(1, MAX_REPAIR_ROUNDS + 1):
            if sufficient:
                break
            _exhausted_fn = getattr(ctx, "repair_budget_exhausted", None)
            if callable(_exhausted_fn) and _exhausted_fn():
                repair_attempts.append({
                    "gap_kind": (gaps[0]["kind"] if gaps else "unknown"),
                    "action": "budget_reserve", "attempt": round_no,
                    "tool": "budget.reserve",
                    "outcome": "stopped_for_conclusion",
                    "note": "修复/路线子预算已达总预算 60%，停止新补查，"
                            "预留额度产出降级结论"})
                break
            gaps_now = classify_selection_gaps(result, missing)
            kinds = {g["kind"] for g in gaps_now}
            if (GAP_COST_MISSING in kinds and user_cost is None
                    and not cost_tried):
                cost_tried = True
                top0 = clean_candidates[0] if clean_candidates else {}
                _emit_repair("evidence.repair_attempted", {
                    "gap_kind": GAP_COST_MISSING,
                    "action": "merchant_memory_or_default_cost",
                    "attempt": round_no, "max_attempts": MAX_REPAIR_ROUNDS,
                    "keyword": keyword,
                    "note": "查商家记忆/商家成本配置自动填充成本"})
                found = lookup_cost(keyword, top0.get("name") or "",
                                    top0.get("platforms") or [],
                                    selection_ctx)
                attempt = {"gap_kind": GAP_COST_MISSING,
                           "action": "merchant_memory_or_default_cost",
                           "attempt": round_no, "outcome": "not_found"}
                if found:
                    user_cost = found["cost_cny"]
                    cost_source = found["cost_source"]
                    cost_pending = bool(found["pending_confirmation"])
                    ev = ctx.add_evidence("research", {
                        "source": ("merchant_default_cost" if cost_pending
                                   else "merchant_cost_config"),
                        "domain": "selection",
                        "resource_ref": f"cost:{keyword}",
                        "fetched_at": _now(),
                        "content_hash": content_hash_of(found),
                        "is_demo": False,
                        "quality_scope": ("默认成本·待确认" if cost_pending
                                          else "商家成本配置"),
                        "summary": (f"成本自动填充 ¥{user_cost}"
                                    f"（{'默认·待确认' if cost_pending else '商家成本配置'}）"),
                        "payload": found})
                    evidence_ids.append(ev)
                    # 思考层：自动填充成本登记为待验证假设，后续真实
                    # 成本证据可验证/推翻（推翻触发重规划受影响步）
                    _thinking_register_assumption(
                        ctx, "cost_cny",
                        "默认成本·待确认" if cost_pending else "商家成本配置",
                        user_cost,
                        source="memory_fill" if cost_pending
                        else "merchant_config")
                    attempt["outcome"] = "repaired"
                    attempt["cost_cny"] = user_cost
                    attempt["cost_source"] = cost_source
                    _emit_repair("evidence.repaired", {
                        "gap_kind": GAP_COST_MISSING,
                        "action": "merchant_memory_or_default_cost",
                        "attempt": round_no, "cost_cny": user_cost,
                        "cost_source": cost_source,
                        "pending_confirmation": cost_pending,
                        "evidence_id": ev,
                        "note": ("已用默认成本填充（待确认），结论质量封顶 partial"
                                 if cost_pending else
                                 "已用商家成本配置填充成本")})
                repair_attempts.append(attempt)
                sufficient, missing = _selection_sufficiency(
                    result, user_cost, user_price)
                continue
            non_cost = [g for g in gaps_now
                        if g["kind"] != GAP_COST_MISSING]
            gap_kind = (non_cost[0]["kind"] if non_cost
                        else "query_too_narrow")
            variants = [v for v in expansion_variants(keyword)
                        if v not in tried_variants]
            if variants:
                call_kw = variants[0]
                tried_variants.append(call_kw)
                call_market = scope.get("market") or "both"
                action = "expand_query"
            elif "domestic" not in tried_markets:
                call_kw, call_market = keyword, "domestic"
                tried_markets.add(call_market)
                action = ("refresh_cache_retry"
                          if gap_kind == GAP_CACHE_STALE
                          else "switch_source_retry")
            elif not alt_source_tried:
                alt_source_tried = True
                _emit_repair("evidence.repair_attempted", {
                    "gap_kind": gap_kind, "action": "switch_source_retry",
                    "attempt": round_no, "max_attempts": MAX_REPAIR_ROUNDS,
                    "tool": "search_hotspots", "keyword": keyword,
                    "note": "选品源未补齐，切换热点/需求源补查"})
                attempt = {"gap_kind": gap_kind,
                           "action": "switch_source_retry",
                           "attempt": round_no, "tool": "search_hotspots",
                           "outcome": "failed"}
                try:
                    res_alt = ctx.call_tool(
                        "research", "search_hotspots",
                        {"market": "all", "limit": 5}, agent="Scout")
                except Exception:
                    res_alt = None
                if res_alt is not None and res_alt.ok:
                    ev = ctx.add_evidence("research", {
                        "source": "search_hotspots", "domain": "selection",
                        "resource_ref": f"hotspots:{keyword}",
                        "fetched_at": _now(),
                        "content_hash": content_hash_of(res_alt.value),
                        "is_demo": bool(isinstance(res_alt.value, dict)
                                        and res_alt.value.get("is_demo")),
                        "quality_scope": "热点/需求补查证据",
                        "summary": "热点源补查证据已入账",
                        "payload": res_alt.value
                        if isinstance(res_alt.value, (dict, list))
                        else {"value": res_alt.value}})
                    evidence_ids.append(ev)
                    attempt["outcome"] = "evidence_added"
                    _emit_repair("evidence.repaired", {
                        "gap_kind": gap_kind,
                        "action": "switch_source_retry",
                        "attempt": round_no, "tool": "search_hotspots",
                        "evidence_id": ev,
                        "note": "已切换热点源补到需求证据"})
                repair_attempts.append(attempt)
                sufficient, missing = _selection_sufficiency(
                    result, user_cost, user_price)
                continue
            else:
                break
            _emit_repair("evidence.repair_attempted", {
                "gap_kind": gap_kind, "action": action,
                "attempt": round_no, "max_attempts": MAX_REPAIR_ROUNDS,
                "tool": "selection.analyze", "keyword": call_kw,
                "market": call_market,
                "note": ("自动扩大查询词补查" if action == "expand_query"
                         else "切换数据源/刷新缓存重试")})
            attempt = {"gap_kind": gap_kind, "action": action,
                       "attempt": round_no, "keyword": call_kw,
                       "market": call_market, "outcome": "failed"}
            res2 = ctx.call_tool("research", "selection.analyze",
                                 {"keyword": call_kw,
                                  "market": call_market},
                                 agent="Selector")
            if res2.ok and isinstance(res2.value, dict):
                new_result = res2.value
                new_candidates = new_result.get("candidates") or []
                new_clean, _ = sanitize_payload(new_candidates)
                ev = ctx.add_evidence("research", {
                    "source": "selection.analyze", "domain": "selection",
                    "resource_ref": f"selection:{call_kw}",
                    "fetched_at": _now(),
                    "content_hash": content_hash_of(new_clean),
                    "is_demo": new_result.get("data_status") in (
                        "demo_only", "insufficient_data"),
                    "quality_scope": f"data_status={new_result.get('data_status')}",
                    "summary": (f"补查候选 {len(new_candidates)} 个"
                                f"（{action}：{call_kw}）"),
                    "payload": {"data_status": new_result.get("data_status"),
                                "candidate_count": len(new_candidates),
                                "priced_count": _priced_count_of(new_clean),
                                "price_band": _price_band_of(new_clean),
                                "cost_basis": ((new_clean[0].get(
                                    "provenance") or {}).get("cost_basis")
                                    if new_clean else None),
                                "price_median": ((new_clean[0].get(
                                    "provenance") or {}).get("price_median")
                                    if new_clean else None),
                                "top_verdict": (new_clean[0].get("verdict")
                                                if new_clean else None),
                                "repair_of": keyword, "action": action}})
                evidence_ids.append(ev)
                if new_candidates and (_priced_count(new_candidates)
                                       > _priced_count(candidates)
                                       or not candidates):
                    result, candidates = new_result, new_candidates
                    clean_candidates = new_clean
                    attempt["outcome"] = "repaired"
                elif new_candidates:
                    attempt["outcome"] = "evidence_added"
                sufficient, missing = _selection_sufficiency(
                    result, user_cost, user_price)
                if attempt["outcome"] == "repaired" or sufficient:
                    _emit_repair("evidence.repaired", {
                        "gap_kind": gap_kind, "action": action,
                        "attempt": round_no, "keyword": call_kw,
                        "market": call_market, "evidence_id": ev,
                        "candidate_count": len(new_candidates),
                        "note": "补查已补到带价候选，继续利润测算"})
            repair_attempts.append(attempt)
            sufficient, missing = _selection_sufficiency(
                result, user_cost, user_price)
        if hasattr(ctx, "budget_phase"):
            ctx.budget_phase = "main"

    ctx.end_step("research", f"候选 {len(candidates)} 个")

    verified_part = {
        "keyword": keyword, "data_status": result.get("data_status"),
        "candidates": [{"name": c.get("name"), "verdict": c.get("verdict"),
                        "score": c.get("score"),
                        "provenance": c.get("provenance")}
                       for c in clean_candidates[:10]],
        "missing_items": missing,
        "gap_diagnosis": gaps, "repair_attempts": repair_attempts,
        "cost_source": cost_source,
    }
    # 步骤降级执行（degraded-step-execution）：证据缺项时 profit/
    # decision 不整步跳过——profit 以假设区间测算降级产出，decision
    # 基于区间给方向性判断（无依据时明示无法判断，不产方向断言）。
    degraded_steps: list = []

    def _mark_degraded(step_id, reason):
        fn = getattr(ctx, "mark_step_degraded", None)
        if callable(fn):
            fn(step_id, reason)
        if step_id not in degraded_steps:
            degraded_steps.append(step_id)

    top = clean_candidates[0] if clean_candidates else {}
    prov = top.get("provenance") or {}
    price = user_price or prov.get("price_median") or top.get("price_cny")
    cost = user_cost or prov.get("cost_cny")
    artifacts = []
    if not sufficient:
        artifacts.append(ctx.create_artifact(
            "research", "selection_research_partial", verified_part,
            evidence_ids))

    # 利润测算：证据齐备走确定性全量测算；缺项走假设区间降级测算
    ctx.begin_step("profit")
    profit = None
    interval = None
    if sufficient and price and cost:
        pres = ctx.call_tool("profit", "selection.calc_profit",
                             {"price_cny": float(price), "cost_cny": float(cost)},
                             agent="Selector")
        profit = pres.value if pres.ok else None
        ev_id = ctx.add_evidence("profit", {
            "source": "selection.calc_profit", "domain": "selection",
            "resource_ref": f"profit:{keyword}", "fetched_at": _now(),
            "content_hash": content_hash_of(profit or {}), "is_demo": False,
            "quality_scope": ("user_provided 价/成本" if user_cost else "候选口径"),
            "summary": f"单件利润 {profit.get('unit_profit') if profit else '—'}",
            # 价/成本入 payload：成本假设验证与利润断言冲突核查的依据
            "payload": {**(profit or {}), "cost_cny": float(cost),
                        "price_cny": float(price)}})
        evidence_ids.append(ev_id)
        if profit:
            _thinking_register_claim(ctx, "profit", "unit_profit",
                                     profit.get("unit_profit"), [ev_id])
            _thinking_register_claim(ctx, "profit", "margin_rate",
                                     profit.get("margin_rate"), [ev_id])
        ctx.end_step("profit", "利润测算完成" if profit else "测算工具未产出")
    else:
        _cost_label = ("默认成本·待确认" if cost_pending else
                       "商家成本配置" if cost_source else
                       "用户补充" if user_cost is not None else
                       "候选成本口径")
        interval = estimate_profit_interval(
            ctx, keyword=keyword, candidates=clean_candidates,
            cost=cost, cost_source_label=_cost_label,
            user_price=user_price)
        ev_id = ctx.add_evidence("profit", {
            "source": "selection.profit_interval", "domain": "selection",
            "resource_ref": f"profit_interval:{keyword}",
            "fetched_at": _now(),
            "content_hash": content_hash_of(interval), "is_demo": False,
            "quality_scope": "假设区间测算·待确认",
            "summary": (f"利润区间测算：盈亏平衡价 "
                        f"{interval.get('breakeven_price_cny')}，"
                        f"方向 {interval.get('directional_verdict')}"
                        "（假设·待确认）"),
            "payload": interval})
        evidence_ids.append(ev_id)
        artifacts.append(ctx.create_artifact(
            "profit", "profit_interval", interval, evidence_ids))
        repair_attempts.append({
            "gap_kind": (gaps[0]["kind"] if gaps else "candidate_no_data"),
            "action": "assumption_interval_estimation",
            # 非取证探针：签名工具标 calc_profit，避免误杀同词
            # 取证路线（如 cache_refresh）的已尝试签名过滤
            "tool": "selection.calc_profit",
            "attempt": len(repair_attempts) + 1,
            "outcome": interval["outcome"],
            "note": interval["note"]})
        _mark_degraded("profit",
                       "证据缺项（" + "、".join(
                           m["item"] for m in missing) + "），"
                       "以假设区间测算降级执行")
        ctx.end_step("profit", "利润区间降级测算完成（假设·待确认）")

    # go/no-go 结论：全量路径确定性门槛（毛利率 ≥15% 且单件利润
    # >0）；降级路径基于区间给方向性判断（undetermined 时不产
    # 方向断言，只陈述无法判断与缺口）
    ctx.begin_step("decision")
    if profit:
        go = bool(profit.get("unit_profit", 0) > 0
                  and profit.get("margin_rate", 0) >= 0.15)
        verdict = "go" if go else "no_go"
        decision = {"keyword": keyword, "go": go, "verdict": verdict,
                    "basis": {"profit": profit,
                              "threshold_margin_rate": 0.15,
                              "candidate_verdict": top.get("verdict"),
                              "cost_source": cost_source,
                              "cost_pending_confirmation": cost_pending},
                    "verified_part": verified_part}
    else:
        verdict = (interval or {}).get("directional_verdict",
                                       "undetermined")
        go = verdict == "go"
        decision = {"keyword": keyword, "go": go, "verdict": verdict,
                    "degraded": True,
                    "basis": {"profit_interval": interval,
                              "threshold_margin_rate": 0.15,
                              "candidate_verdict": top.get("verdict"),
                              "cost_source": cost_source,
                              "cost_pending_confirmation": cost_pending,
                              "missing_items": missing,
                              "note": ("方向性判断基于假设区间（待确认），"
                                       "非精确利润断言"
                                       if verdict != "undetermined" else
                                       "当前无法判断：区间证据不足以"
                                       "支持方向结论，缺口见清单")},
                    "verified_part": verified_part}
        _mark_degraded("decision", "基于利润区间降级判定")
    dec_art = ctx.create_artifact("decision", "selection_decision", decision,
                                  evidence_ids)
    ctx.end_step("decision", verdict)

    artifacts.append(dec_art)
    pending = None
    # 物料意图任务（用户明确要上架物料/文案）：no-go 也不跳过草稿——
    # 草稿是内部产物（审批门把关、不自动上架），跳过等于没交付用户
    # 要的东西；no-go 风险在草稿中明示（2026-12-17 审计 L4/L5）。
    _instruction = str(run.get("instruction") or run.get("goal") or "")
    listing_intent = any(k in _instruction for k in
                         ("上架", "物料", "文案", "标题", "详情页", "主图"))
    if go or listing_intent:
        ctx.begin_step("listing_draft")
        _listing_price = price
        if _listing_price is None and interval:
            _scen = interval.get("scenarios") or []
            _listing_price = (_scen[len(_scen) // 2]["price_cny"]
                              if _scen else
                              interval.get("breakeven_price_cny"))
        listing = {
            "keyword": keyword, "status": "draft_not_listed",
            "title_suggestion": f"{top.get('name') or keyword}",
            "price_cny": _listing_price, "cost_cny": cost,
            "selling_points": ["基于真实价格带与利润测算生成，规格参数待商家确认"],
            "note": ("上架物料草稿：未自动上架，商家确认规格/图片后手动上架"
                     if go else
                     "上架物料草稿（内部评估）：go/no-go 结论为 no-go"
                     "（利润未达门槛），草稿仅供内部评估，未自动上架；"
                     "如仍决定上架请先复核成本与定价"),
            "go": go,
        }
        if degraded_steps:
            listing["degraded"] = True
            listing["note"] += ("；本草稿基于降级结论（假设·待确认），"
                                "价格为区间场景价，确认成本与售价后再上架")
            _mark_degraded("listing_draft", "基于降级结论生成草稿")
        list_art = ctx.create_artifact("listing_draft", "listing_draft",
                                       listing, evidence_ids)
        artifacts.append(list_art)
        ctx.end_step("listing_draft", "物料草稿已生成（未上架）")
        pending = {"step_id": "deliver",
                   "artifact_id": list_art.get("id") or list_art.get("artifact_id"),
                   "action": "deliver_listing_draft", "risk_level": "low",
                   "resource_ref": f"selection:{keyword}",
                   "resource_version": content_hash_of(listing)[:16],
                   "targets": []}
    _quality = "verified" if profit else "partial"
    if profit and user_cost and user_price:
        _quality = "partial"  # user_provided 价/成本依据：结论部分查证，明示口径
    if cost_pending:
        _quality = "partial"  # 默认成本·待确认：明示来源，结论质量封顶
    # 独立来源门槛与 Critic 同口径（非演示 distinct source，案例先例
    # 不计）：选品充分性只查带价+成本时，来源=1 会在 Critic 处被
    # 一票否决且无任何补查触发（2026-12-17 审计 S3/L2）。此处先行
    # 判定并以 needs_input 触发 supervisor 路线绕行补源（热点源等）。
    _sources = {str(e.get("source")) for e in
                (getattr(ctx, "evidence_local", None) or [])
                if e.get("source") and not e.get("is_demo")
                and e.get("source") != "case_precedent"}
    # 子运行合并证据经 store 落账：与 supervisor 独立来源口径对齐
    try:
        for _e in ctx.store.list_evidence(ctx.run_id, limit=500) or []:
            _src = str(_e.get("source") or "")
            if not _src or _e.get("is_demo") or _src == "case_precedent":
                continue
            if _src.startswith("child_run:"):
                _sources.add(str((_e.get("payload") or {}).get(
                    "origin_source") or _src))
            else:
                _sources.add(_src)
    except Exception:
        pass
    if user_cost is not None or user_price is not None:
        _sources.add("user_provided")
    _missing = []
    if len(_sources) < 2:
        _missing = [{
            "item": "独立证据来源",
            "hint": f"独立来源仅 {len(_sources)} 个"
                    f"（{'、'.join(sorted(_sources)) or '无'}），低于硬门槛 2 个；"
                    "已自动补查未试数据源"}]
        _quality = "partial"
    # 缺口合并：充分性缺项 + 独立来源缺项（同口径去重）；needs_input
    # 触发 supervisor 路线绕行与行动卡，降级产物已先行产出
    _all_missing = list(missing) + [m for m in _missing
                                    if m["item"] not in
                                    {x["item"] for x in missing}]
    if _all_missing:
        _quality = "partial"
        # 证据依据缺项（真实价格/成本/独立来源）时降级结论先行
        # 收尾：deliver 交付审批不得由降级结论驱动（草稿产物已
        # 产出可见）；补充成本/售价后新一轮复评再建审批。路线
        # 绕行补齐依据时由 supervisor 恢复 pending。
        pending = None
    action_required = (build_action_required(gaps, repair_attempts,
                                             _all_missing)
                       if _all_missing else None)
    return {"result_quality": _quality,
            "missing_items": _all_missing,
            "needs_input": ([m["item"] + "：" + m["hint"]
                             for m in _all_missing]
                            if _all_missing else None),
            "pending_approval": pending, "artifacts": artifacts,
            "gap_diagnosis": gaps, "repair_attempts": repair_attempts,
            "action_required": action_required,
            "degraded_steps": degraded_steps,
            "profit_interval": interval,
            # no-go 且非物料意图时物料/交付步骤明确跳过（决策禁止，
            # 非证据缺项跳过；计划卡不假装待执行）
            "skipped_steps": ([] if (go or listing_intent)
                              else ["listing_draft", "deliver"]),
            "skip_reason": "go/no-go 结论为 no-go，未生成上架物料",
            "stop_reason": ("evidence_gap_downgraded"
                            if _all_missing else None)}


def execute_selection_commit(run: dict, plan, ctx, action: dict) -> dict:
    """审批通过后交付：物料草稿交付回执（不自动上架，allow_listing 亦然）。"""
    ctx.begin_step("deliver")
    receipt = {"action": "deliver_listing_draft", "status": "succeeded",
               "listed": False,
               "note": "草稿已交付商家确认；平台上架须商家手动完成（本系统不自动上架）",
               "business_ref": {"type": "listing_draft",
                                "id": action.get("artifact_id"),
                                "deep_link": "/listing/drafts"}}
    art = ctx.create_artifact("deliver", "action_receipt",
                              {"receipts": [receipt]}, [],
                              business_ref=receipt["business_ref"])
    ctx.end_step("deliver", "物料草稿已交付（未上架）")
    return {"receipts": [receipt], "artifact": art, "result_quality": "verified"}
