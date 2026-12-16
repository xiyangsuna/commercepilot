"""自我更新流水线（线 B）测试：评分规则/状态机/沙箱隔离/审批门/
借用清单写入与回滚/API 权限。GitHub 与沙箱外部调用全部以假件注入，
真实侦察证据见 backend/evidence/agent-ux/self-update/。"""
import pytest

from app.self_update import integrator, proposals as prop_mod, sandbox, service, store
from app.self_update.scoring import score_candidate


def _repo(**kw):
    base = {"full_name": "acme/agent-tool", "description": "agent tools mcp sdk",
            "html_url": "https://github.com/acme/agent-tool", "stars": 6000,
            "forks": 300, "open_issues": 40, "license_spdx": "MIT",
            "pushed_at": "2999-01-01T00:00:00Z", "language": "Python",
            "topics": ["agent", "mcp"], "archived": False, "fork": False,
            "owner_type": "Organization", "default_branch": "main"}
    base.update(kw)
    return base


# ---- 评分规则 ---------------------------------------------------------------

def test_scoring_permissive_active_scores_high():
    s = score_candidate(_repo(), "tools")
    assert s["license"] == 25 and s["activity"] == 25
    assert s["total"] >= 70 and s["risk_level"] == "low"
    assert not s["requires_manual_license_confirm"]


def test_scoring_gpl_red_flag():
    s = score_candidate(_repo(license_spdx="GPL-3.0"), "tools")
    assert s["license"] == 0 and s["risk_level"] == "high"
    assert "copyleft_red" in s["flags"]
    assert s["requires_manual_license_confirm"]


def test_scoring_archived_and_stale():
    s = score_candidate(_repo(archived=True, pushed_at="2020-01-01T00:00:00Z"),
                        "tools")
    assert s["activity"] == 0 and "archived" in s["flags"]
    assert s["risk_level"] == "high"


def test_scoring_install_script_and_deps_deduct():
    s = score_candidate(_repo(), "tools",
                        tree_names=["install.sh", "README.md"], dep_count=40)
    assert s["security"] <= 20 - 6 - 5
    assert "has_install_script" in s["flags"]


def test_scoring_unknown_license_needs_manual_confirm():
    s = score_candidate(_repo(license_spdx=""), "tools")
    assert s["license"] == 5 and s["requires_manual_license_confirm"]


# ---- 状态机与审批门 -----------------------------------------------------------

def _make_proposal(status="candidate", sandbox_passed=True, repo="tkem/cachetools"):
    cand = {"repo_full_name": repo, "category": "tools", "stars": 2500,
            "forks": 100, "open_issues": 10, "license": "MIT",
            "pushed_at": "2999-01-01T00:00:00Z", "language": "Python",
            "description": "cache tools", "html_url": "https://x",
            "score": score_candidate(_repo(full_name=repo), "tools"),
            "already_integrated": False}
    run_id = store.create_run("test")
    cand["id"] = store.add_candidate(run_id, cand)
    cand["score"] = cand["score"]
    pid = store.create_proposal(
        {**cand, "risk_level": cand["score"]["risk_level"],
         "flags": cand["score"]["flags"]},
        prop_mod.build_card({**cand, "risk_level": cand["score"]["risk_level"],
                             "flags": cand["score"]["flags"]}))
    if sandbox_passed:
        store.update_proposal(pid, sandbox={"passed": True, "mode": "package_probe",
                                            "package": "cachetools",
                                            "version": "5.5.2", "steps": [],
                                            "summary": "ok"})
    if status != "candidate":
        store.update_proposal(pid, status=status)
    return pid


def test_state_machine_illegal_transition():
    pid = _make_proposal()
    p = store.get_proposal(pid)
    with pytest.raises(ValueError):
        prop_mod.transition(p, "integrated")  # candidate 不得直达 integrated


def test_approval_gate_blocks_unapproved_integration():
    pid = _make_proposal(status="pending_approval")
    with pytest.raises(ValueError, match="审批门"):
        integrator.integrate(pid, "tester", pip_install=False)


def test_approve_requires_pending_approval():
    pid = _make_proposal(status="candidate")
    with pytest.raises(ValueError):
        service.approve_proposal(pid, "tester")


def test_full_loop_approve_integrate_regression_pass(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text("fastapi\n", encoding="utf-8")
    borrow = tmp_path / "borrow-list.md"
    borrow.write_text("# 借用清单\n", encoding="utf-8")
    monkeypatch.setattr(integrator, "REQUIREMENTS", req)
    monkeypatch.setattr(integrator, "BORROW_LIST", borrow)
    pid = _make_proposal(status="pending_approval")
    service.approve_proposal(pid, "tester", "ok")
    out = integrator.integrate(
        pid, "tester", pip_install=False,
        regression_runner=lambda: {"passed": True, "exit_code": 0,
                                   "tests": ["x"], "duration_s": 0.1,
                                   "output_tail": "1 passed"})
    assert out["status"] == "integrated"
    assert "cachetools==5.5.2" in req.read_text(encoding="utf-8")
    assert "tkem/cachetools" in borrow.read_text(encoding="utf-8")
    assert store.get_proposal(pid)["status"] == "integrated"
    # 人工回滚移除登记
    integrator.rollback(pid, "tester")
    assert "cachetools" not in req.read_text(encoding="utf-8")
    assert "tkem/cachetools" not in borrow.read_text(encoding="utf-8")
    assert store.get_proposal(pid)["status"] == "rolled_back"


def test_regression_failure_auto_rollbacks(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text("fastapi\n", encoding="utf-8")
    borrow = tmp_path / "borrow-list.md"
    borrow.write_text("# 借用清单\n", encoding="utf-8")
    monkeypatch.setattr(integrator, "REQUIREMENTS", req)
    monkeypatch.setattr(integrator, "BORROW_LIST", borrow)
    pid = _make_proposal(status="pending_approval")
    service.approve_proposal(pid, "tester")
    out = integrator.integrate(
        pid, "tester", pip_install=False,
        regression_runner=lambda: {"passed": False, "exit_code": 1,
                                   "tests": ["x"], "duration_s": 0.1,
                                   "output_tail": "1 failed"})
    assert out["status"] == "rolled_back"
    assert "cachetools" not in req.read_text(encoding="utf-8")
    recs = [r for r in store.list_integrations() if r["proposal_id"] == pid]
    assert recs and recs[0]["status"] == "rolled_back"


def test_sandbox_failed_proposal_cannot_integrate():
    pid = _make_proposal(status="approved", sandbox_passed=False)
    store.update_proposal(pid, sandbox={"passed": False, "summary": "boom"})
    with pytest.raises(ValueError, match="沙箱"):
        integrator.integrate(pid, "tester", pip_install=False)


# ---- 沙箱隔离 -----------------------------------------------------------------

def test_sandbox_env_whitelist_excludes_secrets(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    from pathlib import Path
    env = sandbox._sandbox_env(Path("/tmp/sbx"))
    assert "DATABASE_URL" not in env and "OPENAI_API_KEY" not in env
    assert env["HOME"] == "/tmp/sbx" and env["PYTHONNOUSERSITE"] == "1"


def test_sandbox_timeout_kills_process(tmp_path):
    import sys
    from pathlib import Path
    res = sandbox._run([sys.executable, "-c", "import time; time.sleep(30)"],
                       cwd=Path(tmp_path), env=sandbox._sandbox_env(Path(tmp_path)),
                       timeout=1)
    assert res["timed_out"] is True and res["exit_code"] == -9


def test_sandbox_static_probe_no_code_execution(monkeypatch):
    monkeypatch.setattr(sandbox.gh, "get_repo",
                        lambda r: {"default_branch": "main"})
    monkeypatch.setattr(sandbox.gh, "top_tree_names",
                        lambda r, b="main": ["LICENSE", "tests", "install.sh"])
    res = sandbox.run_sandbox("unknown/repo")
    assert res["mode"] == "static_probe" and res["passed"] is False  # 安装脚本标红


# ---- 配置与 API ----------------------------------------------------------------

def test_config_defaults_auto_integrate_off():
    cfg = store.get_config()
    assert cfg["auto_integrate"] is False
    assert cfg["period_days"] == 7


def test_card_states_problem_and_integration():
    cand = {"repo_full_name": "mem0ai/mem0", "category": "memory",
            "stars": 30000, "license": "Apache-2.0",
            "pushed_at": "2999-01-01T00:00:00Z", "open_issues": 100,
            "description": "memory layer", "score": {"total": 80, "license": 25,
            "activity": 25, "fit": 15, "security": 15, "reasons": {}},
            "risk_level": "low", "flags": []}
    card = prop_mod.build_card(cand)
    assert "缺口" in card["problem"] and card["integration"]["steps"]
    assert card["rollback"]["steps"] and card["replaces"]
    assert card["capability_summary"]


def test_api_admin_overview(client):
    resp = client.get("/api/admin/self-update/overview")
    assert resp.status_code == 200
    assert resp.json()["config"]["auto_integrate"] is False


def test_api_operator_forbidden_but_summary_ok(operator_client):
    assert operator_client.get(
        "/api/admin/self-update/overview").status_code == 403
    summary = operator_client.get("/api/self-update/summary")
    assert summary.status_code == 200
    assert "recent_capabilities" in summary.json()


def test_api_config_roundtrip(client):
    resp = client.put("/api/admin/self-update/config",
                      json={"period_days": 14, "auto_integrate": False})
    assert resp.status_code == 200
    assert resp.json()["config"]["period_days"] == 14
