"""批 3b 后端契约测试：D10 触发源登记 enforcement + D13 客服 interrupt 演进位。

口径：kernel-workflow-design §1.6 契约 1（未登记来源不许建 Run）、
§2.3 链 3 与差异清单 D13（双形态并存、只落演进位、auto_send 写死关）。
复用 test_agent_runs_core 的 client/no_dispatch 夹具口径（同目录 conftest
若无则本地自建最小夹具，与既有文件的建 app 方式一致时优先 import）。
"""
import pytest


# ---------------------------------------------------------------- D13 契约
def test_support_interrupt_contract_shape():
    from app.agents.support_interrupt import support_approval_contract

    c = support_approval_contract()
    assert c["chain"] == "support"
    # 双形态并存：现行 queue、目标 interrupt，不切换现行行为。
    assert c["approval_mode_current"] == "queue"
    assert c["approval_mode_target"] == "interrupt"
    intr = c["interrupt"]
    assert intr["pause_state"] == "waiting_approval"
    assert intr["checkpoint_kind"] == "waiting_approval"
    assert intr["resume_via"] == "run_id"
    assert intr["decision_record"] == "approvals"
    assert intr["decisions"] == ["approve", "edit", "reject"]
    # U4 未定：自动发送不许开放，发布仍为人工 writer。
    assert c["auto_send"] is False
    assert c["publish_writer"] == "manual_copy_send"


def test_support_draft_carries_approval_contract():
    from app.services.support import generate_draft

    out = generate_draft("快递三天没到，怎么回事？", "order_status")
    contract = out.get("approval_contract")
    assert contract is not None
    assert contract["approval_mode_target"] == "interrupt"
    assert contract["auto_send"] is False
    assert out["draft"]  # 草稿本体不受契约附加影响


# ---------------------------------------------------------------- D10 登记表
def test_trigger_source_registry_matches_kernel_contract():
    from app.agent_dto import TRIGGER_SOURCES

    assert set(TRIGGER_SOURCES) == {
        "page", "schedule", "api", "ask_agent", "loop_internal"}


def test_create_task_request_defaults_unregistered():
    from app.agent_dto import CreateTaskRequest

    req = CreateTaskRequest(instruction="x")
    assert req.trigger_source is None  # 未登记态由入口 enforcement 拦下


def test_router_rejects_unregistered_trigger_source():
    from app.agent_dto import CreateTaskRequest
    from app.agent_runs_router import _trigger_source_error

    assert _trigger_source_error(CreateTaskRequest(instruction="x")) is not None
    bad = CreateTaskRequest(instruction="x", trigger_source="carrier_pigeon")
    assert _trigger_source_error(bad) is not None
    for ok in ("page", "schedule", "api", "ask_agent", "loop_internal"):
        req = CreateTaskRequest(instruction="x", trigger_source=ok)
        assert _trigger_source_error(req) is None, ok


def test_store_persists_trigger_source():
    """落盘口径：trigger_source 进 config_snapshot，快照可读回。"""
    from app.agent_dto import CreateTaskRequest
    from app import agent_run_store as store

    _task_id, run_id = store.create_task_run(
        "batch3b-owner",
        CreateTaskRequest(instruction="批3b触发源落盘校验",
                          trigger_source="loop_internal"))
    run = store.get_run(run_id)
    assert run is not None
    assert (run.get("config_snapshot") or {}).get("trigger_source") == "loop_internal"
