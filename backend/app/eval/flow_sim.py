"""流程级仿真运行器（批 7 D14，Fin Simulations 借鉴 3）。

与黄金集「单题输入→输出判分」不同，本模块驱动**真实 Run 状态机**
（agent_run_store 的 create_task_run/transition/reserve/settle/
checkpoint/approvals 全部走真实现），只替换外部副作用层：

- 草稿生成：走 services.support.generate_draft 真实回落路径，
  executor 由用例注入（None=模板稿；抛错 executor=验证失败回落）；
- 审批人：ScriptedApprover 按用例脚本给 approve/edit/reject 决策，
  决策只落 agent_approvals 记录（store.update_approval），不触发
  真实 writer；
- writer：MockWriter 只记账（ledger 列表），external_calls 恒为 0——
  它没有任何真实发送通道，断言「库外调用计数为 0」即守住零副作用。

D13 契约守恒：客服草稿的 approval_contract 由 generate_draft 既有
路径附带，仿真只读校验 auto_send is False，不改契约。

用例集在 flow_cases/*.json（客服链样板五组场景），运行入口
run_flow_case(case) / run_flow_suite(name)；pytest 落点
backend/tests/test_flow_sim_support.py。仿真只许在独立测试库运行
（conftest 的 tmp DB / CP_TEST schema），不碰业务库。
"""
from __future__ import annotations

import json
from pathlib import Path

CASES_DIR = Path(__file__).resolve().parent / "flow_cases"


# ---------------------------------------------------------------- 替身
class MockWriter:
    """发布 writer 替身：只记账不真写（无任何外部通道）。

    ledger 记录每次「将要发布」的动作；external_calls 是库外调用
    计数——本类没有任何真实发送实现，故恒为 0，用例断言之。
    """

    def __init__(self):
        self.ledger: list[dict] = []
        self.external_calls: int = 0

    def publish(self, run_id: str, artifact_id: str, content: dict) -> dict:
        entry = {"run_id": run_id, "artifact_id": artifact_id,
                 "content": content, "simulated": True}
        self.ledger.append(entry)
        return {"status": "simulated_published", "entry": entry}


class ScriptedApprover:
    """模拟审批人：按脚本决策（approve/edit/reject），决策落 approvals。"""

    def __init__(self, decision: str, edited_text: str = "",
                 reason: str = ""):
        if decision not in ("approve", "edit", "reject"):
            raise ValueError(f"未知审批决策: {decision}")
        self.decision = decision
        self.edited_text = edited_text
        self.reason = reason
        self.decisions_made: list[dict] = []

    def decide(self, store, approval: dict, artifact: dict) -> dict:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        if self.decision == "approve":
            updated = store.update_approval(
                approval["id"], status="approved",
                decided_by="flow_sim_approver", decided_at=now)
        elif self.decision == "reject":
            # 注：拒绝原因不入 approvals 表（_APPROVAL_FIELDS 无 reason
            # 列），脚本原因只留在本替身的 decisions_made 记录里。
            updated = store.update_approval(
                approval["id"], status="rejected",
                decided_by="flow_sim_approver", decided_at=now)
        else:  # edit：改稿后批准（产物修订走 store 真实现）
            store.revise_artifact(
                artifact["id"],
                {**artifact["content"], "draft": self.edited_text,
                 "edited_by_approver": True})
            updated = store.update_approval(
                approval["id"], status="approved",
                decided_by="flow_sim_approver", decided_at=now)
        self.decisions_made.append(
            {"approval_id": approval["id"], "decision": self.decision})
        return updated


class _FailingExecutor:
    """草稿执行器替身：generate_draft 必抛错，验证模板回落档。"""

    name = "flow_sim_failing_executor"

    def generate_draft(self, text, category=None, policy_ids=None):
        raise RuntimeError("flow_sim: 模拟草稿执行器故障")


# ---------------------------------------------------------------- 用例
def load_flow_cases(suite: str = "support_chain") -> list[dict]:
    path = CASES_DIR / f"{suite}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["cases"]


def run_flow_case(case: dict, *, owner_id: str = "flow_sim") -> dict:
    """跑一条客服链仿真用例，返回可断言的结果摘要。

    场景字段（flow_cases/support_chain.json）：
    decision approve/edit/reject、executor_ok（False=草稿执行器故障
    回落模板）、cancel_at（during_approval）、resume（checkpoint
    恢复续跑）、fallback（none/retry/partial/handoff 三档回落验证）。
    """
    from .. import agent_checkpoint, agent_run_store as store
    from ..agent_dto import BudgetSpec, CreateTaskRequest
    from ..services.support import classify, generate_draft

    writer = MockWriter()
    trace: list[str] = []

    req = CreateTaskRequest(
        instruction=case.get("instruction", "处理一条客服咨询"),
        budget=BudgetSpec(max_credits=12.0, max_steps=12,
                          max_tool_calls=40))
    _task_id, run_id = store.create_task_run(owner_id, req)
    trace.append("run_created")
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    assert store.reserve_budget(run_id, credits=1.0, steps=1,
                                tool_calls=1)
    trace.append("running")

    # --- 草稿生成（真回落路径；执行器由用例注入）+ 失败回落三档
    fallback = case.get("fallback", "none")
    fallback_tier = ""
    executor = None if case.get("executor_ok", True) else _FailingExecutor()
    ticket_text = case.get("ticket_text", "我的订单什么时候发货？")
    # 分类走真实 classify（category 必须是 RULES 键，不能传中文标签）
    category = classify(ticket_text)[0]
    draft_result = generate_draft(ticket_text, category, executor=executor)
    if fallback == "retry":
        # 一档：同路重试——首轮执行器故障回落后再次生成成功
        draft_result = generate_draft(ticket_text, category, executor=None)
        fallback_tier = "retry"
    elif fallback == "partial":
        fallback_tier = "partial"  # 二档：模板稿即降级产出（明示来源）
    elif fallback == "handoff":
        fallback_tier = "handoff"  # 三档：转人工收尾（下方直接终结）
    trace.append(f"draft:{draft_result.get('draft_source')}")

    contract = draft_result.get("approval_contract") or {}
    # D13 守恒校验：仿真只读契约，auto_send 必须为 False
    assert contract.get("auto_send") is False, "D13 契约被破坏：auto_send"

    artifact = store.create_artifact(
        run_id, "support_draft",
        {"draft": draft_result.get("draft", ""),
         "draft_source": draft_result.get("draft_source", ""),
         "approval_contract": contract})
    trace.append("artifact_created")

    # --- checkpoint：草稿完成点（恢复续跑场景的凭据）
    agent_checkpoint.save_run_checkpoint(
        run_id, "waiting_approval",
        {"completed_step_ids": ["draft"],
         "step_outputs": {"draft": {"artifact_id": artifact["id"]}}})
    trace.append("checkpoint_saved")

    if fallback == "handoff":
        store.transition(run_id, "failed", stop_reason="handoff_to_human")
        store.settle_budget(run_id, credits_actual=0.5)
        return _summary(case, run_id, store, writer, trace,
                        outcome="handoff", fallback_tier=fallback_tier,
                        draft_result=draft_result)

    # --- 审批门（interrupt 形态的暂停点：waiting_approval）
    store.transition(run_id, "waiting_approval")
    trace.append("waiting_approval")
    approval = store.create_approval(
        run_id, "publish", artifact["id"],
        {"type": "support_publish", "tool": "support.publish_reply",
         "side_effect": "commit"}, risk_level="medium")
    trace.append("approval_created")

    # --- 取消中途场景：审批待决时取消，writer 永不触发
    if case.get("cancel_at") == "during_approval":
        store.set_cancel_requested(run_id, True)
        store.transition(run_id, "cancelling")
        store.transition(run_id, "cancelled",
                         result_quality="not_applicable")
        store.settle_budget(run_id, credits_actual=0.5)
        trace.append("cancelled")
        return _summary(case, run_id, store, writer, trace,
                        outcome="cancelled", fallback_tier=fallback_tier,
                        draft_result=draft_result)

    # --- checkpoint 恢复续跑场景：凭内核 checkpoint 判定恢复点后继续
    resumed_from = ""
    if case.get("resume"):
        point = agent_checkpoint.restore_point(run_id)
        assert point is not None, "checkpoint 恢复点不可用"
        assert "draft" in (point.get("completed_step_ids") or []), \
            "恢复点未包含已完成 draft 步"
        resumed_from = point.get("checkpoint_id") or ""
        trace.append("resumed_from_checkpoint")

    # --- 审批人脚本决策（三分支）
    approver = ScriptedApprover(
        case.get("decision", "approve"),
        edited_text=case.get("edited_text", ""),
        reason=case.get("reject_reason", ""))
    approver.decide(store, approval, store.get_artifact(artifact["id"]))
    trace.append(f"decision:{approver.decision}")
    store.transition(run_id, "running")

    if approver.decision == "reject":
        store.transition(run_id, "completed",
                         result_quality="not_applicable",
                         stop_reason="approval_rejected")
        store.settle_budget(run_id, credits_actual=0.5)
        return _summary(case, run_id, store, writer, trace,
                        outcome="rejected", fallback_tier=fallback_tier,
                        draft_result=draft_result,
                        resumed_from=resumed_from)

    # --- 发布：只许经 MockWriter 记账（零真实副作用）
    final_artifact = store.get_artifact(artifact["id"])
    writer.publish(run_id, artifact["id"],
                   final_artifact["content"])
    trace.append("writer_ledgered")
    store.transition(run_id, "completed", result_quality="partial")
    store.settle_budget(run_id, credits_actual=1.0)
    return _summary(case, run_id, store, writer, trace,
                    outcome="published", fallback_tier=fallback_tier,
                    draft_result=draft_result, resumed_from=resumed_from)


def _summary(case, run_id, store, writer, trace, *, outcome,
             fallback_tier="", draft_result=None, resumed_from=""):
    run = store.get_run(run_id) or {}
    return {
        "case": case.get("name", ""),
        "run_id": run_id,
        "outcome": outcome,
        "run_status": run.get("run_status"),
        "trace": trace,
        "fallback_tier": fallback_tier,
        "draft_source": (draft_result or {}).get("draft_source", ""),
        "resumed_from_checkpoint": resumed_from,
        "writer_ledger": writer.ledger,
        "writer_external_calls": writer.external_calls,
        "auto_send": ((draft_result or {}).get("approval_contract")
                      or {}).get("auto_send"),
    }


def run_flow_suite(suite: str = "support_chain") -> list[dict]:
    return [run_flow_case(case) for case in load_flow_cases(suite)]
