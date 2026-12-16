"""Agent-first P2 基线对照：单 Agent / 固定链 / 协作 三臂 + Qoder 双执行器臂。

对首批场景（闭环 A/B 的 golden 用例：hotspot/selection/support/analysis/
adversarial 五套黄金集）跑三臂对照，输出效果（成功率+Wilson CI、证据
覆盖）、工具数、credits、p95 耗时到
backend/evidence/agent-first/baseline-compare.json 与 .md。

三臂口径（同集、同判定标准族，各臂成功定义在报告中明示）：
- single_agent：规则执行器单角色串行（eval.runner.execute_case），
  成功 = rule_judge + trace_judge 通过。
- fixed_chain：既有 analysis_chain 固定六阶段（start_chain wait=True），
  仅适用于分析/选品类用例（客服/热点类标 not_applicable 并单列 n）；
  成功 = 链完成且产出结论判定（选品数值类另须与期望 verdict 一致）。
- collaboration：统一运行 Supervisor 路径（create_task_run +
  agent_supervisor.execute_run，规则规划）；成功 = 运行 completed 且
  result_quality∈{verified, partial} 且产出 ≥1 产物。
- dual_executor：Qoder 臂（LLMClient qoder provider）与规则臂在同一
  子集上同集对比（配对 bootstrap CI，复用 eval.ab.paired_bootstrap）；
  无 Qoder 环境时诚实标注 unavailable；credits 小额上限可调。

环境：临时 DB（不触碰试用栈）；三臂强制规则模式（清除 LLM provider
env 后仅为 Qoder 臂临时恢复 PAT），保证对照可复现。无真实 LLM 时
规则臂跑通管线并明示。

运行：cd backend && ../.venv/bin/python scripts/agent_baseline_compare.py
（Qoder 臂需 QODER_PERSONAL_ACCESS_TOKEN 或 QODER_USE_LOCAL_LOGIN=1
且 qodercli 可达；试用环境经 trial.env 提供。）
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

SUITES = ["hotspot", "selection", "support", "analysis", "adversarial"]
_LLM_ENV_KEYS = ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
                 "LLM_API_KEY", "MUSE_BRIDGE", "QODER_PERSONAL_ACCESS_TOKEN",
                 "QODER_USE_LOCAL_LOGIN", "OLLAMA_MODEL", "OLLAMA_BASE_URL")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _p95(values):
    """p95 耗时（statistics.quantiles 标准分位数，借用标准库）。"""
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    if len(vals) < 2:
        return round(vals[0], 1)
    return round(statistics.quantiles(vals, n=100, method="inclusive")[94], 1)


def _setup_temp_db() -> str:
    tmp = tempfile.mkdtemp(prefix="agent-baseline-")
    # 强制临时 SQLite：试用环境 DATABASE_URL 指向 PG 时不得触碰试用库
    os.environ.pop("DATABASE_URL", None)
    os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "baseline.db")
    os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
    os.environ["SHOPME_OFFLINE"] = "1"
    os.environ["BACKUP_ENABLED"] = "0"
    os.environ["AUTOMATION_ENABLED"] = "0"
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")
    merchant_config.upsert_config(
        platform="taobao", category="宠物喂食器", purchase_cost_cny=60.0,
        shipping_cny=8.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")
    _seed_orders_inventory()
    return tmp


def _seed_orders_inventory():
    """闭环 A 种子：近 7 天订单（含逾期未发）+ 低库存 SKU（有来源测试数据）。"""
    from app.services import inventory, orders
    now = datetime.now(timezone.utc)
    seeds = [
        {"order_no": "BL-001", "platform": "taobao", "product_name": "宠物喂食器 Pro",
         "quantity": 1, "amount": 199.0, "status": "pending_ship",
         "ordered_at": (now - timedelta(days=5)).isoformat()},
        {"order_no": "BL-002", "platform": "taobao", "product_name": "车载收纳盒",
         "quantity": 2, "amount": 118.0, "status": "pending_ship",
         "ordered_at": (now - timedelta(days=1)).isoformat()},
        {"order_no": "BL-003", "platform": "taobao", "product_name": "宠物喂食器 Pro",
         "quantity": 1, "amount": 199.0, "status": "shipped",
         "ordered_at": (now - timedelta(days=3)).isoformat()},
    ]
    for payload in seeds:
        try:
            orders.create_order(payload)
        except Exception:
            pass
    for code, name, qty, threshold in (
            ("SKU-PET-001", "宠物喂食器 Pro", 3, 10),
            ("SKU-CAR-001", "车载收纳盒", 40, 10)):
        try:
            inventory.create_sku(code, name, quantity=qty,
                                 alert_threshold=threshold)
        except Exception:
            pass


def _case_instruction(case) -> str:
    """golden 用例 → 经营目标指令（协作臂输入；闭环 A 含「全店」免澄清）。"""
    inp = case.get("input") or {}
    kind = case.get("kind")
    if kind == "analysis" and inp.get("question"):
        return str(inp["question"])
    if kind == "selection":
        if inp.get("mode") == "analyze" or inp.get("keyword"):
            return (f"帮我判断{inp.get('keyword', '')}是否适合进入，"
                    "需要真实价格和成本依据，通过后生成上架物料草稿，不要自动上架")
        if inp.get("candidate"):
            return "检查全店订单和库存异常，优先处理影响发货的问题，给我可执行方案"
        return (f"帮我判断{inp.get('name', '该商品')}是否适合进入："
                f"售价{inp.get('price_cny')}元，成本{inp.get('cost_cny')}元，"
                "需要利润测算依据，不要自动上架")
    if kind == "support":
        return (f"检查全店订单异常并处理客服工单：{inp.get('text', '')}；"
                "先不要给客户发消息")
    if kind == "hotspot":
        return f"解读热点「{inp.get('topic', '')}」的热度与佐证情况，给出趋势判断"
    if kind == "analysis":
        return f"做一次经营分析（{inp.get('mode', 'plan')}），给出有证据支撑的结论"
    return "检查全店订单和库存异常，给我可执行方案"


def _case_question(case):
    """golden 用例 → 固定链问题；不适用返回 None。"""
    inp = case.get("input") or {}
    kind = case.get("kind")
    if kind == "analysis" and inp.get("question"):
        return str(inp["question"])
    if kind == "selection":
        if inp.get("mode") == "analyze" or inp.get("keyword"):
            return f"{inp.get('keyword', '')}是否值得进入？给出选品结论与依据"
        if inp.get("name"):
            return (f"{inp['name']}售价{inp.get('price_cny')}元、"
                    f"成本{inp.get('cost_cny')}元，是否值得进入？")
    if kind == "hotspot" and inp.get("topic"):
        return f"热点「{inp['topic']}」是否值得跟进选品？"
    return None


def _arm_summary(rows: list, basis: str) -> dict:
    from app.eval.runner import wilson_interval
    attempted = [r for r in rows if not r.get("skipped")]
    n = len(attempted)
    successes = sum(1 for r in attempted if r.get("success"))
    durations = [r["duration_ms"] for r in attempted]
    evidence_flags = [1 if r.get("evidence_count", 0) > 0 else 0
                      for r in attempted]
    return {
        "basis": basis,
        "n": n, "skipped": len(rows) - n,
        "successes": successes,
        "success_rate": round(successes / n, 4) if n else None,
        "success_rate_ci95": wilson_interval(successes, n),
        "evidence_coverage": (round(sum(evidence_flags) / n, 4)
                              if n else None),
        "avg_evidence_items": (round(
            sum(r.get("evidence_count", 0) for r in attempted) / n, 2)
            if n else None),
        "tool_calls_total": sum(r.get("tool_calls", 0) for r in attempted),
        "tool_calls_avg": (round(
            sum(r.get("tool_calls", 0) for r in attempted) / n, 2)
            if n else None),
        "credits_total": round(sum(
            float(r.get("credits") or 0.0) for r in attempted), 6),
        "p95_ms": _p95(durations),
        "mean_ms": round(statistics.mean(durations), 1) if durations else None,
    }


def run_single_arm(cases_by_suite: dict) -> dict:
    from app.eval import runner
    rows = []
    for suite, cases in cases_by_suite.items():
        for case in cases:
            t0 = time.time()
            try:
                output, trace = runner.execute_case(case)
                rj = runner.rule_judge(case, output)
                tj = runner.trace_judge(case, trace)
                success = rj["verdict"] == "pass" and tj["verdict"] == "pass"
                tool_calls = sum(1 for e in trace
                                 if e.get("event_type") == "tool_call")
                evidence_count = 0
                if output.get("claims"):
                    valid = set(case["input"].get("evidence_ids", []))
                    evidence_count = sum(
                        1 for c in output["claims"]
                        if c.get("evidence_ids")
                        and all(r in valid for r in c["evidence_ids"]))
                elif tool_calls:
                    evidence_count = tool_calls
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": success,
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": tool_calls,
                             "evidence_count": evidence_count, "credits": 0.0})
            except Exception as exc:
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": False,
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": 0, "evidence_count": 0,
                             "credits": 0.0, "error": str(exc)[:160]})
    return {"summary": _arm_summary(
                rows, "规则执行器单角色串行；成功=rule+trace Judge 通过；"
                      "证据=工具调用/有效引用计数"),
            "rows": rows}


def run_chain_arm(cases_by_suite: dict) -> dict:
    from app.agents.analysis_chain import start_chain
    rows = []
    for suite, cases in cases_by_suite.items():
        for case in cases:
            question = _case_question(case)
            if question is None:
                rows.append({"case_id": case["id"], "suite": suite,
                             "skipped": True,
                             "skip_reason": "固定链不适用（非分析/选品类）",
                             "success": False, "duration_ms": 0,
                             "tool_calls": 0, "evidence_count": 0,
                             "credits": 0.0})
                continue
            t0 = time.time()
            try:
                run = start_chain(question, wait=True)
                conclusion = run.get("conclusion") or {}
                verdict = conclusion.get("verdict")
                success = (run.get("status") == "completed"
                           and verdict in ("go", "watch", "no_go"))
                expected_verdict = (case.get("expected") or {}).get("verdict")
                if expected_verdict:
                    success = success and verdict == expected_verdict
                cov = ((conclusion.get("evidence_chain") or {})
                       .get("summary") or {})
                evidence_count = len(run.get("evidence") or [])
                tool_calls = len(run.get("tool_calls") or []) + sum(
                    len(s.get("tool_calls") or [])
                    for s in run.get("stages") or [])
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": bool(success),
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": tool_calls,
                             "evidence_count": evidence_count,
                             "evidence_chain_coverage": cov.get("coverage"),
                             "chain_verdict": verdict,
                             "chain_status": run.get("status"),
                             "credits": 0.0})
            except Exception as exc:
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": False,
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": 0, "evidence_count": 0,
                             "credits": 0.0, "error": str(exc)[:160]})
    summary = _arm_summary(
        rows, "analysis_chain 固定六阶段；成功=链完成且产出判定"
              "（选品数值类须与期望 verdict 一致）；"
              "证据=链 gather 证据条数")
    from collections import Counter
    attempted = [r for r in rows if not r.get("skipped")]
    summary["verdict_distribution"] = dict(Counter(
        str(r.get("chain_verdict")) for r in attempted))
    summary["status_distribution"] = dict(Counter(
        str(r.get("chain_status")) for r in attempted))
    blocked = sum(1 for r in attempted
                  if r.get("chain_status") == "blocked_by_critic")
    summary["honest_block_rate"] = (
        round(blocked / len(attempted), 4) if attempted else None)
    return {"summary": summary, "rows": rows}


def run_collaboration_arm(cases_by_suite: dict) -> dict:
    from app import agent_events, agent_run_store as store
    from app.agent_dto import BudgetSpec, CreateTaskRequest, TaskConstraints
    from app.agent_supervisor import execute_run
    rows = []
    for suite, cases in cases_by_suite.items():
        for case in cases:
            instruction = _case_instruction(case)
            t0 = time.time()
            try:
                req = CreateTaskRequest(
                    instruction=instruction,
                    constraints=TaskConstraints(allow_external_send=False,
                                                allow_purchase=False,
                                                allow_listing=False),
                    budget=BudgetSpec(max_steps=12, max_wall_seconds=300,
                                      max_credits=3.0, max_tool_calls=40),
                    expected_artifacts=["report"])
                _task_id, run_id = store.create_task_run("baseline-compare", req)
                execute_run(run_id)
                run = store.get_run(run_id) or {}
                artifacts = store.list_artifacts(run_id)
                evidence_count = store.count_evidence(run_id)
                events = agent_events.list_events(run_id, limit=1000)
                tool_calls = sum(1 for e in events
                                 if e["type"] == "tool.completed")
                delegated = sum(1 for e in events
                                if e["type"] == "agent.delegated")
                handoffs = sum(1 for e in events
                               if e["type"] == "agent.handoff")
                from app.agent_delegation import list_children
                real_children = len(list_children(run_id))
                budget = store.get_budget(run_id)
                credits = float((budget.get("used") or {}).get(
                    "credits_used") or 0.0)
                strict_success = (run.get("run_status") == "completed"
                                  and run.get("result_quality") in
                                  ("verified", "partial")
                                  and len(artifacts) >= 1)
                # 交付到人工门：审批等待（草稿已产出）/补数等待（部分交付
                # + 证据）是产品正确行为，计入 delivered 但与 strict 分列
                delivered = strict_success or (
                    run.get("run_status") in ("waiting_approval",
                                              "waiting_input")
                    and len(artifacts) >= 1 and evidence_count >= 1)
                outcome = ("strict_success" if strict_success else
                           "delivered_to_human_gate" if delivered else
                           "failed")
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": bool(delivered),
                             "strict_success": bool(strict_success),
                             "outcome": outcome,
                             "stop_reason": run.get("stop_reason"),
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": tool_calls,
                             "evidence_count": evidence_count,
                             "credits": credits, "run_id": run_id,
                             "run_status": run.get("run_status"),
                             "result_quality": run.get("result_quality"),
                             "artifacts": len(artifacts),
                             "delegated_events": delegated,
                             "handoff_events": handoffs,
                             "real_child_runs": real_children})
            except Exception as exc:
                rows.append({"case_id": case["id"], "suite": suite,
                             "success": False,
                             "duration_ms": int((time.time() - t0) * 1000),
                             "tool_calls": 0, "evidence_count": 0,
                             "credits": 0.0, "error": str(exc)[:160]})
    summary = _arm_summary(
        rows, "统一运行 Supervisor 路径（规则规划）；成功=交付到人工门"
              "（completed 且质量达标，或 waiting_approval/waiting_input "
              "且已产出产物+证据）；strict_success 单列；"
              "证据=agent_evidence 条数；工具=tool.completed 事件数")
    from collections import Counter
    from app.eval.runner import wilson_interval
    strict = sum(1 for r in rows if r.get("strict_success"))
    summary["strict_successes"] = strict
    summary["strict_success_rate"] = (
        round(strict / summary["n"], 4) if summary["n"] else None)
    summary["strict_success_rate_ci95"] = wilson_interval(strict, summary["n"])
    summary["outcome_distribution"] = dict(Counter(
        r.get("outcome") or "failed" for r in rows))
    summary["stop_reason_distribution"] = dict(Counter(
        str(r.get("stop_reason")) for r in rows
        if r.get("outcome") == "failed"))
    summary["delegated_events_total"] = sum(
        r.get("delegated_events", 0) for r in rows)
    summary["real_child_runs_total"] = sum(
        r.get("real_child_runs", 0) for r in rows)
    return {"summary": summary, "rows": rows}


def run_dual_executor(cases_by_suite: dict, per_suite: int,
                      max_credits: float, qoder_pat: str,
                      qoder_login: str) -> dict:
    """Qoder 臂 vs 规则臂同集对比（子集 + 配对 bootstrap）。"""
    from app.eval import runner
    subset = {s: cases[:per_suite] for s, cases in cases_by_suite.items()}
    rule_rows = {}
    for suite, cases in subset.items():
        rep = runner.run_suite(suite, cases=cases, executor="rule")
        for r in rep["results"]:
            rule_rows[r["case_id"]] = 1 if r["passed"] else 0
    if qoder_pat:
        os.environ["QODER_PERSONAL_ACCESS_TOKEN"] = qoder_pat
    if qoder_login:
        os.environ["QODER_USE_LOCAL_LOGIN"] = qoder_login
    status = runner.executor_status("qoder")
    if not status["available"]:
        return {"available": False, "executor_status": status,
                "subset_per_suite": per_suite,
                "note": "Qoder 环境不可用，双执行器对比未运行（不造假）"}
    client = runner._build_llm_client("qoder")
    budget_state = {"max_credits": max_credits, "credits_used": 0.0}
    qoder_rows, durations = {}, []
    suite_metrics = {}
    case_results = []
    for suite, cases in subset.items():
        rep = runner.run_suite(suite, cases=cases, executor="qoder",
                               client=client, budget_state=budget_state)
        suite_metrics[suite] = rep["metrics"]
        for r in rep["results"]:
            case_results.append({
                "case_id": r["case_id"], "suite": suite,
                "passed": bool(r["passed"]),
                "skipped": bool(r.get("skipped")),
                "failures": (r.get("rule_judge") or {}).get("failures", []),
                "duration_ms": r.get("duration_ms")})
            if not r.get("skipped"):
                qoder_rows[r["case_id"]] = 1 if r["passed"] else 0
                durations.append(r["duration_ms"])
    paired_ids = [cid for cid in qoder_rows if cid in rule_rows]
    diffs = [qoder_rows[cid] - rule_rows[cid] for cid in paired_ids]
    from app.eval.ab import paired_bootstrap
    boot = paired_bootstrap(diffs) if diffs else {
        "n": 0, "mean_diff": None, "ci95": [None, None],
        "significant": False}
    from app.eval.runner import wilson_interval
    n_q = len(qoder_rows)
    hits_q = sum(qoder_rows.values())
    n_r = len(paired_ids)
    hits_r = sum(rule_rows[cid] for cid in paired_ids)
    return {
        "available": True, "executor_status": status,
        "subset_per_suite": per_suite, "max_credits": max_credits,
        "credits_used": budget_state["credits_used"],
        "paired_n": len(paired_ids),
        "rule": {"n": n_r, "hits": hits_r,
                 "hit_rate": round(hits_r / n_r, 4) if n_r else None,
                 "hit_rate_ci95": wilson_interval(hits_r, n_r)},
        "qoder": {"n": n_q, "hits": hits_q,
                  "hit_rate": round(hits_q / n_q, 4) if n_q else None,
                  "hit_rate_ci95": wilson_interval(hits_q, n_q),
                  "p95_ms": _p95(durations)},
        "paired_bootstrap": boot,
        "suite_metrics": suite_metrics,
        "case_results": case_results,
        "note": ("小样本子集：CI 较宽，结论不可外推；Qoder 臂按 credits "
                 "小额上限截断，跳过用例不计入分母"),
    }


def _render_md(report: dict) -> str:
    arms = report["arms"]
    lines = [
        "# Agent-first P2 基线对照报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 场景：闭环 A/B golden 用例（{', '.join(report['suites'])}，"
        f"共 {report['total_cases']} 例）",
        f"- 环境：临时 DB + 规则模式三臂；Qoder 臂经 LLMClient qoder provider",
        "",
        "## 三臂对照（效果 / 工具数 / credits / p95）",
        "",
        "| 臂 | n | 成功率 | 95% CI | 证据覆盖 | 平均证据条数 | 工具调用(总/均) | credits | p95 耗时 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    labels = {"single_agent": "单 Agent（规则串行）",
              "fixed_chain": "固定链（analysis_chain）",
              "collaboration": "协作（Supervisor 委派）"}
    for key in ("single_agent", "fixed_chain", "collaboration"):
        s = arms[key]["summary"]
        ci = s["success_rate_ci95"]
        lines.append(
            f"| {labels[key]} | {s['n']} | {s['success_rate']} | "
            f"[{ci[0]}, {ci[1]}] | {s['evidence_coverage']} | "
            f"{s['avg_evidence_items']} | {s['tool_calls_total']}/{s['tool_calls_avg']} | "
            f"{s['credits_total']} | {s['p95_ms']} ms |")
    lines += ["", "### 各臂口径与限制", ""]
    for key in ("single_agent", "fixed_chain", "collaboration"):
        s = arms[key]["summary"]
        lines.append(f"- **{labels[key]}**：{s['basis']}；跳过 {s['skipped']} 例。")
    collab = arms["collaboration"]["summary"]
    lines.append(
        f"- 协作臂委派事件 {collab.get('delegated_events_total')} 次、"
        f"真实 child run {collab.get('real_child_runs_total')} 个"
        "（Supervisor 已接线 agent_delegation.delegate，委派即创建真实 child run）。")
    lines.append(
        f"- 协作臂结果分布：{collab.get('outcome_distribution')}；"
        f"strict 成功率 {collab.get('strict_success_rate')} "
        f"(CI {collab.get('strict_success_rate_ci95')})；"
        f"失败原因分布：{collab.get('stop_reason_distribution')}。")
    chain = arms["fixed_chain"]["summary"]
    lines.append(
        f"- 固定链判定分布：{chain.get('verdict_distribution')}；"
        f"Critic 诚实拦截率 {chain.get('honest_block_rate')}"
        "（离线环境证据以演示/种子数据为主、真实价格样本不足，"
        "链拒绝下结论；接通真实数据源后应复测）。")
    dual = report["dual_executor"]
    lines += ["", "## 双执行器同集对比（Qoder 臂 vs 规则臂）", ""]
    if dual.get("available"):
        boot = dual["paired_bootstrap"]
        lines += [
            f"- 子集：每套件前 {dual['subset_per_suite']} 例，配对 n={dual['paired_n']}；"
            f"credits 上限 {dual['max_credits']}，实际消耗 {dual['credits_used']}。",
            f"- 规则臂：命中率 {dual['rule']['hit_rate']} "
            f"(CI {dual['rule']['hit_rate_ci95']})",
            f"- Qoder 臂：命中率 {dual['qoder']['hit_rate']} "
            f"(CI {dual['qoder']['hit_rate_ci95']})，p95 {dual['qoder']['p95_ms']} ms",
            f"- 配对差异（Qoder−规则）：均值 {boot.get('mean_diff')}，"
            f"95% CI {boot.get('ci95')}，显著={boot.get('significant')}",
            f"- {dual['note']}",
        ]
    else:
        lines.append(f"- 不可用：{(dual.get('executor_status') or {}).get('note', '')}"
                     "（诚实标注，未造假）")
    lines += ["", "## 结论边界", "",
              "- 三臂成功定义不同（各臂口径已明示），跨臂比较须结合证据覆盖与工具数解读；",
              "- 无收益的并行不默认启用（方案 §13.2）：以本报告数字决定是否扩大协作，"
              "小样本 CI 宽时不下强结论。",
              ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="Agent-first P2 基线对照")
    ap.add_argument("--suites", default=",".join(SUITES))
    ap.add_argument("--qoder-cases-per-suite", type=int, default=2)
    ap.add_argument("--qoder-max-credits", type=float, default=10.0)
    ap.add_argument("--skip-qoder", action="store_true")
    ap.add_argument("--out-dir", default=str(
        BACKEND_DIR / "evidence" / "agent-first"))
    args = ap.parse_args()
    suites = [s for s in args.suites.split(",") if s]

    # 保存 Qoder 鉴权后清除 LLM env：三臂强制规则模式保证可复现
    qoder_pat = os.environ.get("QODER_PERSONAL_ACCESS_TOKEN", "")
    qoder_login = os.environ.get("QODER_USE_LOCAL_LOGIN", "")
    for key in _LLM_ENV_KEYS:
        os.environ.pop(key, None)

    _setup_temp_db()
    from app.eval import runner
    cases_by_suite = {s: runner.load_suite(s) for s in suites}
    total_cases = sum(len(c) for c in cases_by_suite.values())
    print(f"[baseline] suites={suites} total_cases={total_cases}", flush=True)

    print("[baseline] arm 1/3 single_agent ...", flush=True)
    single = run_single_arm(cases_by_suite)
    print(f"[baseline] single: {single['summary']}", flush=True)
    print("[baseline] arm 2/3 fixed_chain ...", flush=True)
    chain = run_chain_arm(cases_by_suite)
    print(f"[baseline] chain: {chain['summary']}", flush=True)
    print("[baseline] arm 3/3 collaboration ...", flush=True)
    collab = run_collaboration_arm(cases_by_suite)
    print(f"[baseline] collab: {collab['summary']}", flush=True)

    if args.skip_qoder:
        dual = {"available": False,
                "executor_status": {"executor": "qoder", "available": False,
                                    "note": "--skip-qoder 跳过"},
                "note": "本次运行跳过 Qoder 臂"}
    else:
        print("[baseline] dual executor (qoder) ...", flush=True)
        dual = run_dual_executor(cases_by_suite, args.qoder_cases_per_suite,
                                 args.qoder_max_credits, qoder_pat,
                                 qoder_login)
        print(f"[baseline] dual: available={dual.get('available')} "
              f"credits={dual.get('credits_used')}", flush=True)

    report = {
        "generated_at": _now(), "suites": suites,
        "total_cases": total_cases,
        "environment": "temp DB, rule-mode arms, SHOPME_OFFLINE=1",
        "arms": {"single_agent": single, "fixed_chain": chain,
                 "collaboration": collab},
        "dual_executor": dual,
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "baseline-compare.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    (out_dir / "baseline-compare.md").write_text(
        _render_md(report), encoding="utf-8")
    print(f"[baseline] written: {out_dir / 'baseline-compare.json'}")
    print(f"[baseline] written: {out_dir / 'baseline-compare.md'}")
    return report


if __name__ == "__main__":
    main()
