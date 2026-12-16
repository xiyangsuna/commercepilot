"""Freefall 深度集成测试：decider 路由/分级/分诊、dry-run 预览、
浏览器帧环与中断、MCP 审批拦截、LoopEngine decider 接入。

离线 fake decider（Freefall FakeDecider 模式映射）：脚本化答案 +
调用记录，不触真实模型。真实浏览器路径无 Playwright 时跳过注明。
"""
import hashlib
import time
from pathlib import Path

import pytest

from app import agent_supervisor as sup
from app import browser_tools as bt
from app import config
from app.agent_dto import Plan, PlanStep, SideEffect

PAGE = "https://seller.example.com/orders"
PAGES = {PAGE: {"title": "订单管理", "elements": [
    {"ref": "e0", "role": "button", "name": "发货", "text": "发货",
     "navigates_to": PAGE},
    {"ref": "e1", "role": "textbox", "name": "备注", "text": ""},
]}}


# ---------------------------------------------------------------- fakes

class FakeDeciderClient:
    """脚本化 decider client：按问题名回答案，记录调用（离线 fake）。"""

    def __init__(self, answers=None, delay_s=0.0, malformed=False):
        self.answers = answers or {}
        self.delay_s = delay_s
        self.malformed = malformed
        self.calls = []
        self.enabled = True
        self.usage = {"model": "fake-decider", "calls": 0,
                      "qoder_credits": 0, "provider": "fake"}

    def chat_json(self, messages, run_id=None, **kw):
        self.calls.append(messages)
        self.usage["calls"] += 1
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.malformed:
            return {"json": {"answers": [{"name": "wrong", "type": "score",
                                          "score": 99}]}, "content": ""}
        # 只回答本次被问到的问题（Freefall FakeDecider 同口径）
        import json as _json
        asked = []
        try:
            prompt = messages[-1]["content"]
            payload = _json.loads(prompt.split("输入：", 1)[1])
            asked = [q["name"] for q in payload.get("questions") or []]
        except Exception:
            asked = list(self.answers)
        rows = []
        for name in asked:
            value = self.answers.get(name)
            if value is None:
                continue
            if isinstance(value, str):
                rows.append({"name": name, "type": "choice", "choice": value})
            elif name in ("risk",):
                rows.append({"name": name, "type": "score", "score": value})
            else:
                rows.append({"name": name, "type": "predicate",
                             "probability": value})
        return {"json": {"answers": rows}, "content": ""}


@pytest.fixture()
def fake_decider(monkeypatch):
    def _install(answers=None, delay_s=0.0, malformed=False):
        client = FakeDeciderClient(answers, delay_s, malformed)
        monkeypatch.setenv("DECIDER_MODEL", "fake-decider")
        monkeypatch.setenv("DECIDER_ENABLED", "1")
        monkeypatch.setattr(sup, "DECIDER_CLIENT_OVERRIDE", client)
        return client
    yield _install
    monkeypatch.setattr(sup, "DECIDER_CLIENT_OVERRIDE", None)


class FakeStore:
    """supervisor 底座替身（含审批更新，供 fast-allow 审计断言）。"""

    def __init__(self):
        self.runs, self.events, self.evidence = {}, [], []
        self.artifacts, self.approvals, self.checkpoints = [], {}, {}
        self.tool_execs, self.budget_used = {}, {}
        self._seq = 0

    def _n(self):
        self._seq += 1
        return self._seq

    def create_run(self, run_id, instruction, context=None, constraints=None):
        run = {"id": run_id, "run_id": run_id, "instruction": instruction,
               "status": "queued", "version": 1, "context": context or {},
               "constraints": constraints or {}, "plan": None,
               "budget": {"max_steps": 12, "max_wall_seconds": 300,
                          "max_credits": 3.0, "max_tool_calls": 40}}
        self.runs[run_id] = run
        return run

    def get_run(self, run_id):
        r = self.runs.get(run_id)
        return dict(r) if r else None

    def transition(self, run_id, to_status, **kw):
        run = self.runs[run_id]
        run["status"] = to_status
        run.update({k: v for k, v in kw.items()
                    if k not in ("event_type", "event_payload", "fencing_token")})
        run["version"] += 1
        return dict(run)

    def set_plan(self, run_id, plan_dict, expected_version=None, **kw):
        self.runs[run_id]["plan"] = plan_dict
        return dict(self.runs[run_id])

    def add_evidence(self, run_id, ev, **kw):
        ev_id = f"ev-{self._n()}"
        self.evidence.append({"id": ev_id, **ev})
        return ev_id

    def create_artifact(self, run_id, kind, content, evidence_ids,
                        business_ref=None, **kw):
        art = {"id": f"art-{self._n()}", "kind": kind, "content": content,
               "evidence_ids": evidence_ids}
        self.artifacts.append(art)
        return art

    def create_approval(self, run_id, step_id, artifact_id, action,
                        risk_level, resource_ref, resource_version):
        appr = {"id": f"appr-{self._n()}", "run_id": run_id,
                "step_id": step_id, "status": "pending",
                "action": action, "risk_level": risk_level}
        self.approvals[appr["id"]] = appr
        return appr

    def get_approval(self, approval_id):
        a = self.approvals.get(approval_id)
        return dict(a) if a else None

    def update_approval(self, approval_id, **fields):
        self.approvals[approval_id].update(fields)
        return dict(self.approvals[approval_id])

    def list_approvals(self, run_id):
        return [a for a in self.approvals.values() if a["run_id"] == run_id]

    def reserve_budget(self, run_id, credits=0.0, steps=0, tool_calls=0):
        used = self.budget_used.setdefault(
            run_id, {"credits": 0.0, "steps": 0, "tool_calls": 0})
        b = self.runs[run_id]["budget"]
        if (used["steps"] + steps > b["max_steps"]
                or used["tool_calls"] + tool_calls > b["max_tool_calls"]):
            return False
        used["steps"] += steps
        used["tool_calls"] += tool_calls
        return True

    def settle_budget(self, run_id, credits_actual=0.0, usage=None):
        return {}

    def save_checkpoint(self, run_id, kind, payload):
        self.checkpoints[(run_id, kind)] = payload

    def load_checkpoint(self, run_id, kind=None):
        return self.checkpoints.get((run_id, kind or "step_done"))

    def get_tool_execution(self, idem_key):
        return self.tool_execs.get(idem_key)

    def finish_tool_execution(self, idem_key, status, result=None,
                              external_ref=""):
        row = self.tool_execs.get(idem_key)
        if row:
            row.update({"status": status, "result": result})

    def is_pause_requested(self, run_id):
        return False

    def is_cancel_requested(self, run_id):
        return False

    def list_messages(self, task_id):
        return []


class FakeEvents:
    def __init__(self, store):
        self.store = store

    def emit(self, run_id, type, payload, step_id=None, agent_role=None,
             attempt_id=""):
        ev = {"run_id": run_id, "type": type, "payload": payload}
        self.store.events.append(ev)
        return ev


@pytest.fixture()
def fake_sup(client, monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", FakeEvents(store))
    from app import agent_controls
    monkeypatch.setattr(agent_controls, "store", store)
    return store


@pytest.fixture()
def fake_driver(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.setenv("BROWSER_EVIDENCE_DIR", str(tmp_path / "ev"))
    drv = bt.FakeDriver(PAGES)
    bt.set_driver_factory(lambda: drv)
    bt.clear_interrupt("default")
    bt.close_session("default")
    yield drv
    bt.set_driver_factory(None)
    bt.close_session("default")
    bt.clear_interrupt("default")


def _decider_events(store):
    return [e for e in store.events if e["type"] == "decider.decision"]


def _tickets_count():
    from app import db
    c = db.conn()
    n = c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    c.close()
    return n


# ---------------------------------------------------------------- decider 路由

def test_decider_routing_fake_model(fake_sup, fake_decider):
    client = fake_decider({"tool_route": "inventory.low_stock"})
    store = fake_sup
    run = store.create_run("run-route", "巡检")
    plan = Plan(goal="x", steps=[PlanStep(
        step_id="scan", agent_role="Analyst",
        allowed_tools=["orders.anomaly_scan", "inventory.low_stock"])])
    ctx = sup._Ctx(run, plan, {})
    step = plan.steps[0]
    pick = sup._decider_pick(run, step,
                             ["orders.anomaly_scan", "inventory.low_stock"],
                             ctx)
    assert pick == "inventory.low_stock"
    assert client.calls, "fake decider 应被调用"
    evs = _decider_events(store)
    assert evs and evs[-1]["payload"]["model_role"] == "decider"
    assert evs[-1]["payload"]["heuristic"] is False
    assert evs[-1]["payload"]["answers"][0]["choice"] == "inventory.low_stock"
    assert evs[-1]["payload"]["latency_ms"] >= 0


def test_decider_routing_heuristic_fallback(fake_sup, monkeypatch):
    monkeypatch.delenv("DECIDER_MODEL", raising=False)
    monkeypatch.delenv("DECIDER_ENABLED", raising=False)
    store = fake_sup
    run = store.create_run("run-heu", "巡检")
    plan = Plan(goal="x", steps=[PlanStep(
        step_id="scan", title="订单异常扫描", agent_role="Analyst",
        allowed_tools=["inventory.low_stock", "orders.anomaly_scan"],
        expected_output="异常订单清单",
        required_evidence=["orders.anomaly_scan"])])
    ctx = sup._Ctx(run, plan, {})
    pick = sup._decider_pick(
        run, plan.steps[0],
        ["inventory.low_stock", "orders.anomaly_scan"], ctx)
    assert pick == "orders.anomaly_scan"
    evs = _decider_events(store)
    assert evs and evs[-1]["payload"]["heuristic"] is True
    assert evs[-1]["payload"]["backend"] == "heuristic"


def test_decider_routing_malformed_fails_closed(fake_sup, fake_decider):
    fake_decider(malformed=True)
    store = fake_sup
    run = store.create_run("run-mal", "巡检")
    plan = Plan(goal="x", steps=[PlanStep(step_id="s", agent_role="Analyst")])
    ctx = sup._Ctx(run, plan, {})
    pick = sup._decider_pick(run, plan.steps[0], ["a-tool", "b-tool"], ctx)
    assert pick == "a-tool"  # 失败关闭：确定性顺序，不采信不可用回复
    evs = _decider_events(store)
    assert evs[-1]["payload"]["malformed"] is True


# ---------------------------------------------------------------- 风险分级

def test_decider_risk_grading_levels(monkeypatch):
    monkeypatch.delenv("DECIDER_MODEL", raising=False)
    low = sup.decider_risk_grade("listing.deliver_draft", {})
    assert low["level"] == "low" and low["approval_strength"] == "standard"
    med = sup.decider_risk_grade("orders.create_anomaly_ticket",
                                 {"order_id": 1})
    assert med["level"] == "med"
    assert med["approval_strength"] == "standard_with_preview"
    high = sup.decider_risk_grade("send_feishu_card", {"title": "日报"})
    assert high["level"] == "high"
    assert high["approval_strength"] == "enhanced"
    assert any("地板" in r for r in high["reasons"])
    read = sup.decider_risk_grade("orders.anomaly_scan", {})
    assert read["level"] == "low"


def test_decider_risk_floor_beats_low_model_score(fake_decider):
    fake_decider({"risk": 0})  # 模型给最低分，地板仍须生效
    grade = sup.decider_risk_grade(
        "support.create_ticket", {"text": "请发送退款通知给客户"})
    assert grade["level"] == "high"
    assert grade["score"] >= 0.85


def test_decider_risk_malformed_fails_closed_high(fake_decider):
    fake_decider(malformed=True)
    grade = sup.decider_risk_grade("listing.deliver_draft", {})
    assert grade["level"] == "high" and grade["malformed"] is True
    assert grade["score"] is None


def test_decider_timeout_discards_late_answer(fake_decider, monkeypatch):
    fake_decider({"risk": 4}, delay_s=0.35)
    monkeypatch.setenv("DECIDER_TIMEOUT_S", "0.1")
    grade = sup.decider_risk_grade("listing.deliver_draft", {})
    # 迟到高分被丢弃：以启发式+规格基线为准（低风险草稿交付）
    assert grade["level"] == "low"
    assert grade["heuristic"] is True


def test_two_tier_decider_switches(monkeypatch):
    monkeypatch.setenv("DECIDER_MODEL", "fast-model")
    monkeypatch.setenv("DECIDER_ENABLED", "0")
    st = config.two_tier_status()
    assert st["mode"] == "decider_disabled"
    assert st["decider_backend"] == "heuristic"
    assert st["decider_enabled"] is False
    monkeypatch.setenv("DECIDER_ENABLED", "1")
    st = config.two_tier_status()
    assert st["mode"] == "two_tier" and st["decider_backend"] == "model"
    assert st["risk_thresholds"]["high"] == 0.6


# ---------------------------------------------------------------- 审批分诊

def _generic_plan(commit_tools):
    return Plan(goal="g", scope={"loop": "generic"}, steps=[
        PlanStep(step_id="gather", agent_role="Analyst",
                 # 双来源取证（Critic 独立来源硬门 ≥2）
                 allowed_tools=["list_data_sources", "search_hotspots"],
                 expected_output="证据"),
        PlanStep(step_id="act", agent_role="Supervisor",
                 depends_on=["gather"], allowed_tools=commit_tools,
                 side_effect=SideEffect.commit, approval_required=True,
                 expected_output="回执"),
    ])


def test_triage_fast_deny_external_send(fake_sup):
    store = fake_sup
    store.create_run("run-deny", "发日报", context={})
    plan = _generic_plan(["send_feishu_card"])
    store.set_plan("run-deny", plan.model_dump(mode="json"),
                   expected_version=1)
    sup.execute_run("run-deny")
    run = store.get_run("run-deny")
    assert run["status"] == "completed", run
    assert run.get("stop_reason") == "decider_auto_denied"
    assert store.approvals == {}, "快速拒绝不应建审批"
    assert _decider_events(store), "分诊判断须落 decider.decision 事件"
    denied = [e for e in store.events
              if e["type"] == "critic.revision"
              and e["payload"].get("action") == "decider_auto_denied"]
    assert denied


def test_triage_fast_track_default_keeps_human_approval(fake_sup):
    store = fake_sup
    store.create_run("run-track", "交付草稿", context={})
    plan = _generic_plan(["listing.deliver_draft"])
    store.set_plan("run-track", plan.model_dump(mode="json"),
                   expected_version=1)
    sup.execute_run("run-track")
    run = store.get_run("run-track")
    assert run["status"] == "waiting_approval", run
    assert len(store.approvals) == 1
    appr = next(iter(store.approvals.values()))
    assert appr["action"]["triage"]["verdict"] == "fast_track"
    assert appr["action"]["risk_grade"]["level"] == "low"
    preview = appr["action"]["preview"]
    assert preview["rollback"] and preview["impact_scope"]
    assert preview["previews"][0]["action_description"]
    # 预览 artifact 在审批前已产出
    assert any(a["kind"] == "dry_run_preview" for a in store.artifacts)


def test_triage_fast_allow_opt_in_executes(fake_sup):
    store = fake_sup
    store.create_run("run-allow", "交付草稿",
                     context={"decider_fast_allow": True})
    plan = _generic_plan(["listing.deliver_draft"])
    store.set_plan("run-allow", plan.model_dump(mode="json"),
                   expected_version=1)
    sup.execute_run("run-allow")
    run = store.get_run("run-allow")
    assert run["status"] == "completed", run
    assert len(store.approvals) == 1
    appr = next(iter(store.approvals.values()))
    assert appr["status"] == "approved"
    assert appr["decided_by"] == "decider_fast_path"
    assert appr["action"]["triage"]["verdict"] == "fast_allow"
    receipts = [a for a in store.artifacts if a["kind"] == "action_receipt"]
    assert receipts, "fast-allow 应真实执行并产回执"


def test_high_risk_disables_session_grant(fake_sup):
    store = fake_sup

    class GrantStore(FakeStore):
        def find_active_grant(self, thread_id, tool):
            raise AssertionError("高风险不应查询会话授权")

    monkeypatch_store = GrantStore()
    sup.STORE = monkeypatch_store
    try:
        out = sup._try_session_grant_execute(
            {"id": "r1", "thread_id": "t1"},
            {"step_id": "act", "targets": [{"tool": "send_feishu_card"}],
             "risk_grade": {"level": "high"}},
            "appr-1")
    finally:
        sup.STORE = store
    assert out is None


# ---------------------------------------------------------------- dry-run 预览

def test_dry_run_preview_non_browser_zero_side_effect(fake_sup):
    store = fake_sup
    tickets_before = _tickets_count()
    run = store.create_run("run-dry2", "建工单", context={"dry_run": True})
    plan = Plan(goal="x", steps=[PlanStep(
        step_id="act", agent_role="Supervisor",
        allowed_tools=["orders.create_anomaly_ticket"],
        side_effect=SideEffect.commit, approval_required=True)])
    ctx = sup._Ctx(run, plan, {})
    res = ctx.call_tool("act", "orders.create_anomaly_ticket",
                        {"order_id": 7, "anomaly_type": "超时未发货"},
                        approved=True)
    assert res.ok and res.value["executed"] is False
    assert res.value["impact_scope"] and res.value["rollback"]
    assert "orders.create_anomaly_ticket" in res.value["action_description"]
    assert res.value["risk_grade"]["level"] == "med"
    assert _tickets_count() == tickets_before
    assert store.tool_execs == {}
    assert any(a["kind"] == "dry_run_preview" for a in store.artifacts)
    assert _decider_events(store)


def test_dry_run_preview_browser_fields(fake_driver):
    bt.browser_open_page(PAGE)
    out = bt.browser_click("e0", dry_run=True)
    assert out["executed"] is False
    assert out["impact_scope"] and out["rollback"]
    assert out["evidence_before"]["frame_seq"] >= 1
    assert out["evidence_before"]["sha256"]


def test_write_preview_hides_fill_value():
    preview = sup.build_write_preview(
        "browser.fill", {"ref": "e1", "value": "secret-note"})
    assert "secret-note" not in str(preview)
    assert "值长度" in preview["args_summary"]


# ---------------------------------------------------------------- 浏览器帧环/中断

def test_browser_loop_frames_chain(fake_driver):
    out = bt.browser_loop(steps=[
        {"action": "browser.open_page", "url": PAGE},
        {"action": "browser.click", "ref": "e0"},
        {"action": "browser.fill", "ref": "e1", "value": "已发货"},
    ])
    assert out["status"] == "ok" and out["step_count"] == 3
    frames = out["frames"]
    seqs = [f["frame_seq"] for f in frames]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    for prev, cur in zip(frames, frames[1:]):
        assert cur["prev_sha256"] == prev["sha256"]
    for f in frames:
        raw = Path(f["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == f["sha256"]
    assert ("click", "e0") in fake_driver.actions
    assert ("fill", "e1", "已发货") in fake_driver.actions


def test_browser_loop_interrupt_stops_later_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.setenv("BROWSER_EVIDENCE_DIR", str(tmp_path / "ev"))

    class InterruptDriver(bt.FakeDriver):
        def click(self, ref):
            out = super().click(ref)
            bt.request_interrupt("default")  # 动作后用户按 Esc
            return out

    drv = InterruptDriver(PAGES)
    bt.set_driver_factory(lambda: drv)
    bt.clear_interrupt("default")
    bt.close_session("default")
    try:
        out = bt.browser_loop(steps=[
            {"action": "browser.open_page", "url": PAGE},
            {"action": "browser.click", "ref": "e0"},
            {"action": "browser.fill", "ref": "e1", "value": "x"},
        ])
        assert out["stopped_reason"].startswith("interrupted")
        assert ("click", "e0") in drv.actions
        assert not any(a[0] == "fill" for a in drv.actions), \
            "中断后迟到步不得触发写"
    finally:
        bt.set_driver_factory(None)
        bt.close_session("default")
        bt.clear_interrupt("default")


def test_browser_interrupt_before_action_no_write(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.setenv("BROWSER_EVIDENCE_DIR", str(tmp_path / "ev"))

    class ScreenshotInterruptDriver(bt.FakeDriver):
        def __init__(self, pages):
            super().__init__(pages)
            self.shots = 0

        def screenshot(self):
            self.shots += 1
            if self.shots == 3:  # click 的 before 帧期间中断到达
                bt.request_interrupt("default")
            return super().screenshot()

    drv = ScreenshotInterruptDriver(PAGES)
    bt.set_driver_factory(lambda: drv)
    bt.clear_interrupt("default")
    bt.close_session("default")
    try:
        bt.browser_open_page(PAGE)  # 2 次截图
        with pytest.raises(bt.BrowserBlocked):
            bt.browser_click("e0")
        assert ("click", "e0") not in drv.actions
    finally:
        bt.set_driver_factory(None)
        bt.close_session("default")
        bt.clear_interrupt("default")


def test_supervisor_cancel_interrupts_browser(fake_sup, fake_driver):
    store = fake_sup
    bt.browser_open_page(PAGE)
    # 唯一 run_id：取消令牌注册表为进程级全局，与其它取消用例同 id
    # 会串扰（已取消令牌被 ensure_run_token 复用）；teardown 注销兜底
    run = store.create_run("run-cancel-browser", "操作页面", context={})
    plan = Plan(goal="x", steps=[PlanStep(
        step_id="look", agent_role="Supervisor",
        allowed_tools=["browser.snapshot"])])
    ctx = sup._Ctx(run, plan, {})
    try:
        res = ctx.call_tool("look", "browser.snapshot", {})
        assert res.ok
        progress = [e for e in store.events if e["type"] == "tool.progress"]
        assert progress and progress[-1]["payload"]["frames"]
        assert progress[-1]["payload"]["frames"][0]["frame_seq"] >= 1
        # 取消注入点固定：显式 cancel 后，后续工具调用按既有契约
        # 抛 _CancelRequested（execute_run 多处以此收场），浏览器
        # 会话经 on_cancel 回调中断，写动作不得发生
        ctx.cancel_token.cancel("user_stop")
        with pytest.raises(sup._CancelRequested):
            ctx.call_tool("look", "browser.snapshot", {})
        with pytest.raises(bt.BrowserBlocked):
            bt.browser_click("e0")
        assert ("click", "e0") not in fake_driver.actions
    finally:
        from app import agent_cancel
        agent_cancel.unregister_run("run-cancel-browser")


def test_browser_loop_gateway_approval(fake_driver, client):
    from app.tools_robust import execute_tool
    bt.browser_open_page(PAGE)
    denied = execute_tool(
        "browser.loop", agent="Supervisor",
        steps=[{"action": "browser.click", "ref": "e0"}])
    assert denied.ok is False and "approval_required" in denied.error
    ok = execute_tool(
        "browser.loop", agent="Supervisor", approved=True,
        steps=[{"action": "browser.click", "ref": "e0"}])
    assert ok.ok and ok.value["frames"]


# ---------------------------------------------------------------- MCP

def test_mcp_list_annotations_and_commit_toggle(monkeypatch):
    from app.connectors import mcp_server
    tools = {t["name"]: t for t in mcp_server.list_mcp_tools()}
    click = tools["browser.click"]
    assert click["annotations"]["side_effect"] == "commit"
    assert click["annotations"]["approval_required"] is True
    assert "approval" in click["annotations"]["safety_gate"]
    assert tools["browser.snapshot"]["annotations"]["readOnlyHint"] is True
    assert tools["send_feishu_card"]["annotations"]["destructiveHint"] is True
    monkeypatch.setenv("MCP_EXPOSE_COMMIT_TOOLS", "0")
    names = {t["name"] for t in mcp_server.list_mcp_tools()}
    assert "browser.click" not in names
    assert "browser.snapshot" in names


def test_mcp_commit_without_run_refused(fake_driver):
    from app.connectors import mcp_server
    bt.browser_open_page(PAGE)
    out = mcp_server.call_mcp_tool("browser.click", {"ref": "e0"})
    assert out["ok"] is False and out["executed"] is False
    assert out["status"] == "run_required"
    assert out["preview"]["rollback"]
    assert ("click", "e0") not in fake_driver.actions


def test_mcp_commit_pending_approval_then_execute(client, fake_driver):
    from app import agent_run_store as store
    from app.agent_dto import CreateTaskRequest
    from app.connectors import mcp_server
    bt.browser_open_page(PAGE)
    _task_id, run_id = store.create_task_run(
        "alice", CreateTaskRequest(instruction="MCP 浏览器操作"))
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    out = mcp_server.call_mcp_tool("browser.click", {"ref": "e0"},
                                   run_id=run_id)
    assert out["ok"] is True and out["executed"] is False
    assert out["status"] == "pending_approval"
    assert ("click", "e0") not in fake_driver.actions, \
        "MCP 写调用不得直接执行"
    approval = store.get_approval(out["approval_id"])
    assert approval["status"] == "pending"
    executed = mcp_server.execute_mcp_approved(out["approval_id"],
                                               actor="alice")
    assert executed["ok"] is True, executed
    assert ("click", "e0") in fake_driver.actions


def test_mcp_read_tool_executes_directly(client, fake_driver):
    from app.connectors import mcp_server
    bt.browser_open_page(PAGE)
    out = mcp_server.call_mcp_tool("browser.snapshot", {})
    assert out["ok"] is True and out["executed"] is True
    assert out["value"]["snapshot"]["elements"]


def test_mcp_jsonrpc_surface(fake_driver):
    from app.connectors import mcp_server
    bt.browser_open_page(PAGE)
    init = mcp_server.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "commercepilot"
    listed = mcp_server.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert any(t["name"] == "browser.loop"
               for t in listed["result"]["tools"])
    call = mcp_server.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "browser.click", "arguments": {"ref": "e0"}}})
    assert call["result"]["isError"] is True
    assert call["result"]["structuredContent"]["status"] == "run_required"
    assert ("click", "e0") not in fake_driver.actions


# ---------------------------------------------------------------- LoopEngine decider

def _loop_tools():
    from app.agents.loop_engine import LoopTool, ToolOutcome, make_evidence

    def _mk(name, kind):
        def fn(state, **kw):
            ev = make_evidence(state.next_ev_seq(), kind, f"{name} 证据",
                               name, tool=name)
            return ToolOutcome(ok=True, evidence=[ev], summary=f"{name} ok")
        return fn

    return [
        LoopTool("tool.alpha", "甲工具", ("product",), _mk("tool.alpha", "product")),
        LoopTool("tool.beta", "乙工具", ("price",), _mk("tool.beta", "price")),
    ]


class _TwoCallPlanner:
    mode = "rule"

    def __init__(self):
        self.rounds = 0

    def cost_cny(self):
        return 0.0

    def plan(self, state, reflection):
        from app.agents.loop_engine import PlanAction
        self.rounds += 1
        if self.rounds == 1:
            return PlanAction(finish=False,
                              tool_calls=[("tool.alpha", {}),
                                          ("tool.beta", {})],
                              rationale="双候选取证")
        return PlanAction(finish=True, rationale="完成")


def _conclude_ok(state):
    claims = [{"text": "结论", "evidence_ids": [state.evidence[0]["id"]]}] \
        if state.evidence else []
    return ({"verdict": "ok", "claims": claims},
            {"passed": True, "reasons": []}, "completed")


def test_loop_decider_routing_and_events(fake_decider, client):
    fake_decider({"tool_route": "tool.beta", "risk": 0,
                  "step_done": 0.9})
    from app.agents.loop_engine import (
        LoopConfig, LoopState, make_reflect_fn, run_loop_core)
    tools = _loop_tools()
    reflect = make_reflect_fn({"product", "price"}, tools)
    state = LoopState("loop-test-route", "custom", "测试问题", {})
    state.mode = "rule"
    run_loop_core(state, tools, _TwoCallPlanner(), reflect, _conclude_ok,
                  LoopConfig(max_steps=3))
    rounds = state.rounds
    assert rounds[0]["plan"]["tool_calls"][0] == "tool.beta", \
        "decider 路由应把选中的工具排到首位"
    dec_events = [e for e in state.chain_events
                  if e["type"] == "decider.decision"]
    assert dec_events
    assert any(e["payload"]["model_role"] == "decider" for e in dec_events)
    refl = [e for e in state.chain_events
            if e["type"] == "reflection.round"
            and e["payload"].get("decider_step_done")]
    assert refl and refl[-1]["payload"]["decider_step_done"]["probability"] == 0.9


def test_loop_decider_blocks_high_risk_commit(fake_decider, client):
    fake_decider({"risk": 4})
    from app.agents.loop_engine import (
        LoopConfig, LoopState, LoopTool, ToolOutcome, make_reflect_fn,
        run_loop_core)
    calls = []

    def _danger(state, **kw):
        calls.append(1)
        return ToolOutcome(ok=True, summary="不应执行")

    tools = [LoopTool("tool.danger", "危险写工具", ("product",), _danger,
                      side_effect="commit", risk_level="high")]

    class _Planner:
        mode = "rule"

        def cost_cny(self):
            return 0.0

        def plan(self, state, reflection):
            from app.agents.loop_engine import PlanAction
            if state.steps == 0:
                return PlanAction(finish=False,
                                  tool_calls=[("tool.danger", {})],
                                  rationale="尝试危险工具")
            return PlanAction(finish=True, rationale="结束")

    state = LoopState("loop-test-block", "custom", "危险测试", {})
    state.mode = "rule"
    run_loop_core(state, tools, _Planner(),
                  make_reflect_fn({"product"}, tools), _conclude_ok,
                  LoopConfig(max_steps=2))
    assert calls == [], "decider 高风险拦截后工具不得执行"
    failed = [e for e in state.chain_events if e["type"] == "tool.failed"
              and e["payload"].get("error") == "decider_blocked_high_risk"]
    assert failed
