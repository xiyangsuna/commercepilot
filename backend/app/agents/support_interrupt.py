"""客服链人工门「流程内 interrupt」审批演进位（差异 D13，只落契约）。

定稿口径（kernel-workflow-design §2.2/§2.3 链 3、差异清单 D13）：
人工门双形态并存——队列式审批门保留（批量草稿场景，现行），流程内
interrupt 暂停-恢复列为目标形态，客服链优先演进。本模块只落演进位
与契约，不切换现行行为：

- 每份客服草稿随 ``generate_draft`` 结果带 ``approval_contract``，
  声明当前形态（queue）、目标形态（interrupt）、暂停状态与恢复凭据，
  消费方（工坊客服页/审批中心）可据此对账，不需要猜。
- interrupt 形态的暂停点 = 草稿生成后、发布前；暂停状态复用既有
  ``waiting_approval``（checkpoint kind 集合既有成员，不新增 kind）；
  恢复凭同一 Run 的 run_id + approvals 决策记录（批/改/拒），与
  LangGraph interrupt 的「同 thread 续跑」口径对齐。
- 发布（发送）仍为人工执行：``auto_send`` 写死 False。客服自动发送
  是未定项 U4，不在本批范围；将来开放时只换「发送登记」writer，
  不动本契约与骨架。
"""

# 现行形态与目标形态（双形态并存，队列式为过渡现行形态）。
APPROVAL_MODE_CURRENT = "queue"
APPROVAL_MODE_TARGET = "interrupt"

# interrupt 暂停状态：复用既有 checkpoint kind / Run 状态，不新造。
INTERRUPT_PAUSE_STATE = "waiting_approval"
INTERRUPT_CHECKPOINT_KIND = "waiting_approval"


def support_approval_contract() -> dict:
    """客服草稿的审批演进契约（随草稿落库/回传，字段写死勿改名）。"""
    return {
        "chain": "support",
        "approval_mode_current": APPROVAL_MODE_CURRENT,
        "approval_mode_target": APPROVAL_MODE_TARGET,
        "interrupt": {
            "pause_after": "draft_generated",
            "pause_before": "publish",
            "pause_state": INTERRUPT_PAUSE_STATE,
            "checkpoint_kind": INTERRUPT_CHECKPOINT_KIND,
            "resume_via": "run_id",
            "decision_record": "approvals",
            "decisions": ["approve", "edit", "reject"],
        },
        # U4 未定：不开放自动发送，发送登记仍为人工 writer。
        "auto_send": False,
        "publish_writer": "manual_copy_send",
    }
