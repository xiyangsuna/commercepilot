"""D14 客服链流程仿真样板（批 7）：真 Run 状态机 + 假外部。

验收口径（tasks.md §5）：仿真集在独立测试库（conftest 的 client
夹具 tmp DB）可重复跑、全绿；writer mock 零真实副作用——每条用例
断言 writer_external_calls == 0；D13 契约 auto_send is False 守恒。
场景：正常全程 / 审批批·改·拒三分支 / 失败回落三档（retry/partial/
handoff）/ 取消中途 / checkpoint 恢复续跑，共 8 条用例。
"""
import pytest

from app.eval.flow_sim import load_flow_cases, run_flow_case


@pytest.mark.parametrize("case", load_flow_cases("support_chain"),
                         ids=lambda c: c["name"])
def test_support_flow_case(client, case):
    result = run_flow_case(case)
    expect = case["expect"]
    assert result["outcome"] == expect["outcome"]
    assert result["run_status"] == expect["run_status"]
    # 零真实副作用：mock writer 只记账，库外调用计数恒为 0
    assert result["writer_external_calls"] == 0
    assert result["writer_external_calls"] == expect["writer_external_calls"]
    assert len(result["writer_ledger"]) == expect["writer_ledger_len"]
    # D13 契约守恒：客服草稿不许自动发送
    assert result["auto_send"] is False
    if "fallback_tier" in expect:
        assert result["fallback_tier"] == expect["fallback_tier"]
    if "draft_source" in expect:
        assert result["draft_source"] == expect["draft_source"]
    if expect.get("resumed"):
        assert result["resumed_from_checkpoint"]
        assert "resumed_from_checkpoint" in result["trace"]
    if "ledger_draft" in expect:
        assert result["writer_ledger"][0]["content"]["draft"] == \
            expect["ledger_draft"]


def test_support_flow_suite_repeatable(client):
    """整套可重复跑：连跑两遍结果一致（状态机不依赖残留状态）。"""
    from app.eval.flow_sim import run_flow_suite
    first = run_flow_suite("support_chain")
    second = run_flow_suite("support_chain")
    assert [r["outcome"] for r in first] == [r["outcome"] for r in second]
    assert all(r["writer_external_calls"] == 0 for r in first + second)
