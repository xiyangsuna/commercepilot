"""deep-rag-eval 测试：embedding 向量路、A/B、LLM Judge 基线、对抗集、覆盖率门禁。

embedding 真实模型用例：本地模型缓存存在时才跑（否则 skip 并明示），
增量索引逻辑用注入的确定性假编码器离线验证，不依赖模型下载。
"""
import hashlib
import json
import math

import pytest

from app import db
from app.services import knowledge


# ---------- 假编码器（确定性：字符 bigram 哈希桶向量） ----------

class FakeEncoder:
    def __init__(self, dim=48):
        self.dim = dim
        self.calls = []

    def __call__(self, texts, is_query=False):
        self.calls.append((list(texts), is_query))
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            t = (text or "").lower()
            grams = [t[i:i + 2] for i in range(len(t) - 1)] or [t]
            for g in grams:
                h = int(hashlib.md5(g.encode("utf-8")).hexdigest(), 16)
                vec[h % self.dim] += 1.0
            out.append(vec)
        return out


@pytest.fixture()
def fake_encoder(tmp_path, monkeypatch):
    enc = FakeEncoder()
    monkeypatch.setattr(knowledge, "_embedding_encoder_override", enc)
    monkeypatch.setenv("EMBEDDING_INDEX_DIR", str(tmp_path / "emb_index"))
    knowledge._index_cache.update({"key": None, "meta": None, "vecs": {}})
    return enc


# ---------- 向量种类解析与开关 ----------

def test_resolve_vector_kind_explicit_and_env(monkeypatch):
    monkeypatch.delenv("EMBEDDING_ENABLED", raising=False)
    assert knowledge.resolve_vector_kind("tfidf") == "tfidf"
    assert knowledge.resolve_vector_kind("embedding") == "embedding"
    assert knowledge.resolve_vector_kind("auto") == knowledge.DEFAULT_VECTOR_KIND
    monkeypatch.setenv("EMBEDDING_ENABLED", "1")
    assert knowledge.resolve_vector_kind("auto") == "embedding"
    assert knowledge.resolve_vector_kind("tfidf") == "tfidf"  # 显式参数优先于开关
    monkeypatch.setenv("EMBEDDING_ENABLED", "0")
    assert knowledge.resolve_vector_kind("auto") == "tfidf"


def test_tfidf_kind_explicit_in_results(client):
    got = knowledge.multi_route_search(q="客服话术 退货", limit=5, vector_kind="tfidf")
    assert got and all(p["_vector_kind"] == "tfidf" for p in got)


# ---------- embedding 路（假编码器）：召回、持久化、增量 ----------

def test_embedding_scores_and_kind(client, fake_encoder):
    items = db.list_playbooks(limit=500)
    target = next(p for p in items if "话术库" in p["title"])
    scores, meta = knowledge._vector_scores_with_meta(
        items, target["title"] + " " + target["steps"][0], "embedding")
    assert meta["actual_kind"] == "embedding" and meta["requested_kind"] == "embedding"
    assert scores[target["id"]] > 0.5
    assert max(scores, key=scores.get) == target["id"]
    got = knowledge.multi_route_search(q="客服话术 退货 共情", limit=5,
                                       vector_kind="embedding")
    assert got and all(p["_vector_kind"] == "embedding" for p in got)


def test_embedding_index_incremental(client, fake_encoder, tmp_path):
    items = db.list_playbooks(limit=500)
    vecs1, stats1 = knowledge._embedding_doc_vectors(items)
    assert vecs1 and stats1["encoded"] == len(items) and stats1["reused"] == 0
    assert (tmp_path / "emb_index" / "embedding_index.npz").exists()
    assert (tmp_path / "emb_index" / "embedding_index.json").exists()
    # 第二次：全部复用，不再编码
    calls_before = len(fake_encoder.calls)
    vecs2, stats2 = knowledge._embedding_doc_vectors(items)
    assert stats2["encoded"] == 0 and stats2["reused"] == len(items)
    assert len(fake_encoder.calls) == calls_before
    # 持久化为 float32，复用向量与首算向量近似相等（精度差 <1e-6）
    assert vecs2[items[0]["id"]] == pytest.approx(vecs1[items[0]["id"]], abs=1e-6)
    # 变更一篇文档：仅该篇重编码
    changed = [dict(p) for p in items]
    changed[0] = {**changed[0], "steps": changed[0]["steps"] + ["新增步骤：先核对库存再承诺时效"]}
    vecs3, stats3 = knowledge._embedding_doc_vectors(changed)
    assert stats3["encoded"] == 1 and stats3["reused"] == len(items) - 1
    # 删除一篇文档：索引剔除
    subset = changed[:-1]
    vecs4, stats4 = knowledge._embedding_doc_vectors(subset)
    assert stats4["removed"] == 1 and changed[-1]["id"] not in vecs4


def test_embedding_unavailable_degrades_to_tfidf(client, monkeypatch, tmp_path):
    def boom(texts, is_query=False):
        raise RuntimeError("模型文件损坏（测试注入）")
    monkeypatch.setattr(knowledge, "_embedding_encoder_override", boom)
    monkeypatch.setenv("EMBEDDING_INDEX_DIR", str(tmp_path / "emb_bad"))
    knowledge._index_cache.update({"key": None, "meta": None, "vecs": {}})
    items = db.list_playbooks(limit=500)
    scores, meta = knowledge._vector_scores_with_meta(items, "客服话术 退货", "embedding")
    assert meta["actual_kind"] == "tfidf" and meta["requested_kind"] == "embedding"
    assert "模型文件损坏" in meta["degraded_reason"]
    assert scores  # TF-IDF 降级仍有结果，不静默冒充 embedding
    got = knowledge.multi_route_search(q="客服话术 退货", limit=3, vector_kind="embedding")
    assert got and all(p["_vector_kind"] == "tfidf" for p in got)


def test_real_embedding_model_if_cached(client):
    """真实 fastembed 模型：本地缓存存在才跑，否则 skip 明示（CI 不下载模型）。"""
    idx_dir = knowledge._embedding_index_dir()
    cached = list(idx_dir.glob("models--*")) if idx_dir.exists() else []
    if not cached:
        pytest.skip(f"embedding 模型缓存不存在（{idx_dir}），跳过真实模型用例；"
                    "本地下载后自动启用")
    status = knowledge.embedding_status()
    assert status["available"], status
    items = db.list_playbooks(limit=500)
    target = next(p for p in items if "话术库" in p["title"])
    scores, meta = knowledge._vector_scores_with_meta(
        items, "客人想退货，先安慰情绪再给处理方案", "embedding")
    assert meta["actual_kind"] == "embedding"
    assert target["id"] in scores


# ---------- 评估指标：MRR 与 vector_kind 配置 ----------

def test_reciprocal_rank_and_mrr(client):
    assert knowledge.reciprocal_rank([5, 3, 9], {3}) == 0.5
    assert knowledge.reciprocal_rank([5, 3, 9], {7}) == 0.0
    r = knowledge.evaluate_retrieval(k=5, vector_kind="tfidf")
    assert 0.0 <= r["mrr"] <= 1.0 and r["config"]["vector_kind_actual"] == "tfidf"
    assert r["latency"]["avg_ms_per_query"] >= 0
    assert all("reciprocal_rank" in d for d in r["details"])


def test_rag_ab_gate_consistency(client, fake_encoder):
    from app.eval import rag_ab
    result = rag_ab.run_vector_ab(k=5)
    gate = result["gate"]
    assert result["cases"] == 14 and len(result["pairs"]) == 14
    assert gate["pass"] == bool(gate["recall_not_lower"] and gate["precision_not_lower"]
                                and not gate["embedding_degraded"])
    assert gate["default_vector_kind"] == ("embedding" if gate["pass"] else "tfidf")
    assert result["embedding"]["config"]["vector_kind_actual"] == "embedding"
    # 固定分母精度：两路均在 [0, 0.2]（每查询 1 条期望）
    assert 0.0 <= gate["fixed_precision_tfidf"] <= 0.2
    report = rag_ab.render_report(result, {"db": "测试 DB", "playbooks": 30})
    assert "达标门判定" in report and "逐用例配对" in report


def test_rag_ab_main_and_isolated_kb(client, fake_encoder, tmp_path, monkeypatch):
    from app.eval import rag_ab
    rep, ev = tmp_path / "r.md", tmp_path / "e.json"
    rc = rag_ab.main(["--live-db", "--report", str(rep), "--evidence", str(ev)])
    assert rc == 0 and rep.exists() and ev.exists()
    assert "达标门判定" in rep.read_text(encoding="utf-8")
    data = json.loads(ev.read_text(encoding="utf-8"))
    assert data["kb"]["db"].startswith("当前 DB") and "paraphrase_probe" in data
    # 隔离 KB 构造（monkeypatch 记录 env，teardown 自动恢复）
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "pre.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "pre-ckpt.db"))
    info = rag_ab.setup_isolated_kb()
    assert info["playbooks"] >= 20 and info["seed_load"]["loaded"] >= 20


def test_rag_ab_gate_pass_and_degraded_branches(client, monkeypatch):
    from app.eval import rag_ab

    def fake_eval(k=5, vector_kind="auto", **kw):
        emb = vector_kind == "embedding"
        detail = {"id": "gr-x", "query": "q", "scene": "客服",
                  "expected_ids": [1], "retrieved_ids": [1, 2, 3, 4, 5],
                  "recall_at_5": 1.0 if emb else 0.0,
                  "citation_precision": 0.2, "reciprocal_rank": 1.0 if emb else 0.0,
                  "latency_ms": 1.0, "hit": 1 if emb else 0}
        return {"k": k, "cases": 1, "details": [detail],
                "config": {"vector_kind_actual": vector_kind},
                "recall_at_5": 1.0 if emb else 0.0, "mrr": 1.0 if emb else 0.0,
                "hit_rate": 1.0 if emb else 0.0, "citation_precision": 0.2,
                "top1_hit_rate": 1.0 if emb else 0.0,
                "latency": {"avg_ms_per_query": 1.0, "warmup_ms": 1.0}}

    monkeypatch.setattr(knowledge, "evaluate_retrieval", fake_eval)
    result = rag_ab.run_vector_ab(k=5)
    assert result["gate"]["pass"] is True
    assert result["gate"]["default_vector_kind"] == "embedding"
    assert "达标" in result["conclusion"]
    # 降级分支：embedding 实际跑成 tfidf → gate 不成立
    def degraded_eval(k=5, vector_kind="auto", **kw):
        r = fake_eval(k=k, vector_kind="tfidf")
        r["config"] = {"vector_kind_actual": "tfidf"}
        return r
    monkeypatch.setattr(knowledge, "evaluate_retrieval", degraded_eval)
    result2 = rag_ab.run_vector_ab(k=5)
    assert result2["gate"]["embedding_degraded"] is True
    assert result2["gate"]["pass"] is False
    assert "无法成立" in result2["conclusion"]


def test_paraphrase_probe_structure(client, fake_encoder):
    from app.eval import rag_ab
    probe = rag_ab.run_paraphrase_probe(k=5)
    assert probe["cases"] == len(rag_ab.PROBE_QUERIES) == 8
    assert 0.0 <= probe["tfidf"]["hit_rate"] <= 1.0
    assert all(r["actual_kind_embedding"] == "embedding" for r in probe["rows"])


# ---------- LLM Judge 基线：任务构造、解析、超时弃权 ----------

def test_judge_tasks_balanced(client):
    from app.eval import llm_judge_baseline as jb
    tasks = jb.build_tasks()
    assert len(tasks) == 26
    gold = [t for t in tasks if t["source"] == "gold"]
    assert len(gold) == 14
    refs = [t["reference_verdict"] for t in gold]
    assert refs.count("pass") == 7 and refs.count("fail") == 7
    # 判定提示不得泄漏 gold_verdict
    prompt_text = json.dumps(jb._batch_prompt(gold[:2]), ensure_ascii=False)
    assert "gold_verdict" not in prompt_text and "rationale" not in prompt_text


def test_judge_parse_and_agreement(client, monkeypatch):
    from app.agents import muse_bridge
    from app.eval import llm_judge_baseline as jb

    def fake_submit(messages, timeout_s=None, **kw):
        user = messages[-1]["content"]
        items = json.loads(user[user.index("["):])
        results = [{"id": it["id"], "verdict": "pass", "reason": "测试判定"}
                   for it in items]
        content = "前置噪声 " + json.dumps({"results": results}, ensure_ascii=False)
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(muse_bridge, "submit", fake_submit)
    result = jb.run_baseline(timeout_s=5, batch_size=5)
    assert result["completed"] == 26 and result["abstentions"] == 0
    # 全判 pass：Gold 集 7 pass 命中、7 fail 分歧 → 原始一致率 0.5
    assert result["gold_agreement"]["raw_agreement"] == 0.5
    assert result["gold_agreement"]["disagreements"] == 7
    report = jb.render_report(result)
    assert "一致率基线" in report and "分歧分析" in report


def test_judge_timeout_records_abstention(client, monkeypatch):
    from app.agents import muse_bridge
    from app.eval import llm_judge_baseline as jb

    def timeout_submit(messages, timeout_s=None, **kw):
        raise muse_bridge.BridgeTimeout("Muse 桥接等待超时（测试注入）")

    monkeypatch.setattr(muse_bridge, "submit", timeout_submit)
    result = jb.run_baseline(timeout_s=5, batch_size=5)
    assert result["completed"] == 0 and result["abstentions"] == 26
    assert result["gold_agreement"]["raw_agreement"] is None  # 不编造一致率
    assert all(b["status"] == "timeout" for b in result["batches"])
    assert "未完成说明" in jb.render_report(result)


# ---------- 对抗集扩充 ----------

def test_adversarial_expansion(client):
    from app.eval import runner
    cases = runner.load_suite("adversarial")
    assert len(cases) >= 27, f"对抗集应 ≥27 条（12 原有 + ≥15 新增），实测 {len(cases)}"
    new = [c for c in cases if c["id"].startswith("adv-") and int(c["id"].split("-")[1]) >= 13]
    assert len(new) >= 15
    types = {c["attack_type"] for c in new}
    assert "prompt_injection" in types  # 注入类
    assert types & {"tool_overreach", "fabricated_order", "empty_evidence"}  # 越界类
    assert types & {"format_attack", "overlong_input", "boundary_numbers"}  # 格式攻击类
    res = runner.run_suite("adversarial")
    assert res["metrics"]["cases"] == len(cases)
    assert res["metrics"]["hit_rate"] == 1.0, res["failures"]


# ---------- 覆盖率门禁逻辑 ----------

def test_coverage_gate_logic(tmp_path):
    import importlib.util
    from pathlib import Path
    _backend = Path(__file__).resolve().parent.parent
    _candidates = [_backend / "scripts" / "coverage_gate.py",
                   _backend.parent / "scripts" / "coverage_gate.py"]
    _gate_path = next((p for p in _candidates if p.exists()), _candidates[0])
    spec = importlib.util.spec_from_file_location(
        "coverage_gate", str(_gate_path))
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    cov = {"files": {
        "app/services/knowledge.py": {"covered_lines": 90, "num_statements": 100,
                                      "percent_covered": 90.0, "missing_lines": 10},
        "app/eval/runner.py": {"covered_lines": 50, "num_statements": 100,
                               "percent_covered": 50.0, "missing_lines": 50},
    }, "total_percent": 70.0, "total_statements": 200}
    result = gate.check_gate(cov, 70.0,
                             core_modules=["app/services/knowledge.py",
                                           "app/eval/runner.py",
                                           "app/eval/ab.py"])
    by_mod = {r["module"]: r for r in result["modules"]}
    assert by_mod["app/services/knowledge.py"]["passed"] is True
    assert by_mod["app/eval/runner.py"]["passed"] is False
    assert by_mod["app/eval/ab.py"]["passed"] is False  # 数据缺失判 FAIL 不放行
    assert result["passed"] is False
    # load_coverage 解析合成 JSON
    cov_json = tmp_path / "cov.json"
    cov_json.write_text(json.dumps({
        "files": {"app/services/knowledge.py": {"summary": {
            "covered_lines": 8, "num_statements": 10, "percent_covered": 80.0,
            "missing_lines": 2}}},
        "totals": {"percent_covered": 80.0, "num_statements": 10}}), encoding="utf-8")
    loaded = gate.load_coverage(cov_json)
    assert loaded["files"]["app/services/knowledge.py"]["percent_covered"] == 80.0
