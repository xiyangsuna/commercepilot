"""deep2-automation 四项质量实测锁定：漂移告警 / 入集去重 / 提案门禁 / 回放完整性。

样本集构造原则：漂移用实测基线+真实降级配置；去重用近重复/同义/真新
标注流；门禁用好/坏提案逐规则样本；回放用九域代表运行真跑。
数字口径与 backend/evidence/deep2-automation/ 报告一致。
"""
import copy

import pytest

from app import automation

# ---------------- 共享样本 ----------------

BASELINE_CANONICAL = {
    "retrieval.recall_at_5": 1.0, "retrieval.citation_precision": 0.2095,
    "retrieval.top1_hit_rate": 0.9286, "eval.hit_rate": 1.0,
    "eval.spearman": 1.0, "eval.citation_coverage": 1.0,
    "eval.gold_agreement": 0.9286, "eval.gold_kappa": 0.8571,
    "eval.violation_rate": 0.0, "eval.calibration_error": 0.083,
    "eval.hallucination_rate_approx": 0.0,
}

GOOD_AUTO_EVAL = {"status": "completed", "recall_at_5": 1.0,
                  "citation_precision": 0.2095, "top1_hit_rate": 0.9286}


def _analysis_case(question, issues, status="completed", keyword=None):
    return {"question": question, "keyword": keyword or question[:6],
            "issue_types": issues, "status": status}


def dedup_samples():
    """(pool, incoming[(kind, case, label)])；label: dup=应拦截 / new=应放行。"""
    pool = [
        automation._dedup_pool_entry("analysis", _analysis_case(
            "宠物智能喂食器现在入场晚不晚", ["evidence_insufficient", "data_quality"]), "P1"),
        automation._dedup_pool_entry("analysis", _analysis_case(
            "车载吸尘器值得做吗", ["survivor_bias"]), "P2"),
        automation._dedup_pool_entry("analysis", _analysis_case(
            "仅3C认证的充电宝或不能登机 是否值得进入选品？",
            ["evidence_insufficient", "data_quality"]), "P3"),
        automation._dedup_pool_entry("support",
            {"text": "包裹到哪了，我的快递三天没更新了", "category": "order_status"}, "P4"),
        automation._dedup_pool_entry("support",
            {"text": "想退货，质量太差了", "category": "return"}, "P5"),
        automation._dedup_pool_entry("analysis", _analysis_case(
            "露营灯现在做还来得及吗", ["price_band_misread"]), "P6"),
    ]
    A = "analysis"
    S = "support"
    ev, dq, sb, pb = "evidence_insufficient", "data_quality", "survivor_bias", "price_band_misread"
    incoming = [
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [ev, dq]), "dup"),
        (A, _analysis_case("宠物智能喂食器，现在入场晚不晚？", [ev, dq]), "dup"),
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [dq, ev]), "dup"),
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [ev, dq], status="failed"), "dup"),
        (A, _analysis_case("现在做宠物智能喂食器还来得及吗", [ev, dq]), "dup"),
        (A, _analysis_case("宠物喂食器现在还能入场吗", [ev, dq]), "dup"),
        (A, _analysis_case("车载吸尘器这个品类能入吗", [sb]), "dup"),
        (A, _analysis_case("充电宝只有3C认证不能上飞机，还值得选品吗", [ev, dq]), "dup"),
        (S, {"text": "我的包裹三天没动静了，到哪了", "category": "order_status"}, "dup"),
        (S, {"text": "包裹到哪了？我的快递三天没更新了！", "category": "order_status"}, "dup"),
        (S, {"text": "东西质量不行，我要退货", "category": "return"}, "dup"),
        (A, _analysis_case("现在做露营灯还来得及吗", [pb]), "dup"),
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [pb]), "dup"),
        (A, _analysis_case("宠物饮水机现在入场晚不晚", [ev, dq]), "new"),
        (A, _analysis_case("宠物智能喂食器售价定多少合适", [ev]), "new"),
        (A, _analysis_case("猫砂盆值得做吗", [sb]), "new"),
        (A, _analysis_case("车载吸尘器值得做吗", [dq]), "dup"),
        (S, {"text": "想换货，尺码不合适", "category": "return"}, "new"),
        (S, {"text": "包裹到哪了，我的快递三天没更新了", "category": "complaint"}, "new"),
        (S, {"text": "快递丢了怎么办", "category": "order_status"}, "new"),
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [], status="failed"), "dup"),
        (A, _analysis_case("露营灯现在做还来得及吗？", [pb]), "dup"),
        (A, _analysis_case("车载香薰值得做吗", [sb]), "new"),
        (A, _analysis_case("智能喂食器宠物现在入场晚不晚", [ev, dq]), "dup"),
        (A, _analysis_case("仅3C认证的充电宝或不能登机 是否值得进入选品？", [ev, dq],
                           keyword="3C充电宝"), "dup"),
        (A, _analysis_case("充电宝值得做吗", [ev]), "new"),
        (S, {"text": "想退货，质量太差了！", "category": "return"}, "dup"),
        (S, {"text": "我要投诉，客服态度太差", "category": "complaint"}, "new"),
        (A, _analysis_case("车载吸尘器现在入场怎么样", [sb]), "dup"),
        (A, _analysis_case("宠物智能喂食器现在入场晚不晚", [ev, dq, sb]), "dup"),
        (A, _analysis_case("瑜伽垫值得做吗", [dq]), "new"),
        (S, {"text": "订单为什么还没发货", "category": "order_status"}, "new"),
        (A, _analysis_case("宠物饮水机值得做吗", [sb]), "new"),
    ]
    return pool, incoming


def run_dedup_stream(threshold=None):
    """按真实入集流顺序判定：放行案例即时入池。返回逐条结果与混淆矩阵。"""
    pool, incoming = dedup_samples()
    pool = list(pool)
    rows, tp, fp, fn, tn = [], 0, 0, 0, 0
    for i, (kind, case, label) in enumerate(incoming):
        d = automation.dedup_decision(kind, case, pool, threshold=threshold)
        pred_dup = d["duplicate"]
        if label == "dup" and pred_dup:
            tp += 1
        elif label == "dup":
            fn += 1
        elif pred_dup:
            fp += 1
        else:
            tn += 1
            pool.append(automation._dedup_pool_entry(kind, case, f"NEW-{i}"))
        rows.append({"idx": i, "kind": kind, "label": label, "pred_dup": pred_dup,
                     "score": d["score"], "matched_id": d["matched_id"],
                     "reason": d["reason"]})
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"rows": rows, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(precision, 4), "recall": round(recall, 4),
            "f1": round(f1, 4), "total": len(incoming)}


def _proposal(pattern, count, high=0, examples=None, fix=None, fix_type=None,
              draft=None, auto_eval=None):
    detail = {"count": count, "high_severity_count": high,
              "examples": examples if examples is not None else [{"analysis_id": "ana-x", "detail": "d"}],
              "suggested_fix": fix if fix is not None else automation.SUGGESTED_FIXES.get(pattern, automation.GENERIC_FIX)}
    detail["fix_type"] = fix_type or automation.classify_fix_type(pattern, detail["suggested_fix"])
    if detail["fix_type"] == "playbook":
        detail["draft_playbook"] = draft or {
            "scene": "选品分析", "title": "草稿",
            "steps": automation.draft_playbook_steps(detail["suggested_fix"])}
    return {"pattern": pattern, "detail": detail,
            "auto_eval": auto_eval if auto_eval is not None else dict(GOOD_AUTO_EVAL)}


def gate_samples():
    """(good[(proposal, context)], bad[(proposal, context, target_rule)])。"""
    ex2 = [{"analysis_id": "ana-1", "detail": "d"}, {"analysis_id": "ana-2", "detail": "d"}]
    ex3 = ex2 + [{"ticket_id": "t-1", "category": "return"}]
    good = [
        (_proposal("evidence_insufficient", 5, high=2, examples=ex2), {}),
        (_proposal("survivor_bias", 3, examples=ex2), {}),
        (_proposal("ticket_rejected", 4, examples=ex3), {}),
        (_proposal("data_quality", 2, examples=ex2[:1]), {}),
        (_proposal("caliber_mismatch", 6, high=1, examples=ex2), {}),
        (_proposal("price_band_misread", 2, examples=ex2), {}),
        (_proposal("tool_timeout", 3, examples=ex2,
                   fix="为工具调用增加超时重试与熔断拦截，超时后触发降级并明示失败原因"), {}),
        (_proposal("evidence_insufficient", 2, high=1, examples=ex2[:1]), {}),
        (_proposal("ticket_rejected", 9, examples=ex3,
                   fix="更新客服 Skill 提示模板，补齐退货话术要点后重跑技能评估"), {}),
        (_proposal("survivor_bias", 12, high=3, examples=ex2), {}),
        (_proposal("data_quality", 3, examples=ex2,
                   fix="接入 Sorftime 官方 API 并配置 Account-SK 后重跑选品评估"), {}),
        (_proposal("caliber_mismatch", 2, examples=ex2,
                   draft={"scene": "选品分析", "title": "口径标注打法",
                          "steps": ["利润口径标注强制化", "真实售价配演示成本时明示口径不一致",
                                    "报告与 trace 同步标注"]}), {}),
    ]
    bad = [
        (_proposal("evidence_insufficient", 1, high=0, examples=ex2[:1]), {}, "evidence_volume"),
        (_proposal("survivor_bias", 3, examples=[]), {}, "traceable_examples"),
        (_proposal("evidence_insufficient", 3, examples=ex2[:1],
                   fix=automation.GENERIC_FIX), {}, "fix_specificity"),
        (_proposal("survivor_bias", 3, examples=ex2[:1], fix="扩大取证"), {}, "fix_specificity"),
        (_proposal("price_band_misread", 3, examples=ex2[:1],
                   fix="这是一个关于取证范围和样本标准的说明性文字内容汇总"), {}, "fix_specificity"),
        (_proposal("evidence_insufficient", 3, examples=ex2,
                   auto_eval={**GOOD_AUTO_EVAL, "recall_at_5": 0.6}), {}, "auto_eval_floor"),
        (_proposal("survivor_bias", 3, examples=ex2,
                   auto_eval={**GOOD_AUTO_EVAL, "citation_precision": 0.10}), {}, "auto_eval_floor"),
        (_proposal("caliber_mismatch", 3, examples=ex2,
                   auto_eval={"status": "failed"}), {}, "auto_eval_floor"),
        (_proposal("mystery_pattern", 2, examples=ex2[:1],
                   fix="扩大取证范围并提高样本标准，补查轮次优先补齐"), {}, "known_pattern"),
        (_proposal("evidence_insufficient", 3, examples=ex2),
         {"pending_patterns": {"evidence_insufficient"}}, "no_duplicate_pending"),
        (_proposal("survivor_bias", 3, examples=ex2),
         {"rejected_counts": {"survivor_bias": 3}}, "rejected_cooldown"),
        (_proposal("evidence_insufficient", 3, examples=ex2,
                   draft={"scene": "选品分析", "title": "x", "steps": ["扩大取证范围"]}),
         {}, "type_completeness"),
        (_proposal("ticket_rejected", 3, examples=ex3,
                   fix="复盘被驳回工单并更新处理流程规范文档内容"), {}, "type_completeness"),
        (_proposal("price_band_misread", 3, examples=ex2,
                   draft={"scene": "", "title": "x", "steps": ["覆盖两个平台", "标注跨平台差异"]}),
         {}, "type_completeness"),
        (_proposal("data_quality", 0, examples=[]), {}, "evidence_volume"),
        (_proposal("caliber_mismatch", 3, examples=ex2,
                   auto_eval={**GOOD_AUTO_EVAL, "top1_hit_rate": 0.5}), {}, "auto_eval_floor"),
    ]
    return good, bad


# ---------------- 1. 漂移告警 ----------------

def test_drift_rules_cover_required_metrics():
    for key in ("retrieval.recall_at_5", "eval.gold_agreement", "eval.gold_kappa",
                "eval.hit_rate", "eval.violation_rate"):
        assert key in automation.DRIFT_RULES
    # 小样本噪声校准：critical 差分必须大于单例翻转量级 1/14≈0.0714
    assert automation.DRIFT_RULES["retrieval.recall_at_5"]["critical"] > 1 / 14
    assert automation.DRIFT_RULES["eval.gold_agreement"]["critical"] > 1 / 14


def test_drift_normal_jitter_no_false_alarm():
    jitters = [
        {}, {"retrieval.recall_at_5": 0.98}, {"retrieval.citation_precision": 0.20},
        {"retrieval.top1_hit_rate": 0.90}, {"eval.hit_rate": 0.99},
        {"eval.spearman": 0.98}, {"eval.citation_coverage": 0.98},
        {"eval.gold_agreement": 0.90}, {"eval.gold_kappa": 0.82},
        {"eval.violation_rate": 0.005}, {"eval.calibration_error": 0.10},
        {"eval.hallucination_rate_approx": 0.01},
        {"retrieval.recall_at_5": 0.99, "eval.hit_rate": 0.995, "eval.gold_kappa": 0.84},
    ]
    false_alarms = 0
    for j in jitters:
        now = {**BASELINE_CANONICAL, **j}
        alerts = automation.detect_drift(BASELINE_CANONICAL, now)
        false_alarms += bool(alerts)
    assert false_alarms == 0, f"正常抖动误报 {false_alarms}/{len(jitters)}"


def test_drift_degraded_samples_trigger():
    drifted = [
        {"retrieval.recall_at_5": 0.9286},   # 真实降级配置实测值
        {"retrieval.recall_at_5": 0.80},
        {"retrieval.citation_precision": 0.12},
        {"retrieval.top1_hit_rate": 0.70},
        {"eval.hit_rate": 0.90},
        {"eval.spearman": 0.80},
        {"eval.citation_coverage": 0.80},
        {"eval.gold_agreement": 0.7857},     # Gold 两例翻转
        {"eval.gold_kappa": 0.60},
        {"eval.violation_rate": 0.06},
        {"eval.calibration_error": 0.30},
        {"eval.hallucination_rate_approx": 0.10},
    ]
    triggered = 0
    for d in drifted:
        now = {**BASELINE_CANONICAL, **d}
        alerts = automation.detect_drift(BASELINE_CANONICAL, now)
        triggered += bool(alerts)
        key = next(iter(d))
        assert any(a["metric"] == key for a in alerts), f"{key} 未触发"
    assert triggered == len(drifted)


def test_drift_single_gold_flip_warn_not_critical():
    # 单例翻转 Δ=0.0714 < warn 0.08 且未破地板 → 不告警（噪声容忍）
    now = {**BASELINE_CANONICAL, "eval.gold_agreement": 0.8571}
    assert automation.detect_drift(BASELINE_CANONICAL, now) == []
    # 连续两轮 warn 升级 critical
    now2 = {**BASELINE_CANONICAL, "retrieval.recall_at_5": 0.9286}
    first = automation.detect_drift(BASELINE_CANONICAL, now2)
    assert first and first[0]["severity"] == "warn"
    second = automation.detect_drift(BASELINE_CANONICAL, now2,
                                     prev_alert_metrics={"retrieval.recall_at_5"})
    assert second[0]["severity"] == "critical"
    assert any("连续" in r for r in second[0]["reasons"])


def test_selection_distribution_drift():
    base = {"go": 11, "watch": 5, "no_go": 1, "insufficient_data": 0}
    same = automation.selection_distribution_drift(base, dict(base))
    assert same["severity"] is None and same["tvd"] == 0.0
    degraded = automation.selection_distribution_drift(
        base, {"go": 1, "watch": 15, "no_go": 1, "insufficient_data": 0})
    assert degraded["severity"] == "critical" and degraded["tvd"] >= 0.5
    mild = automation.selection_distribution_drift(
        base, {"go": 8, "watch": 8, "no_go": 1, "insufficient_data": 0})
    assert mild["severity"] == "warn"


def test_nightly_eval_drift_end_to_end(client, monkeypatch):
    first = automation.run_once("nightly_eval")
    assert first["status"] == "success"
    second = automation.run_once("nightly_eval")
    assert second["detail"]["drift_alerts"] == [], "同配置重跑不应误报"
    assert second["detail"]["selection_distribution"]["n"] == 17
    # 真实降级：关 Rewrite+重排序的检索评估（实测 Recall 0.9286）
    from app.services import knowledge
    real_eval = knowledge.evaluate_retrieval
    monkeypatch.setattr(knowledge, "evaluate_retrieval",
                        lambda k=5, **kw: real_eval(k=k, use_rewrite=False, use_rerank=False))
    third = automation.run_once("nightly_eval")
    metrics_hit = {a["metric"] for a in third["detail"]["drift_alerts"]}
    assert "retrieval.recall_at_5" in metrics_hit, third["detail"]["drift_alerts"]
    drift_api = client.get("/api/automation/drift").json()
    assert drift_api["alert_summary"]["total"] >= 1
    assert "retrieval.recall_at_5" in drift_api["thresholds"]


# ---------------- 2. 入集去重 ----------------

def test_dedup_quality_precision_recall():
    result = run_dedup_stream()
    assert result["total"] == 33
    assert result["precision"] >= 0.95, result
    assert result["recall"] >= 0.90, result


def test_dedup_entity_swap_and_category_veto():
    pool, _ = dedup_samples()
    trap = automation.dedup_decision(
        "analysis", _analysis_case("宠物饮水机现在入场晚不晚",
                                   ["evidence_insufficient", "data_quality"]), pool)
    assert trap["duplicate"] is False
    assert "entity_swap" in trap["reason"]
    cat = automation.dedup_decision(
        "support", {"text": "包裹到哪了，我的快递三天没更新了", "category": "complaint"}, pool)
    assert cat["duplicate"] is False


def test_failure_intake_same_batch_dedup(client, monkeypatch, tmp_path):
    """同批多条同案例分析只入集一次（旧实现 31 条重复的回归锁定）。"""
    from app import db
    from app.agents.analysis_graph import run_analysis
    from tests.fakes import FakeProvider, install_fake
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    for _ in range(3):
        run_analysis("宠物喂食器能做吗", "both")
    # 把三条分析都置为 failed 触发入集（同 question 同 issue 集）
    for a in db.list_analyses(limit=10):
        a["status"] = "failed"
        db.save_analysis(a["id"], a.get("question"), a.get("market", "both"),
                         "failed", a.get("parent_id"), a,
                         a.get("created_at") or automation._now(), automation._now())
    monkeypatch.setattr(automation, "CANDIDATES_PATH", tmp_path / "candidates.jsonl")
    out = automation.run_once("failure_intake")
    assert out["status"] == "success"
    import json as _json
    lines = [_json.loads(l) for l in (tmp_path / "candidates.jsonl")
             .read_text(encoding="utf-8").splitlines() if l.strip()]
    analysis_lines = [l for l in lines if l["kind"] == "analysis"]
    assert len(analysis_lines) == 1, f"同批重复入集：{len(analysis_lines)} 条"
    assert out["detail"]["deduped"] >= 2
    out2 = automation.run_once("failure_intake")
    assert out2["detail"]["added"] == 0


# ---------------- 3. 提案门禁 ----------------

def test_proposal_gate_good_bad_samples():
    good, bad = gate_samples()
    passed = sum(1 for p, ctx in good
                 if automation.evaluate_proposal_gate(p, ctx)["passed"])
    assert passed == len(good), f"好提案通过 {passed}/{len(good)}"
    blocked, rule_hits = 0, {}
    for p, ctx, target in bad:
        gate = automation.evaluate_proposal_gate(p, ctx)
        if not gate["passed"]:
            blocked += 1
            failed_rules = {c["rule"] for c in gate["checks"] if not c["passed"]}
            assert target in failed_rules, f"目标规则 {target} 未拦截：{failed_rules}"
            for r in failed_rules:
                rule_hits[r] = rule_hits.get(r, 0) + 1
    assert blocked == len(bad), f"坏提案拦截 {blocked}/{len(bad)}"


def test_proposal_gate_end_to_end_blocked_not_pending(client, monkeypatch):
    from app import db
    from app.agents.analysis_graph import run_analysis
    from tests.fakes import FakeProvider, install_fake
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    run_analysis("宠物喂食器能做吗", "both")  # 单次：模式 count=1 且无 high → 应拦截
    out = automation.run_once("evolution_proposals")
    assert out["status"] == "success"
    assert out["detail"]["blocked_proposals"], "单次证据提案应被门禁拦截"
    blocked = db.list_proposals(status="gate_blocked")
    assert blocked and all(p["detail"]["gate"]["blocked_reasons"] for p in blocked)
    # 再跑一次同题分析：证据累积到 2 → 通过门禁进 pending
    run_analysis("宠物喂食器能做吗", "both")
    out2 = automation.run_once("evolution_proposals")
    assert out2["detail"]["created_proposals"], "证据达标后应生成 pending 提案"
    pending = db.list_proposals(status="pending")
    assert pending and all(p["detail"]["gate"]["passed"] for p in pending)
    stats = client.get("/api/automation/proposals/gate-stats").json()
    assert stats["by_status"]["gate_blocked"] >= 1
    assert "evidence_volume" in stats["gate_block_rule_distribution"]


def test_draft_playbook_steps_generation():
    for pattern in ("evidence_insufficient", "survivor_bias",
                    "price_band_misread", "caliber_mismatch"):
        steps = automation.draft_playbook_steps(automation.SUGGESTED_FIXES[pattern])
        assert len(steps) >= 2, (pattern, steps)


# ---------------- 4. 回放完整性与五指标 ----------------

def test_verify_replay_detects_broken_trace(client):
    from app import observability
    ctx = observability.start_trace("run-broken-1", name="x")
    ctx.event("tool_call", "Scout", {"tool": "t"}, node="gather", duration_ms=5)
    # 不 end：缺终局事件
    v = observability.verify_replay("run-broken-1")
    assert v["completeness"] < 1.0
    assert any("has_terminal" in i for i in v["issues"])
    missing = observability.verify_replay("run-nonexistent-xyz")
    assert missing["completeness"] < 1.0 and missing["total"] == 0


def test_replay_integrity_across_domain_flows(client, monkeypatch):
    """九域代表运行复测：分析（市场洞察/数据分析）、团队（Agent 团队中心/
    客户中心）、Pipeline（商品中心/营销中心）、评估运行（数据分析）。"""
    from app import observability
    from tests.fakes import FakeProvider, install_fake
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    run_ids = []
    for q in ("宠物智能喂食器现在入场晚不晚", "车载吸尘器值得做吗", "露营灯能做吗"):
        r = client.post("/api/analysis/start", json={"question": q, "market": "both"})
        assert r.status_code == 200
        run_ids.append(r.json()["id"])
    t = client.post("/api/team/run", json={"goal": "帮我处理一个退货客服工单", "market": "all"})
    assert t.status_code == 200
    tid = t.json()["run_id"]
    rr = client.post(f"/api/team/runs/{tid}/resume", json={"decision": "approve"})
    assert rr.status_code == 200
    run_ids.append(tid)
    p = client.post("/api/pipeline/start",
                    json={"category": "宠物喂食器", "market": "domestic", "budget_cny": 10000}).json()
    for gate in ("selection_go", "listing_final", "launch_plan"):
        p = client.post(f"/api/pipeline/{p['id']}/approve",
                        json={"gate": gate, "decision": "approve"}).json()
    assert p["status"] == "completed"
    run_ids.append(p["id"])
    from app.eval import runner
    rep = runner.run_eval(suites=["selection"], persist=True)
    run_ids.append(rep["run_id"])

    report = observability.replay_integrity_report(run_ids)
    assert report["runs"] == 6
    # 分析与评估运行回放完整；团队/Pipeline 事件无 duration_ms（graph 层
    # 未写耗时，属回放复测发现的覆盖缺口，见证据报告），其完整度为 8/9。
    by_id = {r["run_id"]: r for r in report["per_run"]}
    for aid in run_ids[:3] + [rep["run_id"]]:
        assert by_id[aid]["completeness"] == 1.0, by_id[aid]
    assert report["complete_runs"] >= 4, report["per_run"]
    assert report["per_check_pass_rate"]["seq_contiguous"] == 1.0
    assert report["per_check_pass_rate"]["has_terminal"] == 1.0
    assert report["per_check_pass_rate"]["five_metrics_present"] == 1.0
    agg = report["five_metrics_aggregate"]
    assert agg["runs"] == 6
    assert agg["success_rate"] == 1.0
    assert agg["cost_usd_per_run_avg"] == 0.0
    assert agg["latency_p95_ms"] is not None
    for run in report["per_run"]:
        assert run["metrics"] is not None
    analysis_latency = [by_id[a]["metrics"]["latency_ms"]["samples"] for a in run_ids[:3]]
    assert all(s > 0 for s in analysis_latency)
