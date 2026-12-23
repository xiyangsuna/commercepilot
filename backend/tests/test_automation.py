import json
from app import automation, db
from app.agents.analysis_graph import run_analysis
from tests.fakes import FakeProvider, install_fake


def test_hotspot_scan_real_run_logs_and_report(client):
    out = automation.run_once("hotspot_scan")
    assert out["status"] == "success" and out["id"]
    logs = db.list_automation_logs(task="hotspot_scan")
    assert logs and logs[0]["status"] == "success"
    assert logs[0]["started_at"] and logs[0]["finished_at"]
    reports = db.list_reports(kind="daily")
    assert reports and "每日运营报告" in reports[0]["markdown"]


def test_nightly_eval_records_trend_or_skipped(client):
    out = automation.run_once("nightly_eval")
    assert out["status"] in ("success", "skipped")
    if out["status"] == "skipped":
        assert "缺席" in out["detail"]["reason"]
    hist = db.list_eval_metrics()
    assert any(h["source"] == "retrieval" for h in hist)
    assert db.list_automation_logs(task="nightly_eval")


def test_source_health_logs_degraded(client, monkeypatch):
    out = automation.run_once("source_health", refresh=False)
    assert out["status"] == "success"
    assert "by_status" in out["detail"] and "degraded_sources" in out["detail"]
    assert db.list_automation_logs(task="source_health")


def test_failure_intake_and_proposals(client, monkeypatch, tmp_path):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    # 造一次带未决质疑的分析 + 一张被驳回工单
    result = run_analysis("宠物喂食器能做吗", "both")
    t = db.list_tickets()[0]
    t["status"] = "rejected"
    db.save_ticket(t)
    monkeypatch.setattr(automation, "CANDIDATES_PATH", tmp_path / "candidates.jsonl")
    out = automation.run_once("failure_intake")
    assert out["status"] == "success"
    lines = [json.loads(l) for l in (tmp_path / "candidates.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert lines, "失败入集应产出候选用例"
    for c in lines:
        assert set(c) >= {"id", "source", "case", "created_at", "status"}
        assert c["status"] == "pending"
    # 去重：再跑一次不重复追加
    out2 = automation.run_once("failure_intake")
    assert out2["detail"]["added"] == 0

    # 提案质量门禁（deep2-automation）：单次证据（count=1 且无 high）先被拦截
    prop_out = automation.run_once("evolution_proposals")
    assert prop_out["status"] == "success"
    assert prop_out["detail"]["blocked_proposals"], "单次证据提案应被门禁拦截"
    assert db.list_proposals(status="gate_blocked")
    # 证据累积到 2 次后过门禁进 pending
    run_analysis("宠物喂食器能做吗", "both")
    prop_out = automation.run_once("evolution_proposals")
    assert prop_out["status"] == "success"
    props = db.list_proposals(status="pending")
    assert props, "失败模式挖掘应产出提案"
    p = props[0]
    assert p["auto_eval"] and "recall_at_5" in p["auto_eval"]
    # 双门禁：人工决策后状态变更，不可重复决策
    assert db.decide_proposal(p["id"], "approved", "tester", "2026-12-13T00:00:00+00:00")
    assert db.get_proposal(p["id"])["status"] == "approved"
    assert not db.decide_proposal(p["id"], "rejected", "tester", "2026-12-13T00:00:00+00:00")
    assert db.list_automation_logs(task="evolution_proposals")


def test_failed_task_logs_failure_not_silent(client, monkeypatch):
    def boom(**kw):
        raise RuntimeError("boom")
    monkeypatch.setitem(automation._RUNNERS, "hotspot_scan", boom)
    out = automation.run_once("hotspot_scan")
    assert out["status"] == "failed" and "boom" in out["detail"]["error"]
    assert db.list_automation_logs(task="hotspot_scan")[0]["status"] == "failed"


def test_analysis_reports_auto_generate_and_export(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    result = run_analysis("宠物喂食器能做吗", "both")
    out = automation.run_once("analysis_reports")
    assert out["status"] == "success" and out["detail"]["generated_count"] >= 1
    rid = f"analysis-report-{result['id']}"
    assert rid in out["detail"]["generated"]
    exp = client.get(f"/api/automation/reports/{rid}/export")
    assert exp.status_code == 200
    md = exp.json()["markdown"]
    for section in ("## 结论", "## 置信度", "## 证据链", "## 反方证据与未决质疑",
                    "## 敏感度分析", "## 下一步行动"):
        assert section in md
    assert "价格敏感度" in md and "演示数据占比" in md
    # 幂等：第二轮不重复生成
    out2 = automation.run_once("analysis_reports")
    assert out2["detail"]["generated_count"] == 0
    # 按需生成端点
    one = client.post(f"/api/automation/report/{result['id']}")
    assert one.status_code == 200 and one.json()["report_id"] == rid
    assert client.post("/api/automation/report/ana-nonexistent").status_code == 404


def test_task_switches_gate_scheduler(client, monkeypatch):
    import asyncio
    # 默认配置包：AUTOMATION_ENABLED 未设置时默认开启；显式 0 才关闭。
    monkeypatch.delenv("AUTOMATION_ENABLED", raising=False)
    assert automation.automation_enabled() is True
    monkeypatch.setenv("AUTOMATION_ENABLED", "0")
    assert automation.start_scheduler_sync()["started"] is False
    monkeypatch.setenv("AUTOMATION_ENABLED", "1")
    monkeypatch.setenv("AUTOMATION_HOTSPOT_SCAN", "0")
    assert automation.task_enabled("hotspot_scan") is False
    assert automation.task_enabled("nightly_eval") is True

    async def _start_stop():
        sch = automation.AutomationScheduler()
        res = await sch.start()
        await sch.stop()
        return res
    res = asyncio.run(_start_stop())
    assert "hotspot_scan" in res["disabled_tasks"]
    assert "hotspot_scan" not in res["tasks"]
    assert "analysis_reports" in res["tasks"]
    logs = client.get("/api/automation/logs").json()
    assert logs["task_enabled"]["hotspot_scan"] is False


def test_decision_sweep_scheduled_task_and_failure_isolation(client, monkeypatch):
    """M2 sweep 挂载现有 automation 调度：独立周期/开关，失败隔离落日志。"""
    assert "decision_sweep" in automation.TASKS
    assert automation.task_interval("decision_sweep") == 6 * 3600
    monkeypatch.setenv("AUTOMATION_DECISION_SWEEP", "0")
    assert automation.task_enabled("decision_sweep") is False
    monkeypatch.delenv("AUTOMATION_DECISION_SWEEP")
    assert automation.task_enabled("decision_sweep") is True
    # 真跑一轮（空库亦诚实计数）并落 automation_logs
    out = automation.run_once("decision_sweep")
    assert out["status"] == "success"
    assert set(out["detail"]) >= {"checked", "verified", "falsified",
                                  "still_pending", "expired", "errors"}
    assert db.list_automation_logs(task="decision_sweep")
    # 失败隔离：sweep 本体抛错 → run_once 落 failed，不向调度器冒泡
    from app import decision_records
    def _boom(**kw):
        raise RuntimeError("sweep boom")
    monkeypatch.setattr(decision_records, "sweep_due_outcomes", _boom)
    out2 = automation.run_once("decision_sweep")
    assert out2["status"] == "failed" and "sweep boom" in out2["detail"]["error"]
    # 其余任务不受影响
    assert automation.run_once("source_health", refresh=False)["status"] == "success"
    health = client.get("/api/health").json()
    assert health["automation"]["decision_sweep"] is True
