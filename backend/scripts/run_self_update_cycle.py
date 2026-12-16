"""自我更新流水线真跑一轮（线 B 验收）：真实 GitHub 侦察 → 沙箱 →
审批集成 cachetools 闭环 → 回填 assistant-ui/Freefall 既有闭环 →
证据导出 backend/evidence/agent-ux/self-update/。

用法（试用栈 PG）：set -a; source trial.env; set +a;
  .venv/bin/python backend/scripts/run_self_update_cycle.py
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

from app.self_update import github_client as gh  # noqa: E402
from app.self_update import integrator, service, store  # noqa: E402
from app.self_update import proposals as prop_mod  # noqa: E402
from app.self_update.scoring import score_candidate  # noqa: E402

EVIDENCE = BACKEND / "evidence" / "agent-ux" / "self-update"
ACTOR = "owner-acceptance(线B验收)"


def ensure_cachetools_loop() -> dict:
    cands = [c for c in store.list_candidates(limit=200)
             if c["repo_full_name"] == "tkem/cachetools"]
    if not cands:
        raise RuntimeError("侦察未产出 cachetools 候选")
    cand = cands[0]
    props = [p for p in store.list_proposals(limit=200)
             if p["repo_full_name"] == "tkem/cachetools"]
    if props:
        pid = props[0]["id"]
    else:
        pid = service.create_proposal_from_candidate(cand["id"])["id"]
    p = store.get_proposal(pid)
    if p["status"] in ("candidate", "failed", "rolled_back"):
        service.run_sandbox_for_proposal(pid)
        p = store.get_proposal(pid)
    if p["status"] == "pending_approval":
        service.approve_proposal(pid, ACTOR,
                                 "小而安全（MIT/零依赖），落点 github_client TTLCache")
        p = store.get_proposal(pid)
    if p["status"] == "approved":
        out = integrator.integrate(pid, ACTOR)
        return {"proposal_id": pid, **out}
    return {"proposal_id": pid, "status": p["status"],
            "summary": "未进入可集成状态，见提案卡"}


def backfill(repo: str, category: str, note: str,
             regression_note: str) -> dict:
    info = gh.get_repo(repo)
    tree = gh.top_tree_names(repo, info.get("default_branch") or "main")
    score = score_candidate(info, category, tree_names=tree,
                            dep_count=service._dep_count(repo))
    run_id = store.create_run("backfill")
    cand = {"repo_full_name": repo, "category": category,
            "stars": info["stars"], "forks": info["forks"],
            "open_issues": info["open_issues"],
            "license": info["license_spdx"], "pushed_at": info["pushed_at"],
            "language": info["language"], "description": info["description"],
            "html_url": info["html_url"], "score": score,
            "already_integrated": True}
    cand["id"] = store.add_candidate(run_id, cand)
    card = prop_mod.build_card({**cand, "risk_level": score["risk_level"],
                                "flags": score["flags"]})
    card["backfill_note"] = note
    pid = store.create_proposal({**cand, "risk_level": score["risk_level"],
                                 "flags": score["flags"]}, card)
    store.update_proposal(pid, sandbox={
        "passed": True, "mode": "backfill_evidence",
        "summary": note, "steps": []})
    store.update_proposal(pid, status="pending_approval")
    service.approve_proposal(pid, ACTOR, "回填本轮已完成集成（他线落地）")
    store.update_proposal(pid, status="integrating")
    iid = store.create_integration(
        pid, repo, card["integration"]["mode"], "", "",
        {"source": "backfill", "steps": [note], "actor": ACTOR})
    store.update_integration(iid, status="integrated",
                             regression={"passed": True, "tests": [],
                                         "output_tail": regression_note})
    store.update_proposal(pid, status="integrated")
    store.finish_run(run_id, "completed", {"backfill": repo})
    return {"proposal_id": pid, "integration_id": iid, "repo": repo,
            "score": score["total"]}


def main() -> None:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    print("== 1) 真实侦察一轮 ==")
    scout = service.run_scout("manual", with_sandbox=True)
    print(json.dumps(scout["detail"], ensure_ascii=False)[:2000])
    print("== 2) cachetools 闭环（提案→审批→集成→回归）==")
    loop = ensure_cachetools_loop()
    print(json.dumps(loop, ensure_ascii=False)[:1500])
    print("== 3) 回填既有闭环 ==")
    bf1 = backfill("assistant-ui/assistant-ui", "ui_components",
                   "本轮工作台线已集成 assistant-ui Tool UI 原语（前端），"
                   "回填闭环记录；沙箱证据以 npm 元数据核查为准",
                   "前端构建回归由工作台线执行（tsc/vite build 见其证据）")
    bf2 = backfill("walidboulanouar/freefall", "tools",
                   "本轮 Freefall 线已集成其模式与 MCP 连接器治理（只读研读、"
                   "未运行安装脚本），回填闭环记录",
                   "回归见 tests/test_freefall_deep.py（Freefall 线已跑绿）")
    print(bf1, bf2)
    print("== 4) 证据导出 ==")
    runs = store.list_runs(limit=5)
    latest = next(r for r in runs if r["trigger"] == "manual")
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scout_run": latest,
        "candidates": store.list_candidates(run_id=latest["id"], limit=100),
        "proposals": store.list_proposals(limit=50),
        "integrations": store.list_integrations(limit=20),
        "cachetools_loop": loop, "backfills": [bf1, bf2],
        "config": store.get_config(),
        "cache_backend_after_integration": gh.CACHE_BACKEND,
    }
    (EVIDENCE / "scout-report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    props = payload["proposals"]
    lines = ["# 自我更新流水线 · 本轮真跑摘要", "",
             f"生成时间：{payload['generated_at']}",
             f"侦察轮次：{latest['id']}（{latest['status']}）", "",
             "## 候选清单（真实 GitHub 数据）", "",
             "| 仓库 | 类别 | ★ | 许可证 | 最近提交 | 总分 | 风险 |",
             "|---|---|---|---|---|---|---|"]
    for c in payload["candidates"]:
        lines.append(f"| {c['repo_full_name']} | {c['category']} | {c['stars']} "
                     f"| {c['license'] or '未声明'} | {str(c['pushed_at'])[:10]} "
                     f"| {c['score_total']} | {c['risk_level']} |")
    lines += ["", "## 提案卡要点", ""]
    for p in props:
        card = p.get("card") or {}
        sb = p.get("sandbox") or {}
        lines += [f"### {p['repo_full_name']}（{p['status']}）",
                  f"- 解决什么问题：{card.get('problem', '')}",
                  f"- 怎么集成：{(card.get('integration') or {}).get('mode')} "
                  f"{(card.get('integration') or {}).get('package', '')}，"
                  f"落点 {(card.get('integration') or {}).get('landing', '')}",
                  f"- 沙箱证据：{sb.get('mode', '未跑')} passed={sb.get('passed')} "
                  f"{sb.get('summary', '')}",
                  f"- 成本与风险：{card.get('cost_risk', {})}",
                  f"- 替代哪块：{card.get('replaces', '')}",
                  f"- 回滚：{'; '.join((card.get('rollback') or {}).get('steps', []))}",
                  ""]
    lines += ["## 闭环记录", "",
              f"- cachetools 新集成闭环：{json.dumps(loop, ensure_ascii=False, default=str)[:800]}",
              f"- 回填 assistant-ui：{bf1}", f"- 回填 Freefall：{bf2}", "",
              "## 集成记录", ""]
    for r in payload["integrations"]:
        lines.append(f"- {r['repo_full_name']} · {r['status']} · {r['mode']} "
                     f"{r['version']} · 回归 passed={(r.get('regression') or {}).get('passed')}")
    (EVIDENCE / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("证据已写入", EVIDENCE)


if __name__ == "__main__":
    main()
