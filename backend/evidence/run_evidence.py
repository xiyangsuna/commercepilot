"""工具健壮性 + 精准回归/发布门禁 证据运行器（v0.3 证据收尾）。

实跑并留证：
1. 故障注入五场景（重试成功 / 降级缓存 / 降级演示 / 权限拦截 / 幂等去重）
2. 审计日志样本（一次多工具运行的 tool_audit 事件导出 + 字段完整性校验）
3. 精准回归样本（模拟变更 services/selection.py → 按 MODULE_MAP 选子集实跑）
4. 发布门禁样本（正常指标通过 / 构造回归指标拦截，含差异明细）

用法：python evidence/run_evidence.py [--out evidence]
产物：robustness/fault-injection-results.json、robustness/fault-injection-report.md、
robustness/audit-sample.json、gate/precise-regression-sample.md、
gate/release-gate-sample.md（及对应 JSON 原始结果）。
全程使用临时 DB 与临时 eval 目录，不污染仓库数据文件。
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


def _now():
    return datetime.now(timezone.utc).isoformat()


def _setup_env():
    tmp = tempfile.mkdtemp(prefix="cp-evidence-")
    os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "evidence.db")
    os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
    os.environ["SHOPME_OFFLINE"] = "1"
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("DEEPSEEK_API_KEY", None)
    # 临时 eval 目录：候选用例写入重定向，避免污染仓库 backend/eval/
    eval_tmp = Path(tmp) / "eval"
    eval_tmp.mkdir()
    for name in ("gold_gold.jsonl", "baseline.json"):
        src = BACKEND_DIR / "eval" / name
        if src.exists():
            shutil.copy(src, eval_tmp / name)
    from app import db
    db.init_db()
    return tmp, eval_tmp


def _audit_events(db, run_id):
    return [e for e in db.list_trace(run_id) if e["event_type"] == "tool_audit"]


# ---------------- 1. 故障注入五场景 ----------------

def scenario_retry_success(db, execute_tool, register_tool, ToolSpec):
    log = []
    calls = {"n": 0}

    def flaky(x=1):
        calls["n"] += 1
        log.append(f"attempt {calls['n']}: 调用 flaky(x={x})")
        if calls["n"] < 3:
            log.append(f"attempt {calls['n']}: 抛出 RuntimeError('5xx upstream')")
            raise RuntimeError("5xx upstream")
        log.append(f"attempt {calls['n']}: 返回 value={x * 10}")
        return {"value": x * 10}

    spec = register_tool(ToolSpec(name="evidence_flaky", fn=flaky, timeout_s=2,
                                  max_retries=3, backoff_base_s=0.01,
                                  permission_scope=("Scout",)))
    r = execute_tool(spec, agent="Scout", run_id="evidence-retry", x=2)
    audits = _audit_events(db, "evidence-retry")
    passed = (r.ok and r.value == {"value": 20} and r.retries == 2
              and not r.degraded and calls["n"] == 3
              and audits and audits[-1]["payload"]["outcome"] == "ok"
              and audits[-1]["payload"]["retries"] == 2)
    return {
        "scenario": "retry_success",
        "title": "重试成功",
        "trigger": "工具前 2 次调用抛 RuntimeError('5xx upstream')，第 3 次返回正常值；max_retries=3，退避基数 0.01s",
        "expectation": "包装器指数退避重试后成功：ok=True、retries=2、degraded=False，审计 outcome=ok 且 retries=2",
        "actual": {"ok": r.ok, "value": r.value, "retries": r.retries,
                   "degraded": r.degraded, "duration_ms": r.duration_ms,
                   "fn_calls": calls["n"],
                   "audit_outcome": audits[-1]["payload"]["outcome"] if audits else None},
        "passed": passed,
        "logs": log,
    }


def scenario_degrade_cache(db, execute_tool, register_tool, ToolSpec):
    log = []
    state = {"fail": False}

    def sometimes():
        if state["fail"]:
            log.append("调用 sometimes(): 抛出 ConnectionError('down')")
            raise ConnectionError("down")
        log.append("调用 sometimes(): 返回 price=42")
        return {"price": 42}

    spec = register_tool(ToolSpec(name="evidence_cache", fn=sometimes, timeout_s=2,
                                  max_retries=1, backoff_base_s=0.01,
                                  permission_scope=("Scout",)))
    r1 = execute_tool(spec, agent="Scout", run_id="evidence-cache")
    log.append(f"首次调用: ok={r1.ok} value={r1.value}（结果已写入工具结果缓存）")
    state["fail"] = True
    r2 = execute_tool(spec, agent="Scout", run_id="evidence-cache")
    log.append(f"故障后调用: ok={r2.ok} degraded={r2.degraded} degradation={r2.degradation} "
               f"value={r2.value} reason={r2.degradation_reason}")
    audits = _audit_events(db, "evidence-cache")
    passed = (r1.ok and r1.value == {"price": 42} and r2.ok and r2.degraded
              and r2.degradation == "cache" and r2.value == {"price": 42}
              and "cached_at=" in r2.degradation_reason
              and audits[-1]["payload"]["outcome"] == "degraded_cache")
    return {
        "scenario": "degrade_cache",
        "title": "降级缓存",
        "trigger": "工具先成功一次（结果入缓存），随后持续抛 ConnectionError('down')，重试耗尽后走降级链",
        "expectation": "降级为缓存结果：ok=True、degraded=True、degradation='cache'、值与首次一致，降级原因含 cached_at，审计 outcome=degraded_cache",
        "actual": {"first": {"ok": r1.ok, "value": r1.value},
                   "second": {"ok": r2.ok, "value": r2.value, "degraded": r2.degraded,
                              "degradation": r2.degradation, "retries": r2.retries,
                              "degradation_reason": r2.degradation_reason,
                              "duration_ms": r2.duration_ms},
                   "audit_outcome": audits[-1]["payload"]["outcome"] if audits else None},
        "passed": passed,
        "logs": log,
    }


def scenario_degrade_demo(db, execute_tool, register_tool, ToolSpec):
    log = []

    def slow():
        log.append("调用 slow(): sleep 0.6s（将超过 timeout_s=0.05）")
        time.sleep(0.6)
        return {"late": True}

    spec = register_tool(ToolSpec(name="evidence_slow", fn=slow, timeout_s=0.05,
                                  max_retries=1, backoff_base_s=0.01,
                                  permission_scope=("Scout",),
                                  demo_fallback={"items": [], "note": "demo"}))
    t0 = time.time()
    r = execute_tool(spec, agent="Scout", run_id="evidence-demo")
    elapsed = round(time.time() - t0, 3)
    log.append(f"包装器返回: ok={r.ok} degradation={r.degradation} error={r.error} "
               f"总耗时={elapsed}s（未等满 0.6s×2，超时熔断生效）")
    audits = _audit_events(db, "evidence-demo")
    passed = (r.ok and r.degraded and r.degradation == "demo"
              and r.value.get("is_demo") is True
              and "降级" in r.degradation_reason and "timeout" in r.error
              and audits[-1]["payload"]["outcome"] == "degraded_demo")
    return {
        "scenario": "degrade_demo",
        "title": "降级演示",
        "trigger": "工具执行 0.6s 超过 timeout_s=0.05，max_retries=1；无缓存可用，配置了 demo_fallback",
        "expectation": "超时熔断+重试后降级演示数据：degraded=True、degradation='demo'、值带 is_demo=True 明示，error 记录 timeout，审计 outcome=degraded_demo",
        "actual": {"ok": r.ok, "value": r.value, "degraded": r.degraded,
                   "degradation": r.degradation, "retries": r.retries,
                   "error": r.error, "degradation_reason": r.degradation_reason,
                   "wrapper_elapsed_s": elapsed,
                   "audit_outcome": audits[-1]["payload"]["outcome"] if audits else None},
        "passed": passed,
        "logs": log,
    }


def scenario_permission_denied(db, execute_tool, register_tool, ToolSpec):
    log = []
    calls = {"n": 0}

    def scoped():
        calls["n"] += 1
        return {"ok": 1}

    spec = register_tool(ToolSpec(name="evidence_scoped", fn=scoped,
                                  permission_scope=("Selector",)))
    r = execute_tool(spec, agent="Trend", run_id="evidence-perm")
    log.append(f"Trend 调用 evidence_scoped（权限域=['Selector']）: ok={r.ok} error={r.error}")
    log.append(f"底层函数调用次数={calls['n']}（应为 0，权限校验在执行前拦截）")
    audits = _audit_events(db, "evidence-perm")
    passed = (not r.ok and "permission_denied" in r.error and calls["n"] == 0
              and audits and audits[-1]["payload"]["outcome"] == "permission_denied"
              and "不在权限域" in audits[-1]["payload"]["reason"])
    return {
        "scenario": "permission_denied",
        "title": "权限拦截",
        "trigger": "工具权限域仅允许 Selector，改由 Trend 调用",
        "expectation": "执行前拦截：ok=False、error 含 permission_denied、底层函数零调用，审计 outcome=permission_denied 且记录权限域",
        "actual": {"ok": r.ok, "error": r.error, "fn_calls": calls["n"],
                   "duration_ms": r.duration_ms,
                   "audit_outcome": audits[-1]["payload"]["outcome"] if audits else None,
                   "audit_reason": audits[-1]["payload"].get("reason") if audits else None},
        "passed": passed,
        "logs": log,
    }


def scenario_idempotent_dedupe(db, execute_tool, register_tool, ToolSpec):
    import app.tools_robust as tr
    log = []
    calls = {"n": 0}

    def write_order(order_id="A1"):
        calls["n"] += 1
        log.append(f"执行 write_order(order_id={order_id}) 第 {calls['n']} 次")
        return {"order_id": order_id, "seq": calls["n"]}

    spec = register_tool(ToolSpec(name="evidence_write", fn=write_order,
                                  idempotent=True, category="execution",
                                  permission_scope=("Selector",)))
    r1 = execute_tool(spec, agent="Selector", run_id="evidence-idem",
                      idempotency_key="evidence-order-A1", order_id="A1")
    r2 = execute_tool(spec, agent="Selector", run_id="evidence-idem",
                      idempotency_key="evidence-order-A1", order_id="A1")
    log.append(f"同幂等键第二次调用: deduped={r2.deduped} value={r2.value}")
    # 清空内存幂等表，验证 DB 持久层仍能去重（进程重启语义）
    tr._MEMORY_IDEMPOTENCY.pop("evidence-order-A1", None)
    r3 = execute_tool(spec, agent="Selector", run_id="evidence-idem",
                      idempotency_key="evidence-order-A1", order_id="A1")
    log.append(f"清空内存幂等表后第三次调用: deduped={r3.deduped} value={r3.value}（DB 层命中）")
    audits = _audit_events(db, "evidence-idem")
    outcomes = [a["payload"]["outcome"] for a in audits]
    passed = (r1.ok and r2.ok and r3.ok and r2.deduped and r3.deduped
              and calls["n"] == 1 and r1.value == r2.value == r3.value
              and outcomes == ["ok", "deduped", "deduped"])
    return {
        "scenario": "idempotent_dedupe",
        "title": "幂等去重",
        "trigger": "写工具 idempotent=True，同一幂等键 evidence-order-A1 调用三次（第三次前清空内存幂等表，验证 DB 持久层）",
        "expectation": "底层函数仅执行 1 次；第 2、3 次 deduped=True 且返回值一致；审计 outcome 序列为 ok→deduped→deduped",
        "actual": {"fn_calls": calls["n"],
                   "values": [r1.value, r2.value, r3.value],
                   "deduped": [r1.deduped, r2.deduped, r3.deduped],
                   "audit_outcomes": outcomes},
        "passed": passed,
        "logs": log,
    }


def run_fault_injection(db):
    from app.tools_robust import ToolSpec, execute_tool, register_tool
    scenarios = [
        scenario_retry_success(db, execute_tool, register_tool, ToolSpec),
        scenario_degrade_cache(db, execute_tool, register_tool, ToolSpec),
        scenario_degrade_demo(db, execute_tool, register_tool, ToolSpec),
        scenario_permission_denied(db, execute_tool, register_tool, ToolSpec),
        scenario_idempotent_dedupe(db, execute_tool, register_tool, ToolSpec),
    ]
    return {"generated_at": _now(),
            "all_passed": all(s["passed"] for s in scenarios),
            "scenarios": scenarios}


def fault_injection_md(result):
    lines = ["# 工具健壮性故障注入证据（五场景实跑）", "",
             f"- 生成时间：{result['generated_at']}",
             f"- 结论：{'五场景全绿' if result['all_passed'] else '存在未通过场景（见下）'}",
             "- 运行器：`backend/evidence/run_evidence.py`（临时 DB，离线可复现）", ""]
    for s in result["scenarios"]:
        lines += [f"## {s['title']}（{s['scenario']}）— {'PASS' if s['passed'] else 'FAIL'}", "",
                  f"- **触发方式**：{s['trigger']}",
                  f"- **期望**：{s['expectation']}",
                  f"- **实际结果**：`{json.dumps(s['actual'], ensure_ascii=False, default=str)}`",
                  "- **关键日志**："]
        lines += [f"  - {line}" for line in s["logs"]]
        lines.append("")
    lines += ["原始结果 JSON：`fault-injection-results.json`（同目录）。",
              "审计事件样本：`audit-sample.json`（同目录）。"]
    return "\n".join(lines) + "\n"


# ---------------- 2. 审计日志样本 ----------------

def run_audit_sample(db):
    from app.tools_robust import ToolSpec, execute_tool, register_tool
    run_id = "evidence-audit-run"
    calls = {"flaky": 0, "write": 0}

    def price_lookup(keyword="喂食器"):
        return {"keyword": keyword, "price": 129.0}

    def flaky_search(keyword="喂食器"):
        calls["flaky"] += 1
        if calls["flaky"] < 2:
            raise RuntimeError("upstream 502")
        return {"keyword": keyword, "items": 3}

    def write_listing(title="智能喂食器"):
        calls["write"] += 1
        return {"listing_id": "L-001", "title": title}

    register_tool(ToolSpec(name="evidence_price_lookup", fn=price_lookup,
                           permission_scope=("Scout", "Selector")))
    register_tool(ToolSpec(name="evidence_flaky_search", fn=flaky_search,
                           max_retries=2, backoff_base_s=0.01,
                           permission_scope=("Scout",)))
    register_tool(ToolSpec(name="evidence_write_listing", fn=write_listing,
                           idempotent=True, category="execution",
                           permission_scope=("Selector",)))
    execute_tool("evidence_price_lookup", agent="Scout", run_id=run_id, keyword="喂食器")
    execute_tool("evidence_flaky_search", agent="Scout", run_id=run_id, keyword="喂食器")
    execute_tool("evidence_write_listing", agent="Selector", run_id=run_id,
                 idempotency_key="evidence-listing-L001", title="智能喂食器")
    execute_tool("evidence_write_listing", agent="Selector", run_id=run_id,
                 idempotency_key="evidence-listing-L001", title="智能喂食器")
    execute_tool("evidence_write_listing", agent="Trend", run_id=run_id,
                 idempotency_key="evidence-listing-L002", title="越权尝试")

    events = []
    for e in _audit_events(db, run_id):
        p = e["payload"]
        events.append({
            "seq": e["seq"], "run_id": run_id, "created_at": e["created_at"],
            "tool": p.get("tool"), "agent": p.get("agent"),
            "category": p.get("category"), "outcome": p.get("outcome"),
            "retries": p.get("retries"), "degraded": p.get("degraded"),
            "degradation": p.get("degradation"),
            "idempotency_key": p.get("idempotency_key"),
            "reason": p.get("reason"), "duration_ms": e["duration_ms"],
            "kwargs_keys": p.get("kwargs_keys"), "node": e["node"],
        })
    required = ("tool", "agent", "outcome", "duration_ms")
    field_check = {
        "event_count": len(events),
        "all_have_required_fields": all(
            all(ev.get(f) is not None for f in required) for ev in events),
        "outcomes": [ev["outcome"] for ev in events],
        "idempotent_events_carry_key": all(
            ev["idempotency_key"] for ev in events
            if ev["tool"] == "evidence_write_listing" and ev["outcome"] in ("ok", "deduped")),
        "retry_event_recorded": any(
            ev["tool"] == "evidence_flaky_search" and ev["retries"] == 1 for ev in events),
        "permission_denied_recorded": any(
            ev["outcome"] == "permission_denied" for ev in events),
    }
    field_check["passed"] = bool(
        field_check["all_have_required_fields"] and field_check["idempotent_events_carry_key"]
        and field_check["retry_event_recorded"] and field_check["permission_denied_recorded"]
        and len(events) == 5)
    return {"generated_at": _now(), "run_id": run_id,
            "source": "trace_events 表 event_type=tool_audit（db.list_trace 查询导出）",
            "field_check": field_check, "events": events}


# ---------------- 3. 精准回归样本 ----------------

def run_precise_regression(eval_tmp):
    from app.eval import runner
    changed_modules = ["services/selection.py"]
    suites = runner.select_suites(changed_modules)
    all_suites = list(runner.SUITE_FILES.keys())
    skipped = [s for s in all_suites if s not in suites]
    suite_case_counts = {s: len(runner.load_suite(s)) for s in all_suites}
    selected_cases = sum(suite_case_counts[s] for s in suites)
    full_cases = sum(suite_case_counts.values())

    t0 = time.time()
    report = runner.run_eval(suites=suites, persist=False, eval_dir=str(eval_tmp))
    selected_elapsed = round(time.time() - t0, 3)
    t0 = time.time()
    full_report = runner.run_eval(persist=False, eval_dir=str(eval_tmp))
    full_elapsed = round(time.time() - t0, 3)

    basis = []
    for mod in changed_modules:
        for suffix, mapped in runner.MODULE_MAP.items():
            if mod.endswith(suffix):
                basis.append({"changed_module": mod, "matched_rule": suffix,
                              "selected_suites": mapped})
    result = {
        "generated_at": _now(),
        "changed_modules": changed_modules,
        "selection_basis": basis,
        "selected_suites": suites,
        "skipped_suites": skipped,
        "suite_case_counts": suite_case_counts,
        "selected_cases": selected_cases,
        "full_cases": full_cases,
        "selected_metrics": report["metrics"],
        "selected_suite_metrics": report["suite_metrics"],
        "selected_failures": report["failures"],
        "selected_elapsed_s": selected_elapsed,
        "full_metrics": full_report["metrics"],
        "full_elapsed_s": full_elapsed,
        "module_map": runner.MODULE_MAP,
    }
    result["passed"] = (suites == ["selection", "analysis"]
                        and report["metrics"]["hit_rate"] == 1.0
                        and not report["failures"])
    return result


def precise_regression_md(result):
    lines = ["# 精准回归样本（按变更模块选跑评估子集）", "",
             f"- 生成时间：{result['generated_at']}",
             f"- 模拟变更模块：`{', '.join(result['changed_modules'])}`",
             f"- 结论：{'PASS' if result['passed'] else 'FAIL'}", "",
             "## 选择依据（MODULE_MAP 映射）", "",
             "| 变更模块 | 命中规则 | 选跑子集 |", "|---|---|---|"]
    for b in result["selection_basis"]:
        lines.append(f"| `{b['changed_module']}` | `{b['matched_rule']}` | {', '.join(b['selected_suites'])} |")
    lines += ["", "选品服务变更影响选品评分与深度分析选品结论，故选跑 `selection` + `analysis`；"
              "`hotspot`/`support`/`adversarial` 与本次变更无依赖关系，跳过。", "",
              "## 运行结果", "",
              f"- 选跑子集：{', '.join(result['selected_suites'])}"
              f"（{result['selected_cases']} 个用例，全量 {result['full_cases']} 个）",
              f"- 跳过子集：{', '.join(result['skipped_suites'])}",
              f"- 选跑耗时：{result['selected_elapsed_s']}s；全量耗时：{result['full_elapsed_s']}s",
              f"- 选跑聚合指标：`{json.dumps(result['selected_metrics'], ensure_ascii=False)}`",
              f"- 全量聚合指标（对照）：`{json.dumps(result['full_metrics'], ensure_ascii=False)}`",
              f"- 选跑失败用例：{len(result['selected_failures'])}", "",
              "## 子集指标明细", "",
              "| 子集 | 用例数 | 命中率 | Spearman | 违规率 |", "|---|---|---|---|---|"]
    for s, m in result["selected_suite_metrics"].items():
        lines.append(f"| {s} | {m['cases']} | {m['hit_rate']} | {m['spearman']} | {m['violation_rate']} |")
    lines += ["", "## MODULE_MAP 全表（选集规则）", "",
              "| 模块 | 评估子集 |", "|---|---|"]
    for mod, suites in result["module_map"].items():
        lines.append(f"| `{mod}` | {', '.join(suites)} |")
    lines += ["", "原始结果 JSON：`precise-regression-sample.json`（同目录）。",
              "复现命令：`python -m app.eval.runner --modules services/selection.py`（backend 目录下）。"]
    return "\n".join(lines) + "\n"


# ---------------- 4. 发布门禁样本 ----------------

def run_release_gate(eval_tmp):
    from app.eval import runner
    baseline = runner.load_baseline(str(eval_tmp))
    pass_result = runner.release_check(eval_dir=str(eval_tmp))

    report = runner.run_eval(persist=False, eval_dir=str(eval_tmp))
    regressed = copy.deepcopy(report)
    regressed["metrics"]["hit_rate"] = round(baseline["metrics"]["hit_rate"] - 0.2, 4)
    regressed["metrics"]["violation_rate"] = round(baseline["metrics"]["violation_rate"] + 0.1, 4)
    regressed["metrics"]["gold_agreement"] = round(baseline["metrics"]["gold_agreement"] - 0.15, 4)
    regressed["metrics"]["calibration_error"] = round(baseline["metrics"]["calibration_error"] + 0.1, 4)
    block_result = runner.compare_baseline(regressed, baseline)

    return {
        "generated_at": _now(),
        "baseline": {"source_run": baseline["_meta"]["source_run"],
                     "metrics": baseline["metrics"]},
        "tolerances": {k: {"direction": v[0], "tolerance": v[1]}
                       for k, v in runner.GATE_TOLERANCES.items()},
        "pass_case": {"passed": pass_result["passed"], "gate": pass_result["gate"],
                      "report_run_id": pass_result["report_run_id"],
                      "metrics": pass_result["metrics"], "diffs": pass_result["diffs"]},
        "block_case": {"construction": "在实测报告上构造回归：hit_rate -0.2、violation_rate +0.1、"
                                       "gold_agreement -0.15、calibration_error +0.1（均超出容差）",
                       "regressed_metrics": {k: regressed["metrics"][k]
                                             for k in ("hit_rate", "violation_rate",
                                                       "gold_agreement", "calibration_error")},
                       "passed": block_result["passed"], "gate": block_result["gate"],
                       "diffs": block_result["diffs"]},
    }


def _diffs_table(diffs):
    lines = ["| 指标 | 当前 | 基线 | Δ | 状态 | 明细 |", "|---|---|---|---|---|---|"]
    for d in diffs:
        lines.append(f"| {d['metric']} | {d.get('current')} | {d.get('baseline')} | "
                     f"{d.get('delta', '—')} | {d['status']} | {d['detail']} |")
    return lines


def release_gate_md(result):
    lines = ["# 发布门禁报告样本（指标 vs 基线）", "",
             f"- 生成时间：{result['generated_at']}",
             f"- 基线来源运行：`{result['baseline']['source_run']}`（executor=rule，实测基线）",
             "- 门禁容差：hit_rate/spearman/citation_coverage/gold_agreement 留 0.05 余量，"
             "violation_rate 留 0.02，calibration_error/hallucination_rate_approx 留 0.05", "",
             "## 情形一：正常指标 → 放行", "",
             f"- 结论：**{'release allowed（放行）' if result['pass_case']['passed'] else '被拦截（异常）'}**"
             f"（{result['pass_case']['gate']}）",
             f"- 评估运行：`{result['pass_case']['report_run_id']}`", ""]
    lines += _diffs_table(result["pass_case"]["diffs"])
    lines += ["", "## 情形二：构造回归指标 → 拦截", "",
              f"- 构造方式：{result['block_case']['construction']}",
              f"- 结论：**{'release blocked（拦截）' if not result['block_case']['passed'] else '未拦截（异常）'}**"
              f"（{result['block_case']['gate']}）", ""]
    lines += _diffs_table(result["block_case"]["diffs"])
    failed = [d["metric"] for d in result["block_case"]["diffs"] if d["status"] == "fail"]
    lines += ["", f"被拦截指标：{', '.join(failed)}。门禁对低于门槛的指标逐项给出"
              "「当前 vs 基线（门槛）」差异明细，发布被阻断直至指标修复或基线经评审更新。", "",
              "原始结果 JSON：`release-gate-sample.json`（同目录）。",
              "CI 接入：`backend/tests/test_eval_gate.py` 随 CI 的 `pytest backend/tests -q` 一并运行，"
              "指标低于基线即 CI 红灯。"]
    return "\n".join(lines) + "\n"


# ---------------- 主入口 ----------------

def run_all(out_dir):
    tmp, eval_tmp = _setup_env()
    from app import db
    out = Path(out_dir)
    (out / "robustness").mkdir(parents=True, exist_ok=True)
    (out / "gate").mkdir(parents=True, exist_ok=True)

    fi = run_fault_injection(db)
    (out / "robustness" / "fault-injection-results.json").write_text(
        json.dumps(fi, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "robustness" / "fault-injection-report.md").write_text(
        fault_injection_md(fi), encoding="utf-8")

    audit = run_audit_sample(db)
    (out / "robustness" / "audit-sample.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    pr = run_precise_regression(eval_tmp)
    (out / "gate" / "precise-regression-sample.json").write_text(
        json.dumps(pr, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "gate" / "precise-regression-sample.md").write_text(
        precise_regression_md(pr), encoding="utf-8")

    gate = run_release_gate(eval_tmp)
    (out / "gate" / "release-gate-sample.json").write_text(
        json.dumps(gate, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "gate" / "release-gate-sample.md").write_text(
        release_gate_md(gate), encoding="utf-8")

    summary = {
        "fault_injection_all_passed": fi["all_passed"],
        "fault_injection": {s["scenario"]: s["passed"] for s in fi["scenarios"]},
        "audit_field_check_passed": audit["field_check"]["passed"],
        "audit_events": audit["field_check"]["event_count"],
        "precise_regression_passed": pr["passed"],
        "precise_regression_suites": pr["selected_suites"],
        "release_gate_pass_case": gate["pass_case"]["passed"],
        "release_gate_block_case_blocked": not gate["block_case"]["passed"],
    }
    summary["all_passed"] = all(summary[k] for k in (
        "fault_injection_all_passed", "audit_field_check_passed",
        "precise_regression_passed", "release_gate_pass_case",
        "release_gate_block_case_blocked"))
    return summary


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="工具健壮性 + 门禁证据运行器")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent),
                    help="证据输出目录（默认 backend/evidence）")
    args = ap.parse_args()
    result = run_all(args.out)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["all_passed"] else 1)
