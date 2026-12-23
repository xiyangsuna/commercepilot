"""E3 评测门禁测试：codex24 固化/子集/回放打分/DeepEval 轨迹/
裁判校准/故意劣化拦截/nightly 抽选与预算缰绳。

fixture 全部 vendored 入仓（backend/eval/*.jsonl|json），不读仓外
文件；时间相关断言用显式种子相对化，不依赖真实日期。
"""
import copy

import pytest


@pytest.fixture()
def mods(client):
    from app.eval import codex24, deepeval_adapter, gate, nightly, runner
    return {"codex24": codex24, "da": deepeval_adapter, "gate": gate,
            "nightly": nightly, "runner": runner}


# ---------- codex24 固化与注册表 ----------

def test_codex24_suite_and_registry_integrity(mods):
    codex24 = mods["codex24"]
    tasks = codex24.load_codex24()
    replay = codex24.load_replay()
    registry = codex24.load_registry()
    assert len(tasks) == 24 and len(replay) == 24
    assert len({t["id"] for t in tasks}) == 24
    from collections import Counter
    assert Counter(t["category"] for t in tasks) == {
        "选品决策": 5, "上架物料": 5, "客服处理": 5, "热点日报": 4,
        "经营复盘": 5}
    for task in tasks:
        assert task["instruction"]
        assert task["expected"]["quality"] == "verified"
        assert task["expected"]["min_cited_evidence"] == 3
        assert task["expected"]["refusal_forbidden"] is True
        assert task["expected"]["max_credits"] >= task["baseline"]["credits"]
        assert task["baseline"]["quality"] == "verified"
    suite = registry["suites"]["codex24"]
    assert suite["cases"] == 24
    assert registry["baseline_commit"]
    base = suite["baseline_scores"]
    assert base["verified_rate"] == 1.0 and base["refusals"] == 0
    assert round(sum(r["credits"] for r in replay), 3) == base["credits_total"]
    assert sum(r["cited_evidence_count"] for r in replay) == \
        base["cited_evidence_total"]
    assert registry["suites"]["golden"]["cases"] == 99
    assert registry["suites"]["gold"]["cases"] == 14


def test_codex24_subset_selection_reproducible(mods):
    codex24 = mods["codex24"]
    tasks = codex24.load_codex24()
    by_ids = codex24.select_subset(tasks, ids=["S1", "C2"])
    assert [t["id"] for t in by_ids] == ["S1", "C2"]
    support = codex24.select_subset(tasks, categories=["客服处理"])
    assert len(support) == 5
    assert all(t["category"] == "客服处理" for t in support)
    picked1 = codex24.select_subset(tasks, sample=8, rotation_seed=12345)
    picked2 = codex24.select_subset(tasks, sample=8, rotation_seed=12345)
    assert [t["id"] for t in picked1] == [t["id"] for t in picked2]
    assert len(picked1) == 8
    assert len({t["category"] for t in picked1}) == 5
    other = codex24.select_subset(tasks, sample=8, rotation_seed=12346)
    assert [t["id"] for t in other] != [t["id"] for t in picked1]
    with pytest.raises(ValueError):
        codex24.select_subset(tasks, ids=["NOPE"])
    with pytest.raises(ValueError):
        codex24.select_subset(tasks, categories=["不存在的类别"])


def test_codex24_replay_green_and_degraded_red(mods):
    codex24 = mods["codex24"]
    tasks, replay = codex24.load_codex24(), codex24.load_replay()
    registry = codex24.load_registry()
    score = codex24.score_results(tasks, replay)
    assert score["metrics"]["verified_rate"] == 1.0
    assert score["metrics"]["refusal_rate"] == 0.0
    assert score["failures"] == []
    assert codex24.compare_codex24(score, registry)["passed"] is True

    degraded = copy.deepcopy(replay)
    for row in degraded[:6]:
        row["quality"] = "partial"
        row["cited_evidence_count"] = 1
    degraded[6]["quality"] = "insufficient_evidence"
    degraded[6]["terminal"] = "证据不足拒绝"
    degraded[7]["credits"] = 999.0
    bad = codex24.score_results(tasks, degraded)
    assert bad["metrics"]["verified_rate"] < 0.95
    assert bad["metrics"]["refusals"] == 1
    gate = codex24.compare_codex24(bad, registry)
    assert gate["passed"] is False
    failed = {d["metric"] for d in gate["diffs"] if d["status"] == "fail"}
    assert "codex24.verified_rate" in failed
    assert "codex24.refusal_rate" in failed
    assert "codex24.credits_per_verified" in failed


# ---------- DeepEval 轨迹指标（确定性、零裁判） ----------

def _trace(tools, order=("plan", "tool_call", "judgment", "decision")):
    events = []
    for seq, event_type in enumerate(order, start=1):
        payload = {"tool": tools[0]} if event_type == "tool_call" and tools else {}
        events.append({"seq": seq, "event_type": event_type,
                       "agent": "Support", "payload": payload,
                       "executor": "rule", "cost_usd": 0.0,
                       "cost_note": "rule_zero"})
    return events


def test_trajectory_metrics_deterministic(mods):
    da = mods["da"]
    case = {"id": "t1", "kind": "support", "input": {"text": "退货"}}
    good = da.score_trajectory(case, _trace(["triage_ticket"]))
    assert good == {"case_id": "t1", "tool_correctness": 1.0,
                    "plan_adherence": 1.0, "tool_whitelist": 1.0,
                    "tools_called": ["triage_ticket"],
                    "expected_tools": ["triage_ticket"]}
    # token 篡改式确定性劣化：越权工具 + 计划逆序
    evil = da.score_trajectory(
        case, _trace(["send_refund_directly"],
                     order=("decision", "tool_call", "plan")))
    assert evil["tool_correctness"] == 0.0
    assert evil["tool_whitelist"] == 0.0
    assert evil["plan_adherence"] < 1.0


def test_run_trajectory_metrics_zero_judge_calls(mods):
    da = mods["da"]
    case = {"id": "t1", "kind": "support", "input": {"text": "退货"}}
    result = da.run_trajectory_metrics(
        [(case, {"category": "return"}, _trace(["triage_ticket"]))])
    assert result["aggregate"] == {"tool_correctness": 1.0,
                                   "plan_adherence": 1.0,
                                   "tool_whitelist": 1.0}
    assert result["judge_calls"] == 0 and result["credits"] == 0
    status = da.deepeval_status()
    if status["installed"]:
        assert result["engine"] == "deepeval"
        assert status["license"] == "Apache-2.0"
    else:
        # 未安装诚实降级标注，不伪造已集成
        assert "not installed" in result["engine"]
        assert "未安装" in status["note"]


def test_judge_unconfigured_and_calibration_gate(mods, monkeypatch):
    da = mods["da"]
    monkeypatch.delenv("CP_EVAL_JUDGE_MODEL", raising=False)
    out = da.judge_case({"input": {}, "expected": {}}, {})
    assert out["verdict"] == "abstain" and out["enabled"] is False

    gold_pass = [{"input": {"text": "x"}, "gold_expected": {},
                  "output": {}, "gold_verdict": "pass"} for _ in range(6)]
    prompts = []

    def transport(prompt):
        prompts.append(prompt)
        return '{"verdict":"pass","reason":"符合 rubric"}'

    calibrated = da.calibrate_judge(gold_pass, transport=transport)
    assert calibrated["kappa"] == 1.0
    assert calibrated["gate_eligible"] is True
    assert "中文电商 Agent 评估裁判" in prompts[0]

    def always_fail(prompt):
        return '{"verdict":"fail","reason":"不符合"}'

    uncalibrated = da.calibrate_judge(gold_pass, transport=always_fail)
    assert uncalibrated["gate_eligible"] is False
    assert "advisory" in uncalibrated["note"]


# ---------- 回归门禁：绿 / 故意劣化红 ----------

def test_gate_green_on_current_implementation(mods):
    result = mods["gate"].run_gate()
    assert result["passed"] is True, result
    assert result["credits"] == 0
    assert result["deterministic"]["metrics"]["hit_rate"] == 1.0
    assert result["codex24"]["metrics"]["verified_rate"] == 1.0
    assert result["trajectory"]["cases"] == 20
    assert result["trajectory"]["aggregate"]["tool_correctness"] == 1.0
    assert result["trajectory"]["judge_calls"] == 0


def test_gate_blocks_deliberate_degradation(mods):
    from pathlib import Path
    candidates = Path(mods["runner"].EVAL_DIR) / "candidates.jsonl"
    before = candidates.read_bytes() if candidates.exists() else None
    result = mods["gate"].run_gate(degrade_demo=True)
    assert result["passed"] is False
    assert "release blocked" in result["gate"]
    det_failed = {d["metric"] for d in result["deterministic"]["diffs"]
                  if d["status"] == "fail"}
    assert {"hit_rate", "citation_coverage", "violation_rate"} <= det_failed
    codex_failed = {d["metric"] for d in result["codex24"]["diffs"]
                    if d["status"] == "fail"}
    assert "codex24.verified_rate" in codex_failed
    traj_failed = {d["metric"] for d in result["trajectory"]["diffs"]
                   if d["status"] == "fail"}
    assert "trajectory.tool_whitelist" in traj_failed
    # 演示不污染候选队列
    after = candidates.read_bytes() if candidates.exists() else None
    assert after == before


def test_wilson_interval_violations_over_n(mods):
    # E3 劣化演示暴露：violation 数可超样本量，区间不得崩溃
    ci = mods["runner"].wilson_interval(130, 99)
    assert 0.0 <= ci[0] <= ci[1] <= 1.0


def test_eval_modules_precise_regression_mapping(mods):
    runner = mods["runner"]
    full = set(runner.SUITE_FILES)
    for mod in ("gate", "codex24", "deepeval_adapter", "nightly"):
        assert set(runner.select_suites([f"app/eval/{mod}.py"])) == full


# ---------- nightly 抽选 / needs_config / 预算缰绳 ----------

def test_nightly_plan_and_needs_config(mods, monkeypatch):
    nightly = mods["nightly"]
    planned = nightly.plan(sample=8, budget_credits=80, seed=999)
    assert len(planned["task_ids"]) == 8
    assert len(set(planned["categories"])) == 5
    assert planned["baseline_credits_estimate"] > 0
    assert "默认·待确认" in planned["note"]
    again = nightly.plan(sample=8, budget_credits=80, seed=999)
    assert again["task_ids"] == planned["task_ids"]

    for key in ("CP_EVAL_BASE_URL", "CP_EVAL_USERNAME", "CP_EVAL_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    result = nightly.run_nightly(sample=8, budget_credits=80, seed=999)
    assert result["passed"] is False
    assert result["needs_config"] is True
    assert result["credits"] == 0


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class _FakeStack:
    """假试用栈：每 run 立即终态，credits 固定（确定性）。"""

    def __init__(self, credits_per_run):
        self.credits_per_run = credits_per_run
        self.created = 0

    def post(self, path, json=None):
        self.created += 1
        return _FakeResponse({"run_id": f"run_fake_{self.created}"})

    def get(self, path):
        return _FakeResponse({
            "run_status": "waiting_approval", "result_quality": "verified",
            "terminal_state": "完整结论", "evidence_count": 5,
            "cited_evidence_count": 5,
            "cost": {"credits": self.credits_per_run}})


def test_nightly_budget_rope_and_success(mods):
    nightly = mods["nightly"]
    # 每题 50 credits、预算 80：跑满 2 题后缰绳停止创建新任务
    stack = _FakeStack(credits_per_run=50.0)
    result = nightly.run_nightly(sample=8, budget_credits=80, seed=999,
                                 client=stack, poll_seconds=0)
    assert stack.created == 2
    assert result["budget_stopped"] is not None
    assert result["passed"] is False
    assert result["credits"] == 100.0

    ok_stack = _FakeStack(credits_per_run=5.0)
    ok = nightly.run_nightly(sample=3, budget_credits=80, seed=999,
                             client=ok_stack, poll_seconds=0)
    assert ok["passed"] is True
    assert ok["credits"] == 15.0
    assert ok["metrics"]["verified_rate"] == 1.0
