"""真实店铺最小闭环：审批锁定/词检/分级双口径/使用登记/回填/看板/脱敏。"""
import pytest

from app import real_store_loop as rs
from app.codex_kernel import approval_mode as am


def _task(**kw):
    base = dict(owner_id="owner-rs", surface="listing", task_type="title",
                title="Codex Plus 直充标题优化",
                draft_text="Codex Plus 直充 充到自己账号 1个月 开通失败全额退",
                baseline_snapshot="旧标题快照", baseline_minutes=15,
                credits=8)
    base.update(kw)
    return rs.register_task(**base)


def test_real_store_run_locked_per_item():
    am.set_persisted_mode("owner-rs-lock", "off")
    mode = am.register_run_mode("run_rs_lock", "owner-rs-lock", "off",
                                real_store=True)
    assert mode == "per_item"
    assert am.auto_approve("run_rs_lock") is False
    # 非真实店铺 run 不受影响
    am.register_run_mode("run_normal_off", "owner-rs-lock", "off")
    assert am.auto_approve("run_normal_off") is True


def test_sensitive_word_blocks_approve():
    t = _task(draft_text="ChatGPT Plus 直充")
    assert t["word_check"]["ok"] is False
    with pytest.raises(ValueError, match="敏感词"):
        rs.approve_task(t["task_id"], final_text="ChatGPT Plus 直充",
                        actor="sang")
    assert rs.get_task(t["task_id"])["status"] == "draft"


def test_grade_auto_and_manual_override():
    t = _task()
    out = rs.approve_task(t["task_id"], final_text=t["draft_text"],
                          actor="sang", review_seconds=180)
    assert out["grade"] == "direct" and out["diff_ratio"] == 0
    t2 = _task(title="小改样本")
    out2 = rs.approve_task(
        t2["task_id"],
        final_text=t2["draft_text"].replace("1个月", "一个月"),
        actor="sang", manual_grade="major", review_seconds=300)
    assert out2["auto_grade"] == "minor"
    assert out2["grade"] == "major"  # 人工标记优先


def test_use_registration_and_backfill():
    t = _task(title="使用登记样本")
    with pytest.raises(ValueError, match="须先批准"):
        rs.register_use(t["task_id"], used_location="商品页")
    rs.approve_task(t["task_id"], final_text=t["draft_text"], actor="sang")
    before = rs.dashboard()["used_tasks"]
    out = rs.register_use(t["task_id"], used_location="商品页标题",
                    platform="链动小铺", external_id="prod-0")
    assert out["status"] == "used" and out["used_at"]
    assert rs.dashboard()["used_tasks"] == before + 1
    with pytest.raises(ValueError, match="至少填一项"):
        rs.backfill_outcome(t["task_id"])
    out = rs.backfill_outcome(t["task_id"],
                              outcome={"inquiries_d7": 3, "orders_d7": 1})
    assert out["status"] == "backfilled"
    assert out["outcome"]["orders_d7"] == 1


def test_desensitize_buyer_info():
    t = _task(surface="support", task_type="support_reply",
              title="咨询 buyer@example.com 订单1234567890123",
              draft_text="您好，订单1234567890123 已处理，邮箱 buyer@example.com")
    assert "buyer@example.com" not in t["draft_text"]
    assert "1234567890123" not in t["draft_text"]
    assert "***#" in t["draft_text"]


def test_dashboard_thresholds_labeled_default():
    d = rs.dashboard()
    assert d["thresholds"]["label"] == "默认·待确认"
    assert d["thresholds"]["draft_tasks_min"] == 20
    assert set(d["direct_minor_rate_by_surface"]) == {"listing", "support"}


def test_freeze_protocol_skip_prediction_evidence_t0():
    # 跳过须登记原因并披露
    t = _task(title="跳过样本")
    with pytest.raises(ValueError, match="跳过须登记原因"):
        rs.skip_task(t["task_id"], reason="")
    out = rs.skip_task(t["task_id"], reason="上游断供，暂不发布")
    assert out["status"] == "skipped" and out["skip_reason"]
    assert rs.dashboard()["protocol"]["skipped_tasks"] >= 1
    # 事前预测冻结不可改
    t2 = _task(title="预测冻结", prediction={"orders_d14": 2},
               model_id="qoder", prompt_version="v1",
               input_snapshot={"price": 139},
               baseline_date="2026-12-23", baseline_source="店铺只读盘点",
               baseline_method="自写计时基线")
    assert t2["draft_hash"] and t2["prediction"]["orders_d14"] == 2
    assert t2["prediction_locked_at"]
    with pytest.raises(ValueError, match="冻结"):
        rs.amend_prediction(t2["task_id"], {"orders_d14": 99})
    # 否决须原因；无落点证据不计使用
    with pytest.raises(ValueError, match="否决须登记原因"):
        rs.approve_task(t2["task_id"], final_text=t2["draft_text"],
                        actor="sang", manual_grade="rejected")
    rs.approve_task(t2["task_id"], final_text=t2["draft_text"],
                    actor="sang", review_seconds=60, edit_seconds=30,
                    publish_seconds=45)
    with pytest.raises(ValueError, match="落点证据"):
        rs.register_use(t2["task_id"], used_location="商品页")
    used = rs.register_use(t2["task_id"], used_location="商品页标题",
                           platform="链动小铺", external_id="prod-1",
                           used_at="2026-12-24T10:00:00+00:00")
    assert used["platform"] == "链动小铺"
    proto = rs.dashboard()["protocol"]
    assert proto["window_started"] is True and proto["t0"]
    assert proto["d7_due"] > proto["t0"] and proto["d14_due"] > proto["d7_due"]
    assert proto["used_with_evidence"] >= 1
    assert {c["key"] for c in proto["exit_checks"]} >= {
        "backfill_rate", "severe_escapes", "rollback_minutes_max"}
    # 外部真值须标注来源
    with pytest.raises(ValueError, match="truth_source"):
        rs.backfill_outcome(t2["task_id"], truth={"orders": 1})
    out = rs.backfill_outcome(
        t2["task_id"], truth={"orders": 1, "refunds": 0},
        truth_source="链动小铺订单页原始记录", rollback_minutes=5)
    assert out["truth"]["orders"] == 1 and out["rollback_minutes"] == 5


def test_dashboard_next_actions():
    acts = rs.dashboard()["next_actions"]
    assert isinstance(acts, list)
    for a in acts:
        assert a["action"] in ("register_draft", "approve",
                               "register_use", "backfill")
        assert a["label"] and a["count"] >= 0
