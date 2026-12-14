"""deep2-rag：扩充黄金集、多 k 评测口径、检索改进与证据标签注册表守卫。"""
import json
import re
from pathlib import Path

from app.eval import rag_deep2
from app.services import knowledge

BACKEND = Path(__file__).resolve().parent.parent
CHAIN_SRC = BACKEND / "app" / "agents" / "analysis_chain.py"


# ---- 黄金集扩充 ----

def test_deep2_golden_scale_and_coverage():
    cases = rag_deep2.load_cases()
    assert len(cases) >= 30, "扩充集须 ≥30 条"
    cats = {c["category"] for c in cases}
    assert {"选品", "定价", "客服政策", "热点运营", "物料", "开店"} <= cats
    qtypes = {c["qtype"] for c in cases}
    assert {"改写", "难查询", "多期望"} <= qtypes
    multi = [c for c in cases if len(c["expected_ids"]) >= 2]
    assert len(multi) >= 5, "多期望用例须 ≥5 条（解除引用精度 0.2 上限）"
    for c in cases:
        assert c["query"] and c["expected_ids"], c["id"]


def test_deep2_golden_legacy_subset_matches_original():
    orig = knowledge.load_golden_retrieval()
    legacy = [c for c in rag_deep2.load_cases() if c.get("subset") == "legacy"]
    assert len(legacy) == len(orig) == 14
    by_id = {c["id"]: c for c in legacy}
    for o in orig:
        assert by_id[o["id"]]["query"] == o["query"]
        assert by_id[o["id"]]["expected_ids"] == o["expected_ids"]


def test_deep2_expected_resolvable(client):
    from app import db
    playbooks = db.list_playbooks(limit=500)
    for c in rag_deep2.load_cases():
        resolved = knowledge._resolve_expected(c["expected_ids"], playbooks)
        assert len(resolved) == len(c["expected_ids"]), c["id"]


# ---- 多 k 评测口径 ----

def test_multi_k_metrics(client):
    from app import db
    cases = rag_deep2.load_cases()[:8]
    res = rag_deep2.run_kind("tfidf", cases, db.list_playbooks(limit=500))
    agg = res["all"]
    for key in ("recall_at_1", "recall_at_3", "recall_at_5", "mrr",
                "citation_precision", "citation_precision_fixed",
                "avg_context_tokens"):
        assert key in agg, key
    assert agg["recall_at_1"] <= agg["recall_at_3"] <= agg["recall_at_5"]
    assert agg["avg_context_tokens"] > 0
    assert res["token_method"]
    # 逐用例：R@1≤R@3≤R@5 且固定分母精度 = 命中/5
    for r in res["rows"]:
        assert r["recall_at_1"] <= r["recall_at_3"] <= r["recall_at_5"]
        assert r["precision5_fixed"] == round(
            len(set(r["top5"]) & set(r["expected_ids"])) / 5, 4)


def test_deep2_full_run_gate_shape(client):
    res = rag_deep2.run_deep2()
    assert res["cases"] >= 30
    assert res["gate"]["default_vector_kind"] in ("tfidf", "embedding")
    # 定版一致性：默认种类与 knowledge 定版常量一致（达标才切 embedding）
    expected_default = "embedding" if res["gate"]["pass"] else "tfidf"
    assert knowledge.DEFAULT_VECTOR_KIND == expected_default
    for kind in ("tfidf", "embedding"):
        assert res[kind]["all"]["recall_at_5"] >= 0.9
        assert res[kind]["legacy"]["cases"] == 14


# ---- 检索改进（标题加权 + 相对截断）----

def test_title_phrase_boost():
    base = {"title": "客服处理办法汇总", "steps": ["先确认问题再处理"], "keywords": []}
    boosted = {"title": "退货处理办法汇总", "steps": ["先确认问题再处理"], "keywords": []}
    rw = knowledge.rewrite_query("退货怎么处理")
    s_base, _ = knowledge._keyword_score(base, rw["expanded_terms"], rw["base_terms"])
    s_boost, routes = knowledge._keyword_score(boosted, rw["expanded_terms"], rw["base_terms"])
    assert s_boost > s_base
    assert "title_phrase" in routes


def test_relative_score_cutoff(client):
    full = knowledge.multi_route_search(q="选品 定价 客服", limit=20,
                                        score_cutoff_ratio=0)
    cut = knowledge.multi_route_search(q="选品 定价 客服", limit=20)
    assert full and cut
    assert cut[0]["id"] == full[0]["id"], "截断不得改变榜首"
    assert len(cut) <= len(full)
    top = full[0]["_score"]
    assert all(x["_score"] >= knowledge.SCORE_CUTOFF_RATIO * top for x in cut)
    # 空查询浏览路径不截断
    browse = knowledge.multi_route_search(q="", scene="selection", limit=50)
    assert len(browse) >= 3


# ---- 证据标签注册表 ----

def _chain_literals():
    src = CHAIN_SRC.read_text(encoding="utf-8")
    kn_keys = set()
    for m in re.finditer(r"key_numbers=\{([^}]*)\}", src, re.S):
        kn_keys |= set(re.findall(r'"([a-z0-9_]+)":', m.group(1)))
    kinds = set(re.findall(r'_ev\(\s*next_idx\(\),\s*"([a-z_]+)"', src))
    tools = set(re.findall(r'tool="([a-z0-9_.]+)"', src))
    return kn_keys, kinds, tools


def test_label_registry_covers_analysis_chain():
    kn_keys, kinds, tools = _chain_literals()
    assert kn_keys, "应从 analysis_chain 扫到 key_numbers 键"
    missing_kn = kn_keys - set(knowledge.EVIDENCE_KEY_LABELS)
    assert not missing_kn, f"key_numbers 键未入注册表: {missing_kn}"
    missing_kinds = kinds - set(knowledge.EVIDENCE_KIND_LABELS)
    assert not missing_kinds, f"kind 未入注册表: {missing_kinds}"
    missing_tools = tools - set(knowledge.EVIDENCE_TOOL_LABELS)
    assert not missing_tools, f"tool 未入注册表: {missing_tools}"
    # 注册表值须为中文（1688 等专名除外）
    for table in (knowledge.EVIDENCE_KEY_LABELS, knowledge.EVIDENCE_KIND_LABELS,
                  knowledge.EVIDENCE_TOOL_LABELS):
        for k, v in table.items():
            assert re.search(r"[一-鿿]", v), (k, v)


def test_label_evidence_chinese_output():
    ev = {
        "id": "ev-1", "kind": "selection", "title": "选品候选「x」",
        "source": "real", "platform": "taobao,jd", "tool": "selection.analyze",
        "key_numbers": {"priced_count": 12, "verdict": "go", "margin_rate": 0.32,
                        "watchlist_matched": True},
        "detail": {"candidate": {"total_score": 71.5, "verdict": "no_go",
                                 "missing_signals": ["demand"]},
                   "data_status": "insufficient_data"},
    }
    out = knowledge.label_evidence(ev)
    assert out["kind_label"] == "选品候选"
    assert out["tool_label"] == "选品分析"
    assert out["platform_label"] == "淘宝、京东"
    assert out["source_label"] == "真实数据"
    assert out["key_number_labels"]["priced_count"] == "带价样本数"
    labeled = out["key_numbers_labeled"]
    assert labeled["带价样本数"] == 12
    assert labeled["判定结论"] == "建议做"
    assert labeled["命中关注词"] == "是"
    detail = out["detail_labeled"]
    assert detail["候选详情"]["综合评分"] == 71.5
    assert detail["候选详情"]["判定结论"] == "不建议做"
    assert detail["数据状态"] == "数据不足"
    assert detail["候选详情"]["缺失信号"] == ["需求"]
    # 标签化结构（中文键版）中不得残留英文键名；key_number_labels 本身是
    # 英文键→中文标签的映射表，不在此列
    blob = json.dumps({"kn": labeled, "d": detail}, ensure_ascii=False)
    for raw in ("priced_count", "total_score", "missing_signals", "data_status",
                "candidate", "verdict"):
        assert raw not in blob, raw
    # 原对象不被改动
    assert "kind_label" not in ev


def test_label_value_fallbacks():
    assert knowledge.label_evidence_value("insufficient_data") == "数据不足"
    assert knowledge.label_evidence_value("unreachable_fallback") == "上游不可达"
    assert knowledge.label_evidence_value(False) == "否"
    assert knowledge.label_evidence_value("退货先共情") == "退货先共情"
    assert knowledge.label_evidence_value(3.5) == 3.5
    # 未知英文枚举走词元拼译，不直显英文
    out = knowledge.label_evidence_value("evidence_gap")
    assert out == "证据缺口"
