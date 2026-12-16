"""Freefall 集成线测试：浏览器工具/两级模型/dry-run 零副作用。

真实浏览器路径：本机无 Playwright 驱动时标 needs_config 跳过并注明；
逻辑层（白名单/预览/证据/审批门/dry-run）用 FakeDriver 全覆盖。
"""
import hashlib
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


# ---------------------------------------------------------------- 白名单/就绪

def test_allowlist_exact_and_subdomain(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    assert bt.validate_url(PAGE) == PAGE
    assert bt.validate_url("https://example.com/x")


def test_allowlist_blocks_outside_and_bad_scheme(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    with pytest.raises(bt.BrowserBlocked):
        bt.validate_url("https://evil.com/orders")
    with pytest.raises(bt.BrowserBlocked):
        bt.validate_url("javascript:alert(1)")
    with pytest.raises(bt.BrowserBlocked):
        bt.validate_url("https://example.com.evil.com/")


def test_needs_config_when_allowlist_missing(monkeypatch):
    monkeypatch.delenv("BROWSER_ALLOWLIST_DOMAINS", raising=False)
    with pytest.raises(bt.NeedsConfig):
        bt.validate_url(PAGE)
    st = config.browser_status()
    assert st["configured"] is False
    assert any("BROWSER_ALLOWLIST_DOMAINS" in m for m in st["missing"])


def test_needs_config_without_driver_or_session(monkeypatch):
    monkeypatch.setenv("BROWSER_ALLOWLIST_DOMAINS", "example.com")
    monkeypatch.delenv("BROWSER_SESSION_STATE_PATH", raising=False)
    monkeypatch.delenv("BROWSER_COOKIE_FILE", raising=False)
    bt.set_driver_factory(None)
    with pytest.raises(bt.NeedsConfig):
        bt.browser_open_page(PAGE)


def test_real_browser_path_needs_config_skip():
    # 真实 Playwright 路径：驱动未装时跳过（needs_config 已由上例证明）
    pytest.importorskip("playwright",
                        reason="needs_config: 本机未装 Playwright，真实浏览器路径跳过")


# ---------------------------------------------------------------- 动作与证据

def test_open_snapshot_click_fill_with_evidence(fake_driver):
    out = bt.browser_open_page(PAGE, run_id="r1", tool_call_id="tc1")
    assert out["executed"] is True and out["result"]["title"] == "订单管理"
    ev = out["evidence"][-1]
    assert ev["run_id"] == "r1" and ev["tool_call_id"] == "tc1"
    raw = Path(ev["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == ev["sha256"]

    snap = bt.browser_snapshot()
    assert [e["ref"] for e in snap["snapshot"]["elements"]] == ["e0", "e1"]

    out = bt.browser_click("e0")
    assert out["result"]["clicked"] == "e0"
    out = bt.browser_fill("e1", "已发货")
    assert out["result"]["filled"] == "e1"
    assert ("click", "e0") in fake_driver.actions
    assert ("fill", "e1", "已发货") in fake_driver.actions


def test_click_dry_run_preview_zero_side_effect(fake_driver):
    bt.browser_open_page(PAGE)
    before = list(fake_driver.actions)
    out = bt.browser_click("e0", dry_run=True)
    assert out["dry_run"] is True and out["executed"] is False
    assert out["plan"] and "发货" in out["expected_effect"]
    assert fake_driver.actions == before  # 驱动零动作


def test_fill_preview_hides_value(fake_driver):
    bt.browser_open_page(PAGE)
    out = bt.browser_fill("e1", "secret-note", dry_run=True)
    assert out["executed"] is False
    assert "secret-note" not in str(out)


def test_preview_tool_and_unknown_ref(fake_driver):
    bt.browser_open_page(PAGE)
    out = bt.browser_preview("browser.click", ref="e0")
    assert out["executed"] is False
    with pytest.raises(bt.BrowserBlocked):
        bt.browser_click("e99")


def test_interrupt_blocks_actions(fake_driver):
    bt.request_interrupt("default")
    with pytest.raises(bt.BrowserBlocked):
        bt.browser_open_page(PAGE)


# ---------------------------------------------------------------- 网关与注册

def test_gateway_approval_gate(fake_driver, client):
    from app.tools_robust import execute_tool
    bt.browser_open_page(PAGE)
    denied = execute_tool("browser.click", agent="Supervisor", ref="e0")
    assert denied.ok is False and "approval_required" in denied.error
    assert ("click", "e0") not in fake_driver.actions
    ok = execute_tool("browser.click", agent="Supervisor", ref="e0",
                      approved=True)
    assert ok.ok is True
    assert ok.deduped is False  # 批准后必须真实执行，不得被跨运行去重吞掉
    assert ("click", "e0") in fake_driver.actions


def test_gateway_permission_scope(fake_driver, client):
    from app.tools_robust import execute_tool
    res = execute_tool("browser.snapshot", agent="Brand")
    assert res.ok is False and "permission_denied" in res.error


def test_registry_specs_and_mcp_descriptors():
    specs = {s.name: s for s in bt.build_browser_tool_specs()}
    assert specs["browser.open_page"].side_effect == "read"
    assert specs["browser.snapshot"].side_effect == "read"
    assert specs["browser.preview"].side_effect == "read"
    assert specs["browser.click"].side_effect == "commit"
    assert specs["browser.click"].approval_required is True
    assert specs["browser.fill"].side_effect == "commit"
    desc = {d["name"]: d for d in bt.BROWSER_MCP_DESCRIPTORS}
    assert set(desc) == set(specs)
    assert desc["browser.click"]["annotations"]["safety_gate"] == \
        "allowlist+approval+dry_run"


def test_model_visible_with_needs_config_note(monkeypatch):
    monkeypatch.delenv("BROWSER_ALLOWLIST_DOMAINS", raising=False)
    from app.agents.tools_registry import build_openai_tool_schemas
    schemas = {s["function"]["name"]: s["function"]
               for s in build_openai_tool_schemas("Supervisor")}
    assert "browser.click" in schemas
    assert "needs_config" in schemas["browser.click"]["description"]


# ---------------------------------------------------------------- 两级模型

def test_two_tier_fallback_honest(monkeypatch):
    monkeypatch.delenv("DECIDER_MODEL", raising=False)
    monkeypatch.delenv("PLANNER_MODEL", raising=False)
    st = config.two_tier_status()
    assert st["two_tier"] is False
    assert st["mode"] == "single_model_fallback"
    assert st["decider_model"] == st["planner_model"]


def test_two_tier_configured(monkeypatch):
    monkeypatch.setenv("PLANNER_MODEL", "big-model")
    monkeypatch.setenv("DECIDER_MODEL", "fast-model")
    st = config.two_tier_status()
    assert st["two_tier"] is True and st["mode"] == "two_tier"
    assert st["planner_model"] == "big-model"
    assert st["decider_model"] == "fast-model"
    planner = sup._role_client("planner")
    decider = sup._role_client("decider")
    assert planner.config.model == "big-model"
    assert decider.config.model == "fast-model"
    assert decider.usage["model_role"] == "decider"


def test_decider_pick_fallback_order(monkeypatch):
    monkeypatch.delenv("DECIDER_MODEL", raising=False)
    step = PlanStep(step_id="s", agent_role="Analyst")
    assert sup._decider_pick({}, step, ["a", "b"], ctx=None) == "a"


# ---------------------------------------------------------------- dry-run 零副作用

class _FakeStore:
    """与 test_agent_loops 同契约的内存底座替身（精简版）。"""

    def __init__(self):
        self.runs, self.events, self.evidence = {}, [], []
        self.artifacts, self.approvals, self.checkpoints = [], {}, {}
        self.tool_execs, self.budget_used = {}, {}
        self._seq = 0

    def _n(self):
        self._seq += 1
        return self._seq

    def create_run(self, run_id, instruction, context=None):
        run = {"id": run_id, "run_id": run_id, "instruction": instruction,
               "status": "queued", "version": 1, "context": context or {},
               "constraints": {}, "plan": None,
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
                "step_id": step_id, "status": "pending"}
        self.approvals[appr["id"]] = appr
        return appr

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


class _FakeEvents:
    def __init__(self, store):
        self.store = store

    def emit(self, run_id, type, payload, step_id=None, agent_role=None,
             attempt_id=""):
        ev = {"run_id": run_id, "type": type, "payload": payload}
        self.store.events.append(ev)
        return ev


@pytest.fixture()
def fake_sup(client, monkeypatch):
    store = _FakeStore()
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", _FakeEvents(store))
    # 迟到结果守卫经 agent_controls.store 读运行状态，须同注入假底座
    from app import agent_controls
    monkeypatch.setattr(agent_controls, "store", store)
    return store


def _tickets_count():
    from app import db
    c = db.conn()
    n = c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    c.close()
    return n


def test_dry_run_run_zero_side_effects(fake_sup, fake_driver):
    store = fake_sup
    bt.browser_open_page(PAGE)
    actions_before = list(fake_driver.actions)
    tickets_before = _tickets_count()

    store.create_run("run-dry", "打开订单页并点击发货",
                     context={"dry_run": True})
    plan = Plan(goal="dry", scope={"loop": "generic"}, steps=[
        PlanStep(step_id="gather", agent_role="Analyst",
                 # 双来源取证：监督器 Critic 独立来源硬门（≥2）下，
                 # 单 snapshot 来源会拦截待批 commit 的预览/审批流转
                 allowed_tools=["browser.snapshot", "list_data_sources"],
                 expected_output="页面快照"),
        PlanStep(step_id="act", agent_role="Supervisor", depends_on=["gather"],
                 allowed_tools=["browser.click"], side_effect=SideEffect.commit,
                 approval_required=True, expected_output="点击回执"),
        PlanStep(step_id="conclude", agent_role="Critic", depends_on=["act"],
                 expected_output="结论"),
    ])
    store.set_plan("run-dry", plan.model_dump(mode="json"), expected_version=1)
    sup.execute_run("run-dry")

    run = store.get_run("run-dry")
    assert run["status"] == "completed", run
    # 零副作用证据：无审批、无 tool_executions、工单计数不变、驱动无 click
    assert store.approvals == {}
    assert store.tool_execs == {}
    assert _tickets_count() == tickets_before
    assert fake_driver.actions == actions_before
    previews = [a for a in store.artifacts if a["kind"] == "dry_run_preview"]
    assert previews and previews[0]["content"]["executed"] is False
    # 截图证据已落 evidence 且关联 tool_call
    shot = [e for e in store.evidence if e.get("domain") == "browser"]
    assert shot and shot[0]["payload"]["tool_call_id"]


def test_ctx_call_tool_dry_run_commit_guard(fake_sup, fake_driver):
    store = fake_sup
    bt.browser_open_page(PAGE)
    run = store.create_run("run-ctx", "x", context={"dry_run": True})
    plan = Plan(goal="x", steps=[
        PlanStep(step_id="act", agent_role="Supervisor",
                 allowed_tools=["browser.click"],
                 side_effect=SideEffect.commit, approval_required=True)])
    ctx = sup._Ctx(run, plan, {})
    assert ctx.dry_run is True
    res = ctx.call_tool("act", "browser.click", {"ref": "e0"}, approved=True)
    assert res.ok is True and res.value["executed"] is False
    assert ("click", "e0") not in fake_driver.actions
    assert store.tool_execs == {}
    assert any(a["kind"] == "dry_run_preview" for a in store.artifacts)


def test_non_dry_run_commit_still_needs_approval(fake_sup, fake_driver):
    store = fake_sup
    bt.browser_open_page(PAGE)
    store.create_run("run-live", "打开订单页并点击发货", context={})
    plan = Plan(goal="live", scope={"loop": "generic"}, steps=[
        PlanStep(step_id="gather", agent_role="Analyst",
                 # 双来源取证（同 dry-run 用例口径：Critic 独立来源硬门 ≥2）
                 allowed_tools=["list_data_sources", "browser.snapshot"],
                 expected_output="证据"),
        PlanStep(step_id="act", agent_role="Supervisor", depends_on=["gather"],
                 allowed_tools=["browser.click"], side_effect=SideEffect.commit,
                 approval_required=True, expected_output="点击回执"),
    ])
    store.set_plan("run-live", plan.model_dump(mode="json"), expected_version=1)
    sup.execute_run("run-live")
    run = store.get_run("run-live")
    assert run["status"] == "waiting_approval", run
    assert len(store.approvals) == 1
    assert ("click", "e0") not in fake_driver.actions
