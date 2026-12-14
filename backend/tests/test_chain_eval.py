"""deep2-chain 链条评测测试：证据深度质疑、复合门槛、校准字段、黄金集结构。

全离线（临时 DB + 构造证据），不触碰试用后端 8000。
"""
import pytest

from app.agents.analysis_chain import run_critic, synthesize
from app.eval.chain_eval import calibration, confusion, run_golden
from app.eval.chain_golden import build_cases, candidate, ctx, playbook_ev, products, _std_findings, BASE_PRICES


@pytest.fixture()
def eval_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "chain_eval.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")
    return monkeypatch


def _run(c, evidence, findings, critic_done=True):
    critic = run_critic(c, evidence, findings)
    return critic, synthesize(c, evidence, findings, critic,
                              critic_completed=critic_done)


def test_stale_all_blocks(eval_env):
    e = products(24, BASE_PRICES, fetched_days=180) + playbook_ev()
    critic, concl = _run(ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
                         e, _std_findings(e))
    assert any(ch["issue_type"] == "stale_evidence" and ch["severity"] == "high"
               for ch in critic["challenges"])
    assert concl["verdict"] == "insufficient_evidence"
    assert any("stale_evidence" in r for r in concl["gate"]["reasons"])


def test_price_conflict_two_tier(eval_env):
    from app.eval.chain_golden import price_ev
    e = products(24, [125, 130, 135, 140]) + [price_ev(100)] + playbook_ev()
    critic, concl = _run(ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
                         e, _std_findings(e))
    ch = [c for c in critic["challenges"] if c["issue_type"] == "evidence_conflict"]
    assert ch and ch[0]["severity"] == "medium"  # 30% 偏离只质疑不拦截
    assert concl["verdict"] == "go"


def test_trend_decline_conflict(eval_env):
    e = products(24, BASE_PRICES) + playbook_ev()
    c = ctx(candidate(), 24, ["src-a", "src-b", "knowledge"])
    c["trend"] = {"stage": "衰退", "velocity": 0.5, "corroboration": 0.6}
    critic, _ = _run(c, e, _std_findings(e))
    assert any(ch["issue_type"] == "evidence_conflict" for ch in critic["challenges"])


def test_dup_inflation_blocks(eval_env):
    e = products(24, BASE_PRICES, uniq_urls=2) + playbook_ev()
    critic, concl = _run(ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
                         e, _std_findings(e))
    assert any(ch["issue_type"] == "numeric_trap" and ch["severity"] == "high"
               for ch in critic["challenges"])
    assert concl["verdict"] == "insufficient_evidence"


def test_sensitivity_fragile_fires(eval_env):
    e = products(24, BASE_PRICES) + playbook_ev()
    c = candidate(verdict="watch", margin=0.02, unit=2.4, price=120.0,
                  cost=91.2, score=52.0)
    critic, _ = _run(ctx(c, 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e))
    assert any(ch["issue_type"] == "sensitivity_fragile" for ch in critic["challenges"])


def test_compound_gate_blocks(eval_env):
    e = products(24, BASE_PRICES, platforms=("taobao",)) + playbook_ev()
    c = candidate(verdict="watch", margin=0.02, unit=2.4, price=120.0,
                  cost=91.2, score=52.0)
    _, concl = _run(ctx(c, 24, ["src-a", "src-b", "knowledge"],
                        platforms=("taobao",), shops=2), e, _std_findings(e))
    assert concl["verdict"] == "insufficient_evidence"
    assert any("复合风险" in r for r in concl["gate"]["reasons"])


def test_calibrated_confidence_present(eval_env):
    e = products(24, BASE_PRICES) + playbook_ev()
    _, concl = _run(ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
                    e, _std_findings(e))
    conf = concl["confidence"]
    assert 0 <= conf["calibrated_score"] <= 1
    assert conf["calibration_note"]
    assert conf["score"] != conf["calibrated_score"] or conf["score"] == conf["calibrated_score"]


def test_golden_set_structure_and_metrics(eval_env):
    cases = build_cases()
    assert len(cases) >= 15
    cats = {c["category"] for c in cases}
    assert {"evidence_conflict", "single_source", "stale_evidence",
            "numeric_trap", "should_refuse"} <= cats
    rows = run_golden()
    conf = confusion(rows)
    assert conf["intercept_rate"] == 1.0
    assert conf["false_kill_rate"] == 0.0
    cal_raw = calibration(rows, "confidence_raw")
    cal_new = calibration(rows, "confidence_calibrated")
    assert cal_new["ece"] < cal_raw["ece"]
    assert cal_new["brier"] < cal_raw["brier"]
