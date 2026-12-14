"""deep2-loop A/B 评测回归测试：黄金集子集双臂指标结构与关键判定。

全量 35 例实测见 docs/eval/loop-ab-report.md；此处取子集保证
CI 快跑：双臂命中率一致、循环指标齐全、拦截类用例两臂均拦截。
"""
import importlib.util
from pathlib import Path

import pytest

EVAL_PATH = (Path(__file__).resolve().parent.parent
             / "evidence" / "deep2-loop" / "loop_ab_eval.py")


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MUSE_BRIDGE"):
        monkeypatch.delenv(k, raising=False)
    from app.services import perf_cache
    monkeypatch.setattr(perf_cache, "invalidate_table_set", lambda: None)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()


def _load_eval():
    spec = importlib.util.spec_from_file_location("loop_ab_eval", EVAL_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_golden_subset_ab_metrics():
    ev = _load_eval()
    from app.eval.chain_golden import build_cases
    cases = build_cases()
    subset = [c for c in cases if c["id"] in
              ("chain-b01", "chain-b02", "chain-b03")][:3] + \
             [c for c in cases if c["expect"] == "pass"][:3] + \
             [c for c in cases if c["expect"] == "pass_flag"][:2]
    assert len(subset) >= 6
    fixed = ev.run_fixed_arm(subset)
    loop = ev.run_loop_arm(subset)
    fixed_summary = ev._arm_summary(fixed)
    loop_summary = ev._arm_summary(loop)
    metrics = ev._loop_metrics(loop)
    # 双臂判定一致（同门禁）：逐例 verdict 相同
    assert [r["verdict"] for r in fixed] == [r["verdict"] for r in loop]
    assert fixed_summary["confusion"]["hit_rate"] == \
        loop_summary["confusion"]["hit_rate"]
    # 拦截类用例两臂均拦截
    for row in loop:
        if row["expect"] == "block":
            assert row["blocked"] is True
    # 循环指标齐全且自洽
    assert 1 <= metrics["avg_steps"] <= 12
    assert 0 <= metrics["within_budget_rate"] <= 1
    assert metrics["evidence_cumulative_curve"]
    assert metrics["evidence_cumulative_curve"][-1] >= \
        metrics["evidence_cumulative_curve"][0]
    assert loop_summary["ece_calibrated"] is not None
    assert loop_summary["latency_ms_mean"] > 0
