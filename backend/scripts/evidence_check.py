"""模块 B 证据复核脚本（v0.3 收尾）：轨迹回放 / Skill 迷你评估 / 契约计数 /
结构化失败率 / 五指标后端样本。全离线运行（临时 DB + SHOPME_OFFLINE），
产物写入 backend/eval/evidence/，回放样本另存 backend/tests/fixtures/。

用法：../.venv/bin/python scripts/evidence_check.py（在 backend/ 下运行）
任一检查失败以非零码退出。
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_tmp = tempfile.mkdtemp(prefix="cp-evidence-")
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(_tmp) / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(_tmp) / "ckpt.db")
os.environ["SHOPME_OFFLINE"] = "1"
for _k in ("OPENAI_API_KEY", "SHOPME_API_KEY", "SORFTIME_KEY", "SORFTIME_ACCOUNT_SK",
           "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
    os.environ.pop(_k, None)

EVIDENCE_DIR = BACKEND / "eval" / "evidence"
FIXTURE_DIR = BACKEND / "tests" / "fixtures"
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
FIXTURE_DIR.mkdir(parents=True, exist_ok=True)

checks = []


def check(name, ok, detail=""):
    checks.append({"name": name, "pass": bool(ok), "detail": str(detail)})
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return bool(ok)


def main():
    from app import db, observability, structured
    from app.agents import graph, pipeline_graph
    from app.services.knowledge import load_seed_playbooks
    from app.services.support import seed_tickets

    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
    db.init_db()
    load_seed_playbooks()
    seed_tickets()

    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        # ---------- 1. 深度分析轨迹回放 ----------
        r = client.post("/api/analysis/start",
                        json={"question": "宠物智能喂食器现在入场晚不晚", "market": "both"})
        assert r.status_code == 200, r.text
        analysis = r.json()
        aid = analysis["id"]
        rep = observability.replay(aid)
        types = [e["event_type"] for e in rep["events"]]
        nodes = {e["node"] for e in rep["events"]}
        seqs = [e["seq"] for e in rep["events"]]
        check("analysis_replay_has_events", rep["total"] > 0, f"total={rep['total']}")
        check("analysis_replay_nodes", {"gather", "analyze"} <= nodes, f"nodes={sorted(nodes)}")
        check("analysis_replay_tool_calls", "tool_call" in types,
              f"tool_calls={types.count('tool_call')}")
        check("analysis_replay_structured_events", "structured_output" in types,
              f"structured_events={types.count('structured_output')}")
        check("analysis_replay_seq_monotonic", seqs == sorted(seqs) and len(seqs) == len(set(seqs)))
        check("analysis_replay_trace_id", rep["trace_id"] == aid, f"trace_id={rep['trace_id']}")
        api_trace = client.get(f"/api/analysis/{aid}/trace").json()
        check("analysis_trace_api_consistent", api_trace["total"] == rep["total"],
              f"api={api_trace['total']} replay={rep['total']}")

        # ---------- 五指标后端样本 ----------
        m = rep["metrics"]
        five = ("success_rate", "hallucination_rate_approx", "latency_ms",
                "cost_usd_per_run", "structured_validation_failure_rate")
        check("five_metrics_present", all(k in m for k in five))
        check("five_metrics_real", m["success_rate"] == 1.0 and m["structured_attempts"] > 0
              and m["latency_ms"]["samples"] > 0 and m["cost_usd_per_run"] == 0.0,
              f"success={m['success_rate']} hall={m['hallucination_rate_approx']} "
              f"p50={m['latency_ms']['p50']} p95={m['latency_ms']['p95']} "
              f"cost={m['cost_usd_per_run']} sFailRate={m['structured_validation_failure_rate']} "
              f"sAttempts={m['structured_attempts']}")
        check("analysis_response_metrics_match",
              analysis["metrics"]["structured_attempts"] == m["structured_attempts"])

        # ---------- 2. 团队审批事件回放 ----------
        d = client.post("/api/team/run",
                        json={"goal": "帮我处理一个退货客服工单", "market": "all"}).json()
        check("team_awaiting_approval", d["status"] == "awaiting_approval", d["status"])
        trep = observability.replay(d["run_id"])
        ttypes = [e["event_type"] for e in trep["events"]]
        check("team_approval_requested_in_trace", "approval_requested" in ttypes, f"types={ttypes}")
        rr = client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision": "approve"})
        assert rr.status_code == 200, rr.text
        trep = observability.replay(d["run_id"])
        ttypes = [e["event_type"] for e in trep["events"]]
        check("team_approval_decided_in_trace",
              "approval_decided" in ttypes and "run_completed" in ttypes, f"types={ttypes}")

        # ---------- 3. Pipeline 三审批门回放 ----------
        from tests.fakes import FakeProvider
        # 无 pytest monkeypatch：手动注入假源（与 tests.fakes.install_fake 同路径）
        from app.sources import domestic_price
        _orig_providers = domestic_price.PROVIDERS
        domestic_price.PROVIDERS = [FakeProvider(mode="rich")]
        try:
            p = client.post("/api/pipeline/start",
                            json={"category": "宠物喂食器", "market": "domestic",
                                  "budget_cny": 10000}).json()
            pid = p["id"]
            for gate in ("selection_go", "listing_final", "launch_plan"):
                p = client.post(f"/api/pipeline/{pid}/approve",
                                json={"gate": gate, "decision": "approve"}).json()
        finally:
            domestic_price.PROVIDERS = _orig_providers
        check("pipeline_completed", p["status"] == "completed", p["status"])
        prep = observability.replay(pid)
        ptypes = [e["event_type"] for e in prep["events"]]
        check("pipeline_approval_events",
              ptypes.count("approval_requested") == 3 and ptypes.count("approval_decided") == 3,
              f"requested={ptypes.count('approval_requested')} decided={ptypes.count('approval_decided')}")
        check("pipeline_artifacts_in_trace", "artifact_saved" in ptypes,
              f"artifacts={ptypes.count('artifact_saved')}")

        # ---------- 4. Skill 注册表迷你评估（四技能 × 两轮可复现） ----------
        from app.skills_registry import list_skills, load_skill, run_skill_eval
        names = [i["name"] for i in list_skills() if i["valid"]]
        check("four_skills_registered", len(names) == 4, f"skills={names}")
        round1 = {n: run_skill_eval(load_skill(n)) for n in names}
        round2 = {n: run_skill_eval(load_skill(n)) for n in names}
        skill_results = {}
        for n in names:
            a, b = round1[n], round2[n]
            repro = (a["passed"] == b["passed"]
                     and [d["status"] for d in a["details"]] == [d["status"] for d in b["details"]])
            skill_results[n] = {**a, "reproducible": repro}
            check(f"skill_eval_{n}", a["passed"] == a["total"] == 3 and a["skipped"] == 0 and repro,
                  f"{a['passed']}/{a['total']} skipped={a['skipped']} reproducible={repro}")

        # ---------- 5. 结构化失败率：故意不合规 ----------
        before = structured.get_metrics().get("Claim", {"total": 0, "first_failures": 0})
        bad = {"kind": "price_band", "agent": "Brand", "text": "价格带结论",
               "evidence_ids": "ev-1"}
        sr = structured.validate_and_repair(bad, structured.Claim, schema_name="Claim")
        after = structured.get_metrics()["Claim"]
        check("structured_bad_repaired", sr.ok and sr.repaired and sr.attempts == 2,
              f"attempts={sr.attempts} repaired={sr.repaired}")
        check("structured_failure_counted",
              after["first_failures"] == before["first_failures"] + 1
              and structured.failure_rate("Claim") > 0,
              f"first_failures {before['first_failures']}->{after['first_failures']} "
              f"rate={structured.failure_rate('Claim')}")
        from app.services.metrics import compute_run_metrics
        demo_run = "run-structured-demo"
        db.add_trace(demo_run, 1, "structured_output", "Brand",
                     {"structured": True, "schema": "Claim",
                      "structured_valid": bool(sr.ok and sr.attempts == 1),
                      "final_ok": bool(sr.ok), "repaired": bool(sr.repaired),
                      "attempts": sr.attempts, "claim_kind": "price_band"},
                     datetime.now(timezone.utc).isoformat(), node="analyze")
        dm = compute_run_metrics("generic", demo_run)
        check("structured_failure_in_run_metrics",
              dm["structured_validation_failure_rate"] == 1.0 and dm["structured_failures"] == 1,
              f"rate={dm['structured_validation_failure_rate']}")

        # ---------- 6. 契约测试计数（CI 覆盖核对） ----------
        import tests.test_contract as contract_mod
        contract_tests = [n for n in dir(contract_mod) if n.startswith("test_")]
        check("contract_tests_present", len(contract_tests) >= 11,
              f"count={len(contract_tests)} (CI: python -m pytest backend/tests -q 全量覆盖)")

    # ---------- 产物落盘 ----------
    generated_at = datetime.now(timezone.utc).isoformat()
    replay_sample = {
        "generated_at": generated_at,
        "note": "模块B证据样本：本地 trace 存储回放（与 Langfuse 同 schema）；演示/离线环境生成",
        "analysis": {"run_id": aid, "replay": rep},
        "team": {"run_id": d["run_id"], "replay": trep},
        "pipeline": {"run_id": pid, "replay": prep},
    }
    (EVIDENCE_DIR / "trace_replay_sample.json").write_text(
        json.dumps(replay_sample, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (FIXTURE_DIR / "trace_replay_sample.json").write_text(
        json.dumps({"generated_at": generated_at, "analysis": replay_sample["analysis"]},
                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (EVIDENCE_DIR / "skill_eval_results.json").write_text(
        json.dumps({"generated_at": generated_at, "skills": skill_results},
                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (EVIDENCE_DIR / "structured_failure_demo.json").write_text(
        json.dumps({"generated_at": generated_at,
                    "bad_input": bad,
                    "result": sr.to_dict(),
                    "counters_before": before, "counters_after": after,
                    "failure_rate_claim": structured.failure_rate("Claim"),
                    "run_metrics": dm},
                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (EVIDENCE_DIR / "five_metrics_sample.json").write_text(
        json.dumps({"generated_at": generated_at,
                    "interface": "POST /api/analysis/start 响应 metrics 字段；observability.replay(run_id).metrics；services.metrics.compute_run_metrics('analysis', run_id)",
                    "analysis_run_id": aid, "metrics": m},
                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    summary = {"generated_at": generated_at, "checks": checks,
               "passed": sum(1 for c in checks if c["pass"]), "total": len(checks)}
    (EVIDENCE_DIR / "evidence_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n证据检查 {summary['passed']}/{summary['total']} 通过；产物目录 {EVIDENCE_DIR}")
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
