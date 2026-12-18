"""Agent 体验重做·线 1 回归测试：卡死根因修复（澄清可见/自动推进/看门狗）。

覆盖硬标准：
- 澄清问题事件必达事件流（结构化：问题+选项+超时默认假设，单发）；
- 步骤自动推进到终态（审批/结论），未执行步骤明确 blocked/skipped；
- 看门狗：澄清超时按假设推进或证据不足收尾、审批超时不执行收尾、
  运行停滞诊断恢复/报错终结；
- LLM 可用默认 llm、回退规则带 llm_unavailable 原因；
- tool.completed 带 human_summary + detail；
- 模糊目标二选一（假设推进或结构化澄清），证据不足型目标丝滑终结。
"""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app import agent_supervisor as sup
from app import agent_watchdog as watchdog
from app.agent_dto import Plan, PlanStep


# ---------------------------------------------------------------- 底座替身

class FakeStore:
    def __init__(self):
        self.runs = {}
        self.events = []
        self.evidence = []
        self.artifacts = []
        self.approvals = {}
        self.checkpoints = {}
        self.tool_execs = {}
        self.budget_used = {}
        self.messages = []
        self.steers = []
        self.pause = False
        self.cancel = False
        self._seq = 0
        self.clock = datetime.now(timezone.utc)
        self._lock = threading.RLock()

    def _n(self):
        with self._lock:
            self._seq += 1
            return self._seq

    def create_run(self, run_id, instruction, context=None, constraints=None,
                   budget=None):
        run = {"id": run_id, "run_id": run_id, "task_id": f"task-{run_id}",
               "instruction": instruction, "goal": instruction,
               "status": "queued", "run_status": "queued", "version": 1,
               "context": context or {},
               "constraints": constraints or {"allow_external_send": False,
                                              "allow_purchase": False,
                                              "allow_listing": False},
               "budget": budget or {"max_steps": 12, "max_wall_seconds": 300,
                                    "max_credits": 3.0, "max_tool_calls": 40},
               "plan": None, "last_event_seq": 0,
               "created_at": self.clock.isoformat(),
               "lease_owner": None, "lease_expires_at": None,
               "heartbeat_at": None}
        self.runs[run_id] = run
        return run

    def get_run(self, run_id):
        run = self.runs.get(run_id)
        return dict(run) if run else None

    def list_active_runs(self, limit=200):
        return [dict(r) for r in self.runs.values()
                if r["status"] not in ("completed", "failed", "cancelled")]

    _EVENT_FOR = {"planning": "run.started", "running": "run.started",
                  "waiting_approval": "approval.required",
                  "waiting_input": "input.required",
                  "pausing": "run.paused", "paused": "run.paused",
                  "cancelling": "run.cancelled", "cancelled": "run.cancelled",
                  "completed": "run.completed", "failed": "run.failed",
                  "interrupted": "run.interrupted", "queued": "run.queued"}

    def _emit(self, run_id, type_, payload=None, step_id=None, agent_role=None):
        with self._lock:
            run = self.runs.get(run_id)
            seq = (run["last_event_seq"] + 1) if run else self._n()
            if run:
                run["last_event_seq"] = seq
            ev = {"run_id": run_id, "type": type_, "payload": payload or {},
                  "seq": seq, "step_id": step_id, "agent_role": agent_role,
                  "occurred_at": self.clock.isoformat()}
            self.events.append(ev)
            return ev

    def transition(self, run_id, to_status, **kw):
        run = self.runs[run_id]
        run["status"] = str(to_status)
        run["run_status"] = str(to_status)
        run.update({k: v for k, v in kw.items()
                    if k not in ("event_type", "event_payload", "fencing_token")})
        run["version"] = run.get("version", 1) + 1
        etype = kw.get("event_type") or self._EVENT_FOR.get(str(to_status))
        if etype:
            self._emit(run_id, etype, kw.get("event_payload") or {})
        return dict(run)

    def set_plan(self, run_id, plan_dict, expected_version=None, **kw):
        had_plan = bool(self.runs[run_id].get("plan"))
        self.runs[run_id]["plan"] = plan_dict
        self._emit(run_id, kw.get("event_type") or
                   ("plan.revised" if had_plan else "plan.created"),
                   kw.get("event_payload") or {})
        return dict(self.runs[run_id])

    def add_evidence(self, run_id, ev, **kw):
        ev_id = f"ev-{self._n()}"
        self.evidence.append({"id": ev_id, "run_id": run_id, **ev})
        self._emit(run_id, "evidence.added", {"evidence_id": ev_id})
        return ev_id

    def create_artifact(self, run_id, kind, content, evidence_ids, business_ref=None, **kw):
        art = {"id": f"art-{self._n()}", "kind": kind, "content": content,
               "evidence_ids": evidence_ids, "business_ref": business_ref}
        self.artifacts.append(art)
        self._emit(run_id, "artifact.created", {"artifact_id": art["id"], "kind": kind})
        return art

    def create_approval(self, run_id, step_id, artifact_id, action, risk_level,
                        resource_ref, resource_version):
        appr = {"id": f"appr-{self._n()}", "run_id": run_id, "step_id": step_id,
                "artifact_id": artifact_id, "action": action,
                "risk_level": risk_level, "resource_ref": resource_ref,
                "resource_version": resource_version, "status": "pending",
                "created_at": self.clock.isoformat(),
                "expires_at": (self.clock + timedelta(hours=72)).isoformat()}
        self.approvals[appr["id"]] = appr
        self._emit(run_id, "approval.required", {"approval_id": appr["id"]})
        return appr

    def list_approvals(self, run_id):
        return [a for a in self.approvals.values() if a["run_id"] == run_id]

    def get_approval(self, approval_id):
        return self.approvals.get(approval_id)

    def update_approval(self, approval_id, **fields):
        appr = self.approvals.get(approval_id)
        if appr:
            appr.update(fields)
        return appr

    def reserve_budget(self, run_id, credits=0.0, steps=0, tool_calls=0):
        budget = self.runs[run_id]["budget"]
        used = self.budget_used.setdefault(
            run_id, {"credits": 0.0, "steps": 0, "tool_calls": 0})
        if (used["credits"] + credits > budget["max_credits"]
                or used["steps"] + steps > budget["max_steps"]
                or used["tool_calls"] + tool_calls > budget["max_tool_calls"]):
            return False
        used["credits"] += credits
        used["steps"] += steps
        used["tool_calls"] += tool_calls
        return True

    def settle_budget(self, run_id, credits_actual=0.0, usage=None):
        return {"credits_actual": credits_actual, "usage": usage or {}}

    def save_checkpoint(self, run_id, kind, payload):
        self.checkpoints[(run_id, kind)] = payload

    def load_checkpoint(self, run_id, kind=None):
        return self.checkpoints.get((run_id, kind or "step_done"))

    def claim_tool_execution(self, idem_key, run_id, step_id, tool_name, args_hash):
        if idem_key in self.tool_execs:
            return self.tool_execs[idem_key], False
        row = {"idem_key": idem_key, "run_id": run_id, "step_id": step_id,
               "tool": tool_name, "args_hash": args_hash, "status": "running",
               "result": None, "external_ref": ""}
        self.tool_execs[idem_key] = row
        return row, True

    def finish_tool_execution(self, idem_key, status, result, external_ref=""):
        row = self.tool_execs.get(idem_key)
        if row:
            row.update({"status": status, "result": result,
                        "external_ref": external_ref})

    def is_pause_requested(self, run_id):
        return self.pause

    def is_cancel_requested(self, run_id):
        return self.cancel

    def list_messages(self, task_id):
        return list(self.messages)

    def list_steers(self, run_id):
        return list(self.steers)


class FakeEvents:
    def __init__(self, store):
        self.store = store

    def emit(self, run_id, type, payload=None, step_id=None, agent_role=None,
             attempt_id=""):
        return self.store._emit(run_id, type, payload or {},
                                step_id=step_id, agent_role=agent_role)

    def list_events(self, run_id, after_seq=0, limit=100):
        rows = [e for e in self.store.events
                if e["run_id"] == run_id and e["seq"] > int(after_seq or 0)]
        return rows[:int(limit)]


@pytest.fixture()
def fake(client, monkeypatch):
    store = FakeStore()
    events = FakeEvents(store)
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    monkeypatch.setattr(sup, "_llm_available_reason",
                        lambda run: "测试环境未配置 LLM")
    return store, events


def _types(store):
    return [e["type"] for e in store.events]


def _events_of(store, type_):
    return [e for e in store.events if e["type"] == type_]


def _events_for(store, run_id, type_=None):
    rows = [e for e in store.events if e["run_id"] == run_id]
    if type_ is not None:
        rows = [e for e in rows if e["type"] == type_]
    return rows


def _fake_selection_result():
    return {"keyword": "宠物喂食器", "data_status": "real",
            "selection_status": "ok", "data_time": "2026-12-16",
            "candidates": [{"name": "宠物喂食器 Pro", "verdict": "go",
                            "score": 82,
                            "provenance": {"priced_samples": 25,
                                           "price_median": 199.0,
                                           "cost_basis": "demo_estimate"}}]}


def _patch_selection(monkeypatch):
    from app import tools_robust
    spec = tools_robust.get_spec("selection.analyze")
    monkeypatch.setattr(spec, "fn",
                        lambda keyword, market="both": _fake_selection_result())


def _seed_orders_inventory():
    from app.services import inventory, orders
    import uuid
    suffix = uuid.uuid4().hex[:8]
    old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    orders.create_order({"order_no": f"T-OVERDUE-{suffix}", "platform": "taobao",
                         "product_name": "宠物喂食器", "quantity": 1,
                         "amount": 199.0, "status": "pending_ship",
                         "ordered_at": old, "province": "浙江省",
                         "city": "杭州市"})
    inventory.create_sku(f"SKU-FEED-{suffix}", "宠物喂食器", quantity=2,
                         alert_threshold=10)


VAGUE_GOAL = ("基于真实价格与成本依据判断当前选品方向是否值得进入，"
              "给出结论与证据；证据不足时明确说缺什么，不要用模拟数据补齐。")


# ---------------------------------------------------------------- 澄清契约

def test_cost_gap_repaired_from_default_and_advances(fake, monkeypatch):
    """成本缺失不拒绝：诊断→默认成本填充明示来源→自动推进到审批。"""
    store, _ = fake
    from app.agent_evidence_repair import summarize_touchpoints

    _patch_selection(monkeypatch)
    store.create_run("run-c1", "帮我判断宠物喂食器是否适合进入，需要真实价格和成本依据",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器"}})
    sup.execute_run("run-c1")
    run = store.get_run("run-c1")
    assert run["status"] == "waiting_approval", run
    assert run["status"] != "waiting_input"
    gaps = _events_for(store, "run-c1", "evidence.gap_diagnosed")
    assert gaps and any(g["kind"] == "cost_missing"
                        for g in gaps[0]["payload"]["gaps"])
    repaired = _events_for(store, "run-c1", "evidence.repaired")
    assert repaired
    assert repaired[0]["payload"]["action"] == \
        "merchant_memory_or_default_cost"
    assert repaired[0]["payload"]["cost_source"] in (
        "merchant_memory", "default_pending_confirmation")
    # 成本已自动补齐：不再发澄清问题卡打断用户
    assert not _events_for(store, "run-c1", "input.required")
    assert not _events_for(store, "run-c1", "evidence.action_required")
    concl = _events_for(store, "run-c1", "conclusion.emitted")
    assert concl and concl[0]["payload"]["status"] == "awaiting_approval"
    assert concl[0]["payload"]["result_quality"] == "partial"
    decision = next(a for a in store.artifacts
                    if a["kind"] == "selection_decision")
    assert decision["content"]["basis"]["cost_source"] == \
        repaired[0]["payload"]["cost_source"]
    stats = summarize_touchpoints(_events_for(store, "run-c1"))
    assert stats["required_by_type"] == {"approval": 1}


def test_vague_goal_structured_clarification_then_supplement_advances(fake, monkeypatch):
    """模糊目标不中断：先发品类问题卡并按证据不足收尾，补充后新一轮推进。"""
    store, _ = fake
    _patch_selection(monkeypatch)
    store.create_run("run-vague", VAGUE_GOAL, context={"domain": "general"})
    sup.execute_run("run-vague")
    run = store.get_run("run-vague")
    # 不允许既不推进也不提问的中间态：问题卡可见且运行已终结
    assert run["status"] == "completed", run
    # 终态两档制：证据不足降级 partial 结论（不再 insufficient_evidence）
    assert run.get("result_quality") == "partial"
    concl = _events_for(store, "run-vague", "conclusion.emitted")
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["quality"] == "partial"
    assert concl[0]["payload"]["confidence"]["level"] == "low"
    reqs = _events_for(store, "run-vague", "input.required")
    assert len(reqs) == 1
    p = reqs[0]["payload"]
    assert "关键词" in p["question"]
    assert len(p["options"]) >= 2 and p["default_assumption"]
    assert p["allow_other"] is True
    assert p["recommended_value"] == "conclude"
    assert p["auto_filled"] is True
    assert _events_for(store, "run-vague", "input.auto_filled")
    # 计划事件明示已应用的默认假设（assumed 标注的推进口径）
    created = _events_for(store, "run-vague", "plan.created")
    assert created and created[0]["payload"].get("assumptions")
    # 证据缺项步降级 degraded（非 skipped）：每步有降级原因与计划更新
    degraded = {e["step_id"] for e in _events_for(store, "run-vague", "step.degraded")}
    assert {"research", "profit", "decision", "listing_draft", "deliver"} <= degraded
    skipped = {e["step_id"] for e in _events_for(store, "run-vague", "step.skipped")}
    assert not ({"research", "profit", "decision"} & skipped)
    upd = _events_for(store, "run-vague", "plan.updated")
    assert upd and any(s["status"] == "degraded"
                       for s in upd[-1]["payload"]["steps"])

    # 用户补充品类+成本+售价 → 新一轮 run 吸收关键词与价/成本 → 自动推进到审批
    store.messages = [{"author": "sang",
                       "text": "宠物喂食器，成本 60 元，售价 129 元"}]
    store.create_run("run-vague-2", VAGUE_GOAL, context={"domain": "general"})
    sup.execute_run("run-vague-2")
    run2 = store.get_run("run-vague-2")
    assert run2["status"] == "waiting_approval", run2
    assert not _events_for(store, "run-vague-2", "input.required")
    decision = next(a for a in store.artifacts
                    if a["kind"] == "selection_decision")
    assert decision["content"]["keyword"] == "宠物喂食器"


def test_steps_auto_advance_to_approval(fake, monkeypatch):
    """参数齐全时 5 步自动推进到审批，无需用户催促、无澄清打断。"""
    store, _ = fake
    _patch_selection(monkeypatch)
    store.create_run("run-auto", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0,
                                            "price_cny": 199.0}})
    sup.execute_run("run-auto")
    run = store.get_run("run-auto")
    assert run["status"] == "waiting_approval", run
    assert "input.required" not in _types(store)
    tools_done = {e["payload"].get("tool")
                  for e in _events_of(store, "tool.completed")}
    assert {"selection.analyze", "selection.calc_profit"} <= tools_done
    completed_steps = {e["step_id"] for e in _events_of(store, "agent.completed")}
    assert {"research", "profit", "decision", "listing_draft"} <= completed_steps


# ---------------------------------------------------------------- 看门狗

def test_clarification_spec_keyword_known_continues():
    """回归（2026-12-17 审计 S2/S3）：指令品类已明时，问题文本提到
    「子品类/品类经验」不得触发品类缺失零执行收尾；成本缺失先按
    默认成本·待确认继续，不抢占选品闭环自动填充。"""
    spec = sup._clarification_spec(
        ["目标销售平台和国家或地区是什么？",
         "可投入资金是多少，是否已有供应链或品类经验？"],
        None, "plan", has_keyword=True)
    assert spec["auto_action"] == "continue_with_assumption", spec
    spec = sup._clarification_spec(
        ["更倾向骨灰盒、纪念饰品还是其他子品类？"], None, "plan",
        has_keyword=False)
    assert spec["auto_action"] == "conclude_insufficient", spec
    spec = sup._clarification_spec(
        ["商家成本：请补充单件成本"], None, "evidence_gap")
    assert spec["auto_action"] == "continue_with_assumption", spec
    assert spec["recommended_value"] == "default_cost", spec


def test_clarification_timeout_concludes_insufficient(fake, monkeypatch):
    """遗留 waiting_input 恢复：看门狗立即自动填充推进，不等 deadline。

    成本缺失新口径（2026-12-17 证据不足清零轮）：先按默认成本
    ·待确认自动填充继续（回 planning 待派发），不再直接证据不足
    收尾；真实价格样本缺失仍走 conclude 路径（见 vague 目标测试）。
    """
    store, events = fake
    _patch_selection(monkeypatch)
    run0 = store.create_run(
        "run-t1", "帮我判断宠物喂食器是否适合进入，需要真实价格和成本依据",
        context={"domain": "selection",
                 "selection": {"keyword": "宠物喂食器"}})
    plan = sup.build_plan(run0)
    store.set_plan("run-t1", plan.model_dump(mode="json"),
                   event_payload={"execution_mode": "rule"})
    payload = sup.build_clarification_payload(
        ["商家成本：请补充单件成本（元）"],
        missing_items=[{"item": "商家成本", "hint": "请补充单件成本（元）"}],
        kind="evidence_gap", plan=plan, run=run0,
        completed_steps=["research"])
    store.save_checkpoint("run-t1", "step_done", {
        "completed_steps": ["research"], "step_cache": {},
        "pending_question": payload,
        "needs_input": payload["clarifications"]})
    store.runs["run-t1"]["status"] = "waiting_input"
    store.runs["run-t1"]["run_status"] = "waiting_input"
    # deadline 尚在未来也立即处理（deadline 只作卡片收起时机）
    dispatched = []
    report = watchdog.sweep(now=store.clock + timedelta(seconds=5),
                            store=store, events=events,
                            dispatch=lambda run: dispatched.append(
                                run["run_id"]))
    assert report["clarification_timeouts"] == 1
    run = store.get_run("run-t1")
    # 成本缺失按默认成本·待确认自动填充继续：回 planning 并派发续跑
    assert run["status"] == "planning", run
    assert dispatched == ["run-t1"]
    timeouts = _events_for(store, "run-t1", "clarification.timeout")
    assert timeouts
    assert timeouts[0]["payload"]["timeout_action"] == \
        "continue_with_assumption"
    timeouts = _events_for(store, "run-t1", "clarification.timeout")
    assert timeouts and timeouts[0]["payload"]["assumed"] is True
    assert timeouts[0]["payload"]["recovered_legacy_waiting"] is True
    assert _events_for(store, "run-t1", "input.auto_filled")
    # 继续路径不跳过步骤：profit 等步待续跑执行（默认成本·待确认）
    skipped = {e["step_id"] for e in _events_for(store, "run-t1", "step.skipped")}
    assert not ({"profit", "decision", "listing_draft", "deliver"} & skipped)


def test_clarification_timeout_assumes_shop_scope_and_continues(fake):
    """店铺范围澄清即时自动填充：按推荐「全店」直接巡检，不等待。"""
    store, _events = fake
    _seed_orders_inventory()
    store.create_run("run-t2", "巡检订单和库存异常",
                     context={"domain": "orders"})
    sup.execute_run("run-t2")
    run = store.get_run("run-t2")
    assert run["status"] in ("waiting_approval", "completed"), run
    assert run["status"] != "waiting_input"
    reqs = _events_for(store, "run-t2", "input.required")
    assert len(reqs) == 1
    p = reqs[0]["payload"]
    assert p["recommended_value"] == "全店"
    assert p["auto_action"] == "continue_with_assumption"
    assert p["timeout_action"] == "continue_with_assumption"
    assert p["auto_filled"] is True
    assert p["allow_other"] is True
    assert any(o.get("recommended") for o in p["options"])
    filled = _events_for(store, "run-t2", "input.auto_filled")
    assert filled and filled[0]["payload"]["field"] == "shop_scope"
    assert filled[0]["payload"]["value"] == "全店"
    assert not _events_for(store, "run-t2", "clarification.timeout")
    assert _events_for(store, "run-t2", "tool.completed")
    plan = run["plan"]
    assert plan["scope"].get("shop_scope_assumed") == "全店"


def test_watchdog_redispatches_lost_worker(fake):
    """运行停滞+租约丢失：watchdog.triggered → 重新派发 → watchdog.recovered。"""
    store, events = fake
    store.create_run("run-w1", "检查订单异常",
                     context={"domain": "orders", "shop_id": "shop_001"})
    run = store.runs["run-w1"]
    run["status"] = run["run_status"] = "running"
    store._emit("run-w1", "tool.started", {"tool": "orders.anomaly_scan"})
    now = store.clock + timedelta(seconds=300)
    dispatched = []
    report = watchdog.sweep(now=now, store=store, events=events,
                            dispatch=lambda r: dispatched.append(r["run_id"]),
                            stall_s=60)
    assert report["recovered"] == 1
    assert dispatched == ["run-w1"]
    trig = _events_of(store, "watchdog.triggered")
    assert trig and trig[0]["payload"]["diagnosis"] == "worker_lost"
    assert _events_of(store, "watchdog.recovered")


def test_watchdog_redispatch_bounded_then_fails(fake):
    """回归（2026-12-17 审计 S1）：worker_lost 重派必须有界——连续
    重派 ≥3 次仍无进展时明示终结，不得无限恢复循环永久挂起。"""
    store, events = fake
    store.create_run("run-w3", "检查订单异常",
                     context={"domain": "orders", "shop_id": "shop_001"})
    run = store.runs["run-w3"]
    run["status"] = run["run_status"] = "running"
    store._emit("run-w3", "tool.started", {"tool": "orders.anomaly_scan"})
    dispatched = []
    for i in range(4):
        store.clock = store.clock + timedelta(seconds=300)
        report = watchdog.sweep(
            now=store.clock, store=store, events=events,
            dispatch=lambda r: dispatched.append(r["run_id"]), stall_s=60)
        if store.get_run("run-w3")["status"] == "failed":
            break
    assert len(dispatched) == 3, dispatched
    run2 = store.get_run("run-w3")
    assert run2["status"] == "failed"
    assert run2.get("stop_reason") == "watchdog_stall"


def test_watchdog_heartbeat_then_fail_stalled_run(fake):
    """worker 存活但沉默：首轮心跳留痕；再停滞一轮无进展 → 明确报错终结。"""
    store, events = fake
    store.create_run("run-w2", "检查订单异常",
                     context={"domain": "orders", "shop_id": "shop_001"})
    run = store.runs["run-w2"]
    run["status"] = run["run_status"] = "running"
    store._emit("run-w2", "tool.started", {"tool": "orders.anomaly_scan"})
    t1 = store.clock + timedelta(seconds=120)
    store.clock = t1
    run["lease_owner"] = "worker-1"
    run["lease_expires_at"] = (t1 + timedelta(seconds=600)).isoformat()
    run["heartbeat_at"] = t1.isoformat()
    report = watchdog.sweep(now=t1, store=store, events=events,
                            dispatch=lambda r: None, stall_s=60)
    assert report["failed"] == 0
    assert _events_of(store, "run.heartbeat")
    assert store.get_run("run-w2")["status"] == "running"
    # 心跳后仍无进展（看门狗事件在 stall 窗口内）→ 终结并明示
    store.clock = t1 + timedelta(seconds=30)
    run["heartbeat_at"] = store.clock.isoformat()
    report = watchdog.sweep(now=store.clock, store=store, events=events,
                            dispatch=lambda r: None, stall_s=60)
    assert report["failed"] == 1
    run2 = store.get_run("run-w2")
    assert run2["status"] == "failed"
    assert run2.get("stop_reason") == "watchdog_stall"
    failed = _events_of(store, "run.failed")
    assert failed and "看门狗" in failed[0]["payload"]["message"]


def test_approval_timeout_concludes_without_executing(fake, monkeypatch):
    """审批超时：approval.timeout + partial 收尾，写动作绝不自动执行。"""
    store, events = fake
    _patch_selection(monkeypatch)
    store.create_run("run-a1", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0,
                                            "price_cny": 199.0}})
    sup.execute_run("run-a1")
    assert store.get_run("run-a1")["status"] == "waiting_approval"
    appr = next(iter(store.approvals.values()))
    created = datetime.fromisoformat(appr["created_at"])
    report = watchdog.sweep(now=created + timedelta(seconds=1801),
                            store=store, events=events,
                            dispatch=lambda r: None)
    assert report["approval_timeouts"] == 1
    run = store.get_run("run-a1")
    assert run["status"] == "completed"
    assert run.get("stop_reason") == "approval_timeout"
    assert appr["status"] == "expired"
    assert _events_of(store, "approval.timeout")
    # 未产生交付回执（写动作未执行）
    assert not [a for a in store.artifacts if a["kind"] == "action_receipt"]


# ---------------------------------------------------------------- 执行模式

def _llm_selection_plan(role="Selection"):
    return Plan(goal="判断宠物喂食器是否适合进入", plan_version=1,
                success_criteria=["结论有真实证据"],
                scope={"loop": "B", "keyword": "宠物喂食器"},
                steps=[
                    PlanStep(step_id="research", title="选品证据研究",
                             agent_role=role, allowed_tools=["selection.analyze"],
                             expected_output="候选证据",
                             budget_allocation={"credits": 2.0, "steps": 1,
                                                "tool_calls": 2}),
                    PlanStep(step_id="profit", title="利润测算",
                             agent_role=role, depends_on=["research"],
                             allowed_tools=["selection.calc_profit"],
                             expected_output="利润测算",
                             budget_allocation={"credits": 2.0, "steps": 1,
                                                "tool_calls": 1}),
                ])


def test_llm_default_when_available(fake, monkeypatch):
    """LLM 可用默认 llm：角色别名归一+预算封顶后校验通过，不回退规则。"""
    store, _ = fake
    monkeypatch.setattr(sup, "_llm_available_reason", lambda run: "")
    monkeypatch.setattr(sup, "_llm_plan",
                        lambda run, store_: _llm_selection_plan("Selection"))
    run = store.create_run("run-llm", "判断宠物喂食器是否适合进入",
                           context={"domain": "selection",
                                    "selection": {"keyword": "宠物喂食器"}})
    plan = sup.build_plan(run)
    assert plan.scope["execution_mode"] == "llm"
    assert "LLM 规划成功" in plan.scope["execution_mode_reason"]
    # 角色别名 Selection 已归一；步骤 id 不规范时归一为闭环 B 模板
    assert [s.step_id for s in plan.steps] == [
        "research", "profit", "decision", "listing_draft", "deliver"]
    roles = {s.step_id: s.agent_role for s in plan.steps}
    assert roles["research"] == "Selector" and roles["profit"] == "Selector"
    assert "Selection" not in roles.values()
    assert plan.scope.get("plan_normalized")


def test_llm_fallback_carries_reason(fake, monkeypatch):
    """LLM 规划失败回退规则时 execution_mode_reason 带 llm_unavailable 原因。"""
    store, _ = fake
    monkeypatch.setattr(sup, "_llm_available_reason", lambda run: "")

    def _boom(run, store_):
        raise RuntimeError("qoder cli timeout after 30s")

    monkeypatch.setattr(sup, "_llm_plan", _boom)
    run = store.create_run("run-fb", "判断宠物喂食器是否适合进入",
                           context={"domain": "selection",
                                    "selection": {"keyword": "宠物喂食器"}})
    plan = sup.build_plan(run)
    assert plan.scope["execution_mode"] == "rule"
    assert plan.scope["execution_mode_reason"].startswith("llm_unavailable:")
    assert "qoder cli timeout" in plan.scope["llm_fallback_reason"]


# ---------------------------------------------------------------- 人话摘要

def test_human_summary_and_detail_on_tool_completed(fake, monkeypatch):
    """tool.completed 带 human_summary 人话一句，detail 保留原摘要串。"""
    store, _ = fake
    _patch_selection(monkeypatch)
    store.create_run("run-h1", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0,
                                            "price_cny": 199.0}})
    sup.execute_run("run-h1")
    done = _events_of(store, "tool.completed")
    assert done
    for e in done:
        assert e["payload"].get("human_summary"), e
        assert e["payload"].get("detail") is not None
    sel = next(e for e in done if e["payload"]["tool"] == "selection.analyze")
    assert "候选" in sel["payload"]["human_summary"]
    assert "candidates" in sel["payload"]["detail"]
    profit = next(e for e in done
                  if e["payload"]["tool"] == "selection.calc_profit")
    assert "利润" in profit["payload"]["human_summary"]


# ---------------------------------------------------------------- 任意问题兜底

def test_insufficient_evidence_goal_terminates_smoothly(fake, monkeypatch):
    """证据不足型目标：工具全失败也丝滑终结为明确结论，不抛原始异常。"""
    store, _ = fake
    from app import tools_robust
    for name in ("list_data_sources", "search_hotspots"):
        spec = tools_robust.get_spec(name)
        if spec is not None:
            def _raise(**kw):
                raise RuntimeError("upstream exploded: secret detail")
            monkeypatch.setattr(spec, "fn", _raise)
    store.create_run("run-g1", "帮我看看最近有什么赚钱机会",
                     context={"domain": "general"})
    sup.execute_run("run-g1")
    run = store.get_run("run-g1")
    assert run["status"] == "completed", run
    # 证据不足清零（2026-12-17）：仍有带引用断言时降级 partial
    # 呈现结论+缺口节，不再整单 blocked 拒绝；无断言才硬拦截。
    assert run.get("result_quality") == "partial"
    concl = _events_of(store, "conclusion.emitted")
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["missing"]
    assert "run.failed" not in _types(store)
    # 用户可见文案不含原始异常串
    for e in store.events:
        msg = str((e["payload"] or {}).get("message") or "")
        assert "upstream exploded" not in msg


# ---------------------------------------------------------------- 真实底座（PG）

def test_real_store_snapshot_pending_question_and_watchdog(client, monkeypatch):
    """真实 PG 底座：澄清即时自动填充收尾，快照问题卡可改且不阻塞。"""
    from app import agent_events, agent_run_store as store
    from app.agent_dto import CreateTaskRequest
    from app.agent_runs_router import _snapshot

    monkeypatch.setattr(sup, "_llm_available_reason",
                        lambda run: "测试环境未配置 LLM")
    task_id, run_id = store.create_task_run("admin", CreateTaskRequest(
        instruction=VAGUE_GOAL, context={"domain": "general"}))
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert run["run_status"] != "waiting_input"
    assert run["result_quality"] == "partial"
    events = agent_events.list_events(run_id, 0, 500)
    reqs = [e for e in events if e["type"] == "input.required"]
    assert len(reqs) == 1, [e["type"] for e in events]
    p = reqs[0]["payload"]
    assert p["question"] and len(p["options"]) >= 2
    assert any(o.get("recommended") for o in p["options"])
    assert p["allow_other"] is True
    assert p["recommended_value"] == "conclude"
    assert p["auto_filled"] is True
    assert p["auto_fill"]["field"] and p["auto_fill"]["value"] == "conclude"
    assert p["auto_fill"]["reason"]
    assert p["default_assumption"] and p["deadline_at"]
    types = [e["type"] for e in events]
    assert "input.auto_filled" in types
    # 证据缺项步降级 degraded（非 skipped），计划更新同步可见
    assert "step.degraded" in types
    assert "plan.updated" in types
    concl = [e for e in events if e["type"] == "conclusion.emitted"]
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["quality"] == "partial"
    assert "clarification.timeout" not in types
    snap = _snapshot(run)
    assert snap["pending_question"]["question"] == p["question"]
    assert snap["pending_question"]["auto_filled"] is True
    assert snap["execution_mode"] == "rule"
    assert snap["execution_mode_reason"].startswith("llm_unavailable:")


# ---------------------------------------------------------------- 全情况矩阵（后端可测）

def test_tool_retry_recovers_and_demo_degradation_is_marked():
    """工具失败重试与降级：瞬时失败重试成功；全失败降级 demo 且明示。"""
    from app import tools_robust

    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("transient upstream")
        return {"items": [1]}

    spec = tools_robust.ToolSpec(
        name="test.stall_flaky_read", fn=flaky, timeout_s=2,
        max_retries=2, backoff_base_s=0, demo_fallback=None)
    res = tools_robust.execute_tool(spec, agent="Supervisor",
                                    use_cache_fallback=False)
    assert res.ok and res.value == {"items": [1]}
    assert calls["n"] == 2
    assert res.retries == 1
    assert not res.degraded

    calls2 = {"n": 0}

    def always_fail():
        calls2["n"] += 1
        raise RuntimeError("upstream down")

    spec2 = tools_robust.ToolSpec(
        name="test.stall_demo_read", fn=always_fail, timeout_s=2,
        max_retries=2, backoff_base_s=0, demo_fallback={"items": []})
    res2 = tools_robust.execute_tool(spec2, agent="Supervisor",
                                     use_cache_fallback=False)
    assert res2.ok and res2.degraded
    assert res2.degradation == "demo"
    assert res2.value["is_demo"] is True
    assert res2.value["degradation_reason"]
    assert calls2["n"] == 3
    assert res2.retries == 2


def test_watchdog_recovers_planning_model_timeout(fake):
    """模型规划期超时：planning 停滞+租约丢失 → 看门狗重派发恢复。"""
    store, events = fake
    store.create_run("run-w3", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器"}})
    run = store.runs["run-w3"]
    run["status"] = run["run_status"] = "planning"
    store._emit("run-w3", "message.status",
                {"note": "模型规划中", "elapsed_s": 15})
    dispatched = []
    report = watchdog.sweep(
        now=store.clock + timedelta(seconds=180), store=store,
        events=events, dispatch=lambda r: dispatched.append(r["run_id"]),
        stall_s=60)
    assert report["recovered"] == 1
    assert dispatched == ["run-w3"]
    trig = _events_for(store, "run-w3", "watchdog.triggered")
    assert trig and trig[0]["payload"]["diagnosis"] == "worker_lost"
    assert trig[0]["payload"]["action"] == "redispatch"
    assert _events_for(store, "run-w3", "watchdog.recovered")


def test_concurrent_selection_runs_do_not_cross_talk(fake, monkeypatch):
    """并发多任务互不串扰：双选品 run 并行，事件/证据/产物按 run 隔离。"""
    store, _ = fake
    from concurrent.futures import ThreadPoolExecutor

    from app import tools_robust

    barrier = threading.Barrier(2)

    def analyze(keyword, market="both"):
        barrier.wait(timeout=10)
        return {"keyword": keyword, "data_status": "real",
                "selection_status": "ok", "data_time": "2026-12-16",
                "candidates": [{"name": f"{keyword} Pro", "verdict": "go",
                                "score": 82,
                                "provenance": {"priced_samples": 25,
                                               "price_median": 199.0,
                                               "cost_basis": "demo_estimate"}}]}

    spec = tools_robust.get_spec("selection.analyze")
    monkeypatch.setattr(spec, "fn", analyze)
    cases = [("run-conc-a", "宠物喂食器"), ("run-conc-b", "猫砂盆")]
    for rid, kw in cases:
        store.create_run(rid, f"判断{kw}是否适合进入",
                         context={"domain": "selection",
                                  "selection": {"keyword": kw,
                                                "cost_cny": 80.0,
                                                "price_cny": 199.0}})
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(sup.execute_run, [r for r, _ in cases]))
    for rid, kw in cases:
        assert store.get_run(rid)["status"] == "waiting_approval", rid
        refs = {e.get("resource_ref") for e in store.evidence
                if e["run_id"] == rid}
        other = [k for _, k in cases if k != kw][0]
        assert f"selection:{kw}" in refs and f"profit:{kw}" in refs
        assert f"selection:{other}" not in refs
        assert f"profit:{other}" not in refs
        done_tools = {e["payload"].get("tool")
                      for e in _events_for(store, rid, "tool.completed")}
        assert {"selection.analyze", "selection.calc_profit"} <= done_tools
    decisions = {a["content"]["keyword"] for a in store.artifacts
                 if a["kind"] == "selection_decision"}
    assert decisions == {kw for _, kw in cases}
    appr_artifacts = [store.list_approvals(rid)[0]["artifact_id"]
                      for rid, _ in cases]
    assert len(set(appr_artifacts)) == 2


def test_long_generic_plan_completes_all_steps(fake, monkeypatch):
    """超长任务：12 步链式计划完整终结，每步有工具事件与人话摘要。"""
    store, _ = fake
    from app import tools_robust

    monkeypatch.setattr(
        tools_robust.get_spec("list_data_sources"), "fn",
        lambda **kw: {"sources": [{"name": "orders"},
                                  {"name": "inventory"}]})
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {
            "hotspots": [{"term": "宠物喂食器", "heat": 88}]})
    steps = []
    prev = None
    for i in range(1, 13):
        sid = f"s{i:02d}"
        tool = "list_data_sources" if i % 2 else "search_hotspots"
        steps.append(PlanStep(
            step_id=sid, title=f"长任务第{i}步", agent_role="Supervisor",
            depends_on=[prev] if prev else [], allowed_tools=[tool],
            expected_output="证据", required_evidence=[],
            budget_allocation={"credits": 0.1, "steps": 1,
                               "tool_calls": 1}))
        prev = sid
    plan = Plan(
        goal="长任务多步取证", success_criteria=["12步全部完成"],
        scope={"loop": "generic", "domain": "general",
               "execution_mode": "rule",
               "execution_mode_reason": "llm_unavailable: 测试环境未配置 LLM"},
        steps=steps)
    store.create_run(
        "run-long", "长任务多步取证", context={"domain": "general"},
        budget={"max_steps": 20, "max_wall_seconds": 300,
                "max_credits": 10.0, "max_tool_calls": 40})
    store.set_plan(
        "run-long", plan.model_dump(mode="json"),
        event_payload={"execution_mode": "rule",
                       "execution_mode_reason":
                           "llm_unavailable: 测试环境未配置 LLM",
                       "steps": [s.step_id for s in steps]})
    sup.execute_run("run-long")
    run = store.get_run("run-long")
    assert run["status"] == "completed", run
    assert run.get("result_quality") == "verified"
    done_steps = {e["step_id"]
                  for e in _events_for(store, "run-long", "agent.completed")}
    assert done_steps == {s.step_id for s in steps}
    tools_done = _events_for(store, "run-long", "tool.completed")
    assert len(tools_done) == 12
    assert all(e["payload"].get("human_summary")
               and e["payload"].get("detail") is not None
               for e in tools_done)
    concl = _events_for(store, "run-long", "conclusion.emitted")
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert "run.failed" not in [e["type"] for e in
                                _events_for(store, "run-long")]


def test_rejected_approval_closes_without_receipt(fake, monkeypatch):
    """拒绝后流程收尾：partial 完成、明示 approval_rejected、无回执产物。"""
    store, _ = fake
    _patch_selection(monkeypatch)
    store.create_run("run-reject", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0,
                                            "price_cny": 199.0}})
    sup.execute_run("run-reject")
    assert store.get_run("run-reject")["status"] == "waiting_approval"
    appr = store.list_approvals("run-reject")[0]
    store.update_approval(appr["id"], status="rejected")
    sup.execute_run("run-reject")
    run = store.get_run("run-reject")
    assert run["status"] == "completed", run
    assert run.get("result_quality") == "partial"
    assert run.get("stop_reason") == "approval_rejected"
    revisions = _events_for(store, "run-reject", "critic.revision")
    assert any(e["payload"].get("action") == "approval_rejected"
               for e in revisions)
    assert not [a for a in store.artifacts if a["kind"] == "action_receipt"]
    assert store.get_approval(appr["id"])["status"] == "rejected"


def test_real_store_edit_then_approve_executes_once_and_completes(
        client, monkeypatch):
    """改后批准（真实 PG）：编辑产新版本+新审批，批准执行一次后丝滑收尾。"""
    from app import agent_approvals, agent_events
    from app import agent_run_store as store
    from app.agent_dto import CreateTaskRequest

    monkeypatch.setattr(sup, "_llm_available_reason",
                        lambda run: "测试环境未配置 LLM")
    _patch_selection(monkeypatch)
    task_id, run_id = store.create_task_run("admin", CreateTaskRequest(
        instruction="判断宠物喂食器是否适合进入",
        context={"domain": "selection",
                 "selection": {"keyword": "宠物喂食器",
                               "cost_cny": 80.0, "price_cny": 199.0}}))
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "waiting_approval", run
    pending = [a for a in store.list_approvals(run_id)
               if a["status"] == "pending"]
    assert len(pending) == 1
    old = pending[0]
    old_id = old["approval_id"] or old["id"]
    art_id = old["artifact_id"]
    art = store.get_artifact(art_id)
    assert art["kind"] == "listing_draft" and art["version"] == 1
    edited = dict(art["content"] or {})
    edited["title_suggestion"] = "宠物喂食器 Pro（商家改版）"
    edited["price_cny"] = 189.0
    out = agent_approvals.edit_action(old_id, "admin", edited,
                                      reason="商家改标题与售价")
    assert out["ok"] and out["artifact"]["version"] == 2
    assert store.get_approval(old_id)["status"] == "expired"
    new = out["approval"]
    new_id = new["approval_id"] or new["id"]
    assert new["status"] == "pending" and new["artifact_version"] == 2

    decided = agent_approvals.approve_and_execute(new_id, "admin")
    assert decided["ok"] and decided["execution_status"] == "succeeded"
    art2 = store.get_artifact(art_id)
    assert art2["execution_status"] == "succeeded"
    assert art2["content"]["price_cny"] == 189.0

    # 路由层批准后回 running 并派发续跑：supervisor 直接收尾，
    # 不重复执行写动作、不重复建审批。
    run = store.get_run(run_id)
    if run["run_status"] == "waiting_approval":
        store.transition(
            run_id, "running", approval_status="approved",
            event_type="approval.decided",
            event_payload={"approval_id": new_id, "decision": "approve"})
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert run["result_quality"] in ("verified", "partial")
    events = agent_events.list_events(run_id, 0, 500)
    receipts = [e for e in events if e["type"] == "action.receipt"]
    assert len(receipts) == 1
    approvals2 = store.list_approvals(run_id)
    assert len(approvals2) == 2
    assert not [a for a in approvals2 if a["status"] == "pending"]
    assert not [a for a in store.list_artifacts(run_id)
                if a["kind"] == "action_receipt"]


# ---------------------------------------------------------------- 证据不足处置（诊断→修复→行动卡）

def _insufficient_selection(keyword, notes=None, source_status=None):
    return {"keyword": keyword, "data_status": "insufficient_data",
            "selection_status": "insufficient_data", "candidates": [],
            "data_notes": notes or ["带价样本不足"],
            "source_status": source_status or [],
            "missing_items": ["真实商品样本"]}


def test_evidence_repair_expand_query_recovers(fake, monkeypatch):
    """查询太窄→自动扩查补到：诊断 query_too_narrow，扩词后推进到审批。"""
    store, _ = fake
    from app import tools_robust
    from app.agent_evidence_repair import summarize_touchpoints

    calls = []

    def analyze(keyword, market="both"):
        calls.append((keyword, market))
        if keyword == "智能宠物喂食器":
            return _insufficient_selection(keyword)
        return _fake_selection_result()

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    store.create_run("run-repair-q", "判断智能宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "智能宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-repair-q")
    assert store.get_run("run-repair-q")["status"] == "waiting_approval"
    assert calls[0][0] == "智能宠物喂食器"
    assert any(k == "宠物喂食器" for k, _ in calls)
    gaps = _events_for(store, "run-repair-q", "evidence.gap_diagnosed")
    assert gaps and any(g["kind"] == "query_too_narrow"
                        for g in gaps[0]["payload"]["gaps"])
    attempted = _events_for(store, "run-repair-q",
                            "evidence.repair_attempted")
    assert any(e["payload"]["action"] == "expand_query" for e in attempted)
    assert _events_for(store, "run-repair-q", "evidence.repaired")
    assert not _events_for(store, "run-repair-q",
                           "evidence.action_required")
    stats = summarize_touchpoints(_events_for(store, "run-repair-q"))
    assert stats["required_total"] == 1
    assert stats["required_by_type"] == {"approval": 1}
    assert stats["one_click_required"] == 1


def test_evidence_repair_switch_source_after_extraction_failure(
        fake, monkeypatch):
    """抽取失败→换源补到：诊断 extraction_failed，切换市场源后推进。"""
    store, _ = fake
    from app import tools_robust

    def analyze(keyword, market="both"):
        if market == "both":
            return _insufficient_selection(
                keyword, notes=["crawl4ai 抽取失败 429 限流"],
                source_status=[{"source": "crawl4ai-web",
                                "status": "error", "detail": "429"}])
        return _fake_selection_result()

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    store.create_run("run-repair-x", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-repair-x")
    assert store.get_run("run-repair-x")["status"] == "waiting_approval"
    gaps = _events_for(store, "run-repair-x", "evidence.gap_diagnosed")
    assert any(g["kind"] == "extraction_failed"
               for g in gaps[0]["payload"]["gaps"])
    attempted = _events_for(store, "run-repair-x",
                            "evidence.repair_attempted")
    # 国内源修复动作已细化为公开抽取链路（crawl4ai_public_extract）
    assert any(e["payload"]["action"] in ("switch_source_retry",
                                          "crawl4ai_public_extract")
               and e["payload"].get("market") == "domestic"
               for e in attempted)
    assert _events_for(store, "run-repair-x", "evidence.repaired")


def test_evidence_repair_cost_filled_from_default_with_source(
        fake, monkeypatch):
    """成本缺失→默认·待确认填充明示来源：继续测算，结论质量封顶 partial。"""
    store, _ = fake
    _patch_selection(monkeypatch)
    store.create_run("run-repair-c", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "memory_cost_cny": 60.0}})
    sup.execute_run("run-repair-c")
    run = store.get_run("run-repair-c")
    assert run["status"] == "waiting_approval", run
    gaps = _events_for(store, "run-repair-c", "evidence.gap_diagnosed")
    assert any(g["kind"] == "cost_missing"
               for g in gaps[0]["payload"]["gaps"])
    repaired = _events_for(store, "run-repair-c", "evidence.repaired")
    assert repaired and repaired[0]["payload"]["cost_cny"] == 60.0
    assert repaired[0]["payload"]["cost_source"] == "merchant_memory"
    assert not _events_for(store, "run-repair-c",
                           "evidence.action_required")
    decision = next(a for a in store.artifacts
                    if a["kind"] == "selection_decision")
    assert decision["content"]["basis"]["cost_source"] == "merchant_memory"
    cost_ev = [e for e in store.evidence
               if e.get("resource_ref") == "cost:宠物喂食器"]
    assert cost_ev and cost_ev[0]["source"] == "merchant_cost_config"


def test_evidence_source_not_connected_yields_action_card(
        fake, monkeypatch):
    """源未连接→行动卡：修复全试过仍缺，行动卡带入口/快捷字段/有界结论。"""
    store, _ = fake
    from app import tools_robust
    from app.agent_evidence_repair import summarize_touchpoints

    def analyze(keyword, market="both"):
        return _insufficient_selection(
            keyword, notes=["联盟 Key 未配置 needs_key"],
            source_status=[{"source": "taobao_alliance",
                            "status": "needs_key",
                            "detail": "联盟密钥未配置"}])

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {"hotspots": [{"term": "宠物"}]})
    store.create_run("run-repair-s", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-repair-s")
    run = store.get_run("run-repair-s")
    assert run["status"] == "completed", run
    assert run.get("result_quality") == "partial"
    gaps = _events_for(store, "run-repair-s", "evidence.gap_diagnosed")
    assert any(g["kind"] == "source_not_connected"
               for g in gaps[0]["payload"]["gaps"])
    assert _events_for(store, "run-repair-s", "evidence.repair_attempted")
    cards = _events_for(store, "run-repair-s", "evidence.action_required")
    assert len(cards) == 1
    card = cards[0]["payload"]
    assert card["entry_path"] == "admin/sources"
    assert card["entry_label"] == "数据源与连接器"
    assert card["quick_fill_fields"]
    assert card["recommended_value"] == "bounded_conclusion"
    assert any(o.get("recommended") for o in card["options"])
    assert card["touchpoint"]["type"] == "credential"
    assert card["touchpoint"]["required"] is True
    assert card["repair_attempts"]
    concl = _events_for(store, "run-repair-s", "conclusion.emitted")
    # 终态两档制：数据源未接通降级 partial 结论 + 行动卡（用户侧缺项）
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["quality"] == "partial"
    assert concl[0]["payload"]["gaps"]
    assert concl[0]["payload"]["repair_attempts"]
    assert concl[0]["payload"]["next_actions"]
    stats = summarize_touchpoints(_events_for(store, "run-repair-s"))
    assert stats["required_by_type"].get("credential") == 1


def test_evidence_true_missing_bounded_conclusion_with_action_card(
        fake, monkeypatch):
    """真缺→有界结论+行动卡：扩查仍无样本，结论附处置摘要不裸拒绝。"""
    store, _ = fake
    from app import tools_robust

    def analyze(keyword, market="both"):
        return {"keyword": keyword, "data_status": "real",
                "selection_status": "insufficient_data", "candidates": [],
                "data_notes": [], "source_status": [
                    {"source": "domestic", "status": "ok", "items": 0}],
                "missing_items": ["真实商品样本"]}

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {"hotspots": []})
    store.create_run("run-repair-t", "判断智能宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "智能宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-repair-t")
    run = store.get_run("run-repair-t")
    assert run["status"] == "completed", run
    # 证据不足清零（2026-12-17）：真缺时以 partial 降级结论+
    # 行动卡收尾（部分产物带引用成立），不再整单证据不足拒绝。
    assert run.get("result_quality") == "partial"
    attempted = _events_for(store, "run-repair-t",
                            "evidence.repair_attempted")
    # 有界口径（韧性轮更新）：首轮修复 ≤3 + 替代路线绕行 ≤8，
    # 路线穷尽发 route.exhausted 后才收尾，不无限重试。
    assert attempted and len(attempted) <= 11
    assert _events_for(store, "run-repair-t", "route.exhausted")
    assert any(e["payload"]["action"] == "expand_query" for e in attempted)
    cards = _events_for(store, "run-repair-t", "evidence.action_required")
    assert cards and cards[0]["payload"]["options"]
    concl = _events_for(store, "run-repair-t", "conclusion.emitted")
    assert concl and concl[0]["payload"]["missing"]
    assert concl[0]["payload"]["gap_diagnosis"]
    assert concl[0]["payload"]["next_actions"]
    partial = next(a for a in store.artifacts
                   if a["kind"] == "selection_research_partial")
    assert partial["content"]["repair_attempts"]


def test_fail_run_during_cancelling_finalizes_cancelled(monkeypatch):
    """planning 期取消后 worker 抛异常：收尾必须是 cancelled，不得覆盖为 failed。

    回归：线4 验收 B11 首跑 run.cancelled 后紧跟 run.failed
    （InvalidTransition: cancelling→cancelling 被 _fail_run 转 failed）。
    """
    from app import agent_coordinator as coord

    transitions = []

    class StubStore:
        InvalidTransition = Exception

        @staticmethod
        def get_run(run_id):
            return {"run_id": run_id, "run_status": "cancelling"}

        @staticmethod
        def transition(run_id, to_status, **kw):
            transitions.append((run_id, str(to_status), kw.get("stop_reason")))
            return {}

    monkeypatch.setattr(coord, "store", StubStore)
    coord._fail_run("run-cancel-x", None, "execution_error",
                    RuntimeError("不允许从 cancelling 迁移到 cancelling"))
    assert transitions == [("run-cancel-x", "RunStatus.cancelled", "cancelled")], transitions
