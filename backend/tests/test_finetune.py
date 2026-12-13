"""微调子任务测试：数据格式/质量门/基线评估/Ollama mock/版本回滚。

不依赖 torch 与网络：模型相关路径在缺失时应诚实降级，测试只验证规则与 mock 路径。
"""
import importlib.util
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
FINETUNE = BACKEND / "finetune"
sys.path.insert(0, str(FINETUNE))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, FINETUNE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


build_sft = _load("build_sft")
evaluate = _load("evaluate")


def test_build_sft_counts_and_report(tmp_path):
    rep = build_sft.build(tmp_path / "data")
    assert rep["train_count"] >= 120
    assert rep["eval_count"] >= 30
    assert rep["train_eval_text_overlap"] == 0
    assert rep["rejected"] >= 6  # 噪声候选被质量门拦截
    assert rep["source"] == "constructed_from_seed"
    for name in ("sft_train.jsonl", "sft_eval.jsonl", "data_report.json"):
        assert (tmp_path / "data" / name).exists()


def test_sft_sample_format_and_gate(tmp_path):
    build_sft.build(tmp_path / "data")
    rows = [json.loads(l) for l in open(tmp_path / "data" / "sft_train.jsonl", encoding="utf-8")]
    assert rows
    for r in rows:
        assert [m["role"] for m in r["messages"]] == ["system", "user", "assistant"]
        assert r["source"] == "constructed_from_seed"
        ok, obj = evaluate.check_format(r["messages"][2]["content"])
        assert ok, r
        assert obj["category"] == r["category"]
    # 质量门：好样本通过，坏样本被拒且给出原因
    good = rows[0]
    assert build_sft.quality_gate(good, set()) == []
    bad = json.loads(json.dumps(good))
    bad["messages"][2]["content"] = json.dumps(
        {"category": "return", "policy_ids": ["POL-NOPE-99"], "draft_points": ["保证退款"]}, ensure_ascii=False)
    bad["category"] = "return"
    reasons = build_sft.quality_gate(bad, set())
    assert any(r.startswith("policy_not_exist") for r in reasons)
    assert any(r.startswith("overpromise") for r in reasons)
    dup_reasons = build_sft.quality_gate(good, {good["messages"][1]["content"]})
    assert "duplicate_user_text" in dup_reasons


def test_rule_baseline_evaluation_runs(tmp_path, monkeypatch):
    build_sft.build(tmp_path / "data")
    monkeypatch.setattr(evaluate, "EVAL_FILE", tmp_path / "data" / "sft_eval.jsonl")
    rows = [json.loads(l) for l in open(tmp_path / "data" / "sft_eval.jsonl", encoding="utf-8")]
    res = evaluate.score(rows, evaluate.rule_predict, "rule_baseline")
    assert res["n"] == len(rows) >= 30
    assert res["format_compliance"] == 1.0
    # 易子集规则应全对；难子集（无关键词改写）规则必然有错，证明评估集有区分度
    assert res["by_difficulty"]["easy"]["accuracy"] == 1.0
    assert res["by_difficulty"]["hard"]["accuracy"] < 1.0
    assert res["avg_latency_ms"] >= 0


def _ollama_client(handler):
    import httpx
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://localhost:11434")


def test_ollama_executor_mock_success():
    import httpx
    from app.agents.ollama_executor import OllamaSupportExecutor

    def handler(request):
        body = json.loads(request.content)
        assert body["model"] == "test-model"
        content = json.dumps({"category": "return", "policy_ids": ["POL-RETURN-01"],
                              "draft_points": ["确认退货条件", "引导提交申请"]}, ensure_ascii=False)
        return httpx.Response(200, json={"message": {"content": content}})

    ex = OllamaSupportExecutor(model="test-model", client=_ollama_client(handler))
    r = ex.triage("东西不合适，想寄回去把钱拿回来")
    assert r["executor"] == "ollama" and r["degraded"] is False
    assert r["category"] == "return" and r["policy_ids"] == ["POL-RETURN-01"]
    assert ex.classify("x")[0] == "return"
    assert "确认退货条件" in r["draft"]


def test_ollama_executor_degrades_to_rule_when_unreachable():
    import httpx
    from app.agents.ollama_executor import OllamaSupportExecutor

    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    ex = OllamaSupportExecutor(model="test-model", client=_ollama_client(handler))
    r = ex.triage("我的包裹到哪了")
    assert r["degraded"] is True and r["executor"] == "rule"
    assert r["category"] == "order_status"
    assert "ollama_unreachable" in r["degrade_reason"]


def test_ollama_executor_degrades_on_invalid_output():
    import httpx
    from app.agents.ollama_executor import OllamaSupportExecutor

    def handler(request):
        return httpx.Response(200, json={"message": {"content": "我觉得这是退货问题"}})

    ex = OllamaSupportExecutor(model="test-model", client=_ollama_client(handler))
    r = ex.triage("想退货退款")
    assert r["degraded"] is True and r["executor"] == "rule"
    assert r["category"] == "return"


def test_version_register_and_rollback(tmp_path):
    from app.agents.ollama_executor import load_versions, register_version, rollback_version
    p = tmp_path / "versions.json"
    register_version("v1", "adapters/v1", "sft-v1", "eval_compare.json", "commercepilot-support:v1", path=p)
    register_version("v2", "adapters/v2", "sft-v2", "eval_compare.json", "commercepilot-support:v2", path=p)
    assert load_versions(p)["active"] == "v2"
    data = rollback_version(path=p)
    assert data["active"] == "v1"
    try:
        rollback_version(path=p)
        raise AssertionError("second rollback should fail")
    except ValueError:
        pass
