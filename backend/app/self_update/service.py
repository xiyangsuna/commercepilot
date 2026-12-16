"""自我更新流水线编排：侦察 → 提案 → 沙箱 → 审批门 → 集成/回滚。

一轮 cycle（定时或管理端手动触发）：
1. 按启用类别跑 GitHub 搜索 + 观察清单必评，真实数据落候选表；
2. 每类取最高分且未集成的候选（≥ proposal_min_score）生成提案卡；
3. 对新提案跑沙箱（上限 max_sandbox_per_run），通过 → pending_approval；
4. 自动集成策略开启且低风险+沙箱全绿+分数达标 → 自动审批并集成
   （默认关闭）；否则等待管理端人工审批。
"""
from __future__ import annotations

import logging

from . import github_client as gh
from . import integrator, sandbox as sandbox_mod, store
from . import proposals as prop_mod
from .scoring import (CATEGORIES, KNOWN_INTEGRATED, NPM_PACKAGES,
                      PYPI_PACKAGES, WATCHLIST, score_candidate)

logger = logging.getLogger("commercepilot.self_update")


def _dep_count(repo_full: str) -> int | None:
    if repo_full in PYPI_PACKAGES:
        return gh.pypi_meta(PYPI_PACKAGES[repo_full]).get("dep_count")
    if repo_full in NPM_PACKAGES:
        return gh.npm_meta(NPM_PACKAGES[repo_full]).get("dep_count")
    return None


def run_scout(trigger_kind: str = "manual", *,
              with_sandbox: bool = True) -> dict:
    cfg = store.get_config()
    run_id = store.create_run(trigger_kind)
    detail = {"categories": {}, "errors": [], "proposals_created": [],
              "sandbox_results": [], "auto_integrated": [],
              "cache_backend": gh.CACHE_BACKEND,
              "rate_limit": gh.rate_limit()}
    try:
        integrated = store.integrated_repos() | set(KNOWN_INTEGRATED)
        candidates: list[dict] = []
        for category in cfg["categories"]:
            cat = CATEGORIES.get(category)
            if not cat:
                continue
            found: dict[str, dict] = {}
            try:
                for repo in gh.search_repos(cat["query"], per_page=5):
                    found[repo["full_name"]] = repo
            except gh.GitHubError as exc:
                detail["errors"].append(f"{category} 搜索失败：{exc}")
            for repo_full, repo_cat in WATCHLIST.items():
                if repo_cat != category or repo_full in found:
                    continue
                try:
                    found[repo_full] = gh.get_repo(repo_full)
                except gh.GitHubError as exc:
                    detail["errors"].append(f"{repo_full} 拉取失败：{exc}")
            scored = []
            ranked = sorted(found.values(),
                            key=lambda r: r.get("stars") or 0, reverse=True)
            for idx, repo in enumerate(ranked):
                # tree 拉取耗 GitHub 限流：仅观察清单与每类前 2 名做安装脚本核查
                tree = (gh.top_tree_names(repo["full_name"],
                                          repo.get("default_branch") or "main")
                        if repo["full_name"] in WATCHLIST or idx < 2 else None)
                score = score_candidate(repo, category, tree_names=tree,
                                        dep_count=_dep_count(repo["full_name"]))
                cand = {"repo_full_name": repo["full_name"],
                        "category": category, "stars": repo["stars"],
                        "forks": repo["forks"],
                        "open_issues": repo["open_issues"],
                        "license": repo["license_spdx"],
                        "pushed_at": repo["pushed_at"],
                        "language": repo["language"],
                        "description": repo["description"],
                        "html_url": repo["html_url"], "score": score,
                        "already_integrated": repo["full_name"] in integrated}
                cand["id"] = store.add_candidate(run_id, cand)
                scored.append(cand)
                candidates.append(cand)
            detail["categories"][category] = {
                "label": cat["label"], "candidates": len(scored),
                "top": max((c["repo_full_name"] for c in scored),
                           key=lambda r: next(c["score"]["total"]
                                              for c in scored
                                              if c["repo_full_name"] == r),
                           default=None)}
        # 每类最高分未集成候选 → 提案卡
        new_proposals = []
        for category in cfg["categories"]:
            pool = [c for c in candidates if c["category"] == category
                    and not c["already_integrated"]
                    and c["score"]["total"] >= cfg["proposal_min_score"]]
            if not pool:
                continue
            best = max(pool, key=lambda c: c["score"]["total"])
            existing = [p for p in store.list_proposals(limit=200)
                        if p["repo_full_name"] == best["repo_full_name"]
                        and p["status"] in ("candidate", "testing",
                                            "pending_approval", "approved",
                                            "integrated")]
            if existing:
                continue
            pid = store.create_proposal(best, prop_mod.build_card(best))
            new_proposals.append(pid)
            detail["proposals_created"].append(
                {"proposal_id": pid, "repo": best["repo_full_name"],
                 "category": category, "score": best["score"]["total"]})
        # 沙箱测试
        if with_sandbox:
            for pid in new_proposals[: cfg["max_sandbox_per_run"]]:
                res = run_sandbox_for_proposal(pid)
                detail["sandbox_results"].append(
                    {"proposal_id": pid, "passed": res.get("passed"),
                     "mode": res.get("mode"), "summary": res.get("summary")})
                # 自动集成策略（默认关）
                if cfg.get("auto_integrate") and res.get("passed"):
                    proposal = store.get_proposal(pid)
                    card = proposal.get("card") or {}
                    score_total = (card.get("scores") or {}).get("total") or 0
                    if (proposal["status"] == "pending_approval"
                            and card.get("risk_level") == "low"
                            and score_total >= cfg["auto_min_score"]
                            and not (card.get("cost_risk") or {}).get(
                                "requires_manual_license_confirm")):
                        approve_proposal(pid, "policy:auto-integrate",
                                         "低风险+沙箱全绿+分数达标，策略自动审批")
                        out = integrator.integrate(pid, "policy:auto-integrate")
                        detail["auto_integrated"].append(
                            {"proposal_id": pid, **out})
        store.finish_run(run_id, "completed", detail)
        return {"run_id": run_id, "status": "completed", "detail": detail}
    except Exception as exc:
        logger.exception("self-update scout failed")
        detail["errors"].append(f"侦察异常：{exc}")
        store.finish_run(run_id, "failed", detail)
        return {"run_id": run_id, "status": "failed", "detail": detail}


def create_proposal_from_candidate(candidate_id: str) -> dict:
    """管理端手动把任一候选提升为提案卡（侦察自动提案之外的补选通道）。"""
    cand = store.get_candidate(candidate_id)
    if not cand:
        raise ValueError("候选不存在")
    if cand.get("already_integrated"):
        raise ValueError("该项目已集成，无需重复提案")
    existing = [p for p in store.list_proposals(limit=200)
                if p["repo_full_name"] == cand["repo_full_name"]
                and p["status"] in ("candidate", "testing",
                                    "pending_approval", "approved",
                                    "integrated")]
    if existing:
        raise ValueError("该仓库已有进行中的提案")
    pid = store.create_proposal(cand, prop_mod.build_card(cand))
    return store.get_proposal(pid)


def run_sandbox_for_proposal(proposal_id: str) -> dict:
    proposal = store.get_proposal(proposal_id)
    if not proposal:
        raise ValueError("提案不存在")
    if proposal["status"] not in ("candidate", "failed", "rolled_back"):
        raise ValueError(f"状态 {proposal['status']} 不可跑沙箱")
    prop_mod.transition(proposal, "testing")
    cfg = store.get_config()
    result = sandbox_mod.run_sandbox(
        proposal["repo_full_name"],
        timeout_s=int(cfg.get("sandbox_timeout_s", 240)))
    store.update_proposal(proposal_id, sandbox=result)
    proposal = store.get_proposal(proposal_id)
    prop_mod.transition(proposal,
                        "pending_approval" if result.get("passed") else "failed")
    return result


def approve_proposal(proposal_id: str, actor: str, note: str = "") -> dict:
    proposal = store.get_proposal(proposal_id)
    if not proposal:
        raise ValueError("提案不存在")
    if proposal["status"] != "pending_approval":
        raise ValueError(f"状态 {proposal['status']} 不可审批"
                         "（须先沙箱通过进入待审批）")
    from datetime import datetime, timezone
    store.update_proposal(
        proposal_id, decided_by=actor,
        decided_at=datetime.now(timezone.utc).isoformat(),
        decision_note=note)
    proposal = store.get_proposal(proposal_id)
    prop_mod.transition(proposal, "approved")
    return store.get_proposal(proposal_id)


def reject_proposal(proposal_id: str, actor: str, note: str = "") -> dict:
    proposal = store.get_proposal(proposal_id)
    if not proposal:
        raise ValueError("提案不存在")
    from datetime import datetime, timezone
    store.update_proposal(
        proposal_id, decided_by=actor,
        decided_at=datetime.now(timezone.utc).isoformat(),
        decision_note=note)
    proposal = store.get_proposal(proposal_id)
    prop_mod.transition(proposal, "rejected")
    return store.get_proposal(proposal_id)


def ops_summary(limit: int = 5) -> dict:
    """运营端摘要：最近集成能力一句话（只看结果，不看治理细节）。"""
    items = []
    for rec in store.list_integrations(limit=20):
        if rec["status"] != "integrated":
            continue
        proposal = store.get_proposal(rec["proposal_id"]) or {}
        card = proposal.get("card") or {}
        items.append({
            "repo": rec["repo_full_name"],
            "capability": card.get("capability_summary")
            or f"新增能力：{rec['repo_full_name']}",
            "integrated_at": rec["created_at"]})
        if len(items) >= limit:
            break
    runs = store.list_runs(limit=1)
    return {"recent_capabilities": items,
            "last_scout_at": runs[0]["finished_at"] if runs else None,
            "pending_proposals": len(store.list_proposals(
                status="pending_approval"))}
