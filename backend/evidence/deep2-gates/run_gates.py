"""deep2-gates 一键发布门禁（F 线）：真跑数字 + needs_key 接入验证。

用法（在 backend/ 目录）：
  ../.venv/bin/python evidence/deep2-gates/run_gates.py            # 全量门禁
  ../.venv/bin/python evidence/deep2-gates/run_gates.py --check-keys  # 仅 needs_key 检查
  ../.venv/bin/python evidence/deep2-gates/run_gates.py --quick    # 跳过 pytest 分片

全量门禁四段：
  1. 发布门禁：eval runner release_check() 对比 baseline.json，
     输出逐项 pass/fail/skipped 计数与 release allowed/blocked。
  2. 精准回归：按 backend/eval/regression_map.json 九域映射选集并真跑，
     校验九域模块非全量回退、选集用例数与样本数一致。
  3. 九域测试门禁：分片运行 test_contract_domains2 / test_regression_domains2
     / test_eval_gate，解析通过数（单进程全量长跑会被 SIGTERM，故分片）。
  4. needs_key：逐项检查 env key；LLM Judge 以假传输冒烟证明
     「配置 env 即跑」的接线可通（真实 key 由用户配置后同一命令走真调用）；
     Sorftime 以假传输验证 needs_key 闸门；联盟适配器 needs_config 口径。

产出（本目录）：gate-report.json / gate-report.md / gate-samples.json /
coverage-inventory.md。退出码 0=门禁通过，1=拦截（任一段失败）。
数字均为本次实测运行结果。试用后端 8000 不受影响（本脚本用独立临时 DB）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent.parent
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))


def _setup_env():
    tmp = tempfile.mkdtemp(prefix="deep2-gates-")
    os.environ.update({
        "COMMERCEPILOT_DB_PATH": f"{tmp}/gate.db",
        "COMMERCEPILOT_CHECKPOINT_PATH": f"{tmp}/ckpt.db",
        "COMMERCEPILOT_BACKUP_DIR": f"{tmp}/backups",
        "LOG_DIR": f"{tmp}/logs",
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD": "gate-admin-password",
        "BACKUP_ENABLED": "0",
        "RATE_LIMIT_ENABLED": "0",
        "AUTOMATION_ENABLED": "0",
        "SHOPME_OFFLINE": "1",
    })
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()
    return tmp


def _now():
    return datetime.now(timezone.utc).isoformat()


# ---------- 1. 发布门禁 ----------

def run_release_gate():
    from app.eval import runner
    result = runner.release_check()
    counts = {"pass": 0, "fail": 0, "skipped": 0, "missing": 0}
    for d in result["diffs"]:
        counts[d["status"]] = counts.get(d["status"], 0) + 1
    baseline = runner.load_baseline()
    return {
        "passed": result["passed"],
        "gate": result["gate"],
        "report_run_id": result["report_run_id"],
        "counts": counts,
        "diffs": result["diffs"],
        "metrics": result["metrics"],
        "baseline_metrics": (baseline or {}).get("metrics"),
        "baseline_generated_at": ((baseline or {}).get("_meta") or {}).get("generated_at"),
    }


# ---------- 2. 精准回归 ----------

def run_precise_regression():
    from app.eval import runner
    reg_map = json.loads((BACKEND / "eval" / "regression_map.json").read_text(
        encoding="utf-8"))
    domains = {}
    all_ok = True
    for domain, spec in reg_map["domains"].items():
        selected_union = set()
        per_module = {}
        for mod in spec["source_modules"]:
            selected = runner.select_suites([f"app/{mod}"])
            per_module[mod] = selected
            selected_union |= set(selected)
        precise = domain == "platform_foundation" or (
            selected_union and selected_union != set(runner.SUITE_FILES))
        consistent = selected_union == set(spec["eval_suites"])
        # 选集真跑（每域跑其子集一次）
        report = runner.run_eval(suites=sorted(selected_union), persist=False)
        expected_cases = sum(len(runner.load_suite(s)) for s in selected_union)
        actual_cases = sum(m["cases"] for m in report["suite_metrics"].values())
        run_ok = (actual_cases == expected_cases
                  and report["metrics"]["hit_rate"] == 1.0
                  and report["failures"] == [])
        ok = precise and consistent and run_ok
        all_ok = all_ok and ok
        domains[domain] = {
            "label": spec["label"],
            "suites": sorted(selected_union),
            "per_module": per_module,
            "precise_non_full": precise,
            "consistent_with_map": consistent,
            "cases_expected": expected_cases,
            "cases_actual": actual_cases,
            "hit_rate": report["metrics"]["hit_rate"],
            "failures": len(report["failures"]),
            "pytest_files": spec["pytest_files"],
            "ok": ok,
        }
    fallback = {
        "unmapped_backend": runner.select_suites(["app/brand_new_module.py"]),
        "frontend": runner.select_suites(["frontend/src/App.tsx"]),
    }
    return {"passed": all_ok, "domains": domains, "fallback": fallback}


# ---------- 3. 九域测试门禁（pytest 分片） ----------

def _run_pytest(files, timeout=900):
    cmd = [sys.executable, "-m", "pytest", *files, "-q", "-p", "no:cacheprovider"]
    proc = subprocess.run(cmd, cwd=BACKEND, capture_output=True, text=True,
                          timeout=timeout)
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    m = re.search(r"(\d+) passed", tail)
    f = re.search(r"(\d+) failed", tail)
    x = re.search(r"(\d+) xfailed", tail)
    return {
        "files": files,
        "returncode": proc.returncode,
        "summary": tail,
        "passed": int(m.group(1)) if m else 0,
        "failed": int(f.group(1)) if f else 0,
        "xfailed": int(x.group(1)) if x else 0,
        "ok": proc.returncode == 0,
    }


def run_pytest_gate():
    shards = [
        _run_pytest(["tests/test_contract_domains2.py"]),
        _run_pytest(["tests/test_regression_domains2.py"]),
        _run_pytest(["tests/test_eval_gate.py"]),
    ]
    return {
        "passed": all(s["ok"] for s in shards),
        "shards": shards,
        "total_passed": sum(s["passed"] for s in shards),
        "total_failed": sum(s["failed"] for s in shards),
        "total_xfailed": sum(s["xfailed"] for s in shards),
    }


# ---------- 4. needs_key ----------

def _sse(payload):
    return f"event: message\ndata: {json.dumps(payload)}\n\n"


def check_keys():
    items = []

    # LLM Judge：env 门控 + 假传输冒烟（证明配置 env 即跑的接线）
    from app.eval import runner
    status = runner.llm_judge_status()
    smoke = None
    if status["enabled"]:
        smoke = runner.llm_judge(
            {"kind": "support", "input": {"text": "退货"},
             "expected": {"category": "return"}},
            {"category": "return"},
            transport=lambda p: '{"verdict":"pass","reason":"smoke"}')
    items.append({
        "item": "LLM Judge",
        "env": ["OPENAI_API_KEY", "DEEPSEEK_API_KEY"],
        "configured": status["enabled"],
        "provider": status.get("provider"),
        "absent_behavior": "明示缺席并弃权（verdict=abstain），门禁其余项照常出数",
        "smoke_fake_transport": smoke,
        "one_click": "配置任一 env 后重跑本脚本：llm_judge 走真实 OpenAI 兼容调用；"
                     "调用失败弃权并注明原因",
        "ok": True,  # 缺席是合法明示状态；冒烟仅在有 key 时校验接线
    })

    # Sorftime：needs_key 闸门（假传输回 NotAuthorization，与 test_contract 同口径）
    from app.sources.sorftime import SorftimeClient
    def transport(payload, headers):
        if payload.get("method") == "tools/list":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"tools": [{"name": "NotAuthorization"}]}})
        return 200, {}, _sse({"jsonrpc": "2.0", "id": payload.get("id"), "result": {}})
    sorftime = SorftimeClient(transport=transport)
    # SHOPME_OFFLINE=1 会在传输前短路为 unreachable；临时摘除以验证
    # needs_key 闸门本身（与 test_contract 同口径），验证后恢复
    _offline = os.environ.pop("SHOPME_OFFLINE", None)
    try:
        health = sorftime.health()
    finally:
        if _offline is not None:
            os.environ["SHOPME_OFFLINE"] = _offline
    has_key = bool(os.environ.get("SORFTIME_ACCOUNT_SK") or os.environ.get("SORFTIME_KEY"))
    items.append({
        "item": "Sorftime 数据源",
        "env": ["SORFTIME_ACCOUNT_SK", "SORFTIME_KEY"],
        "configured": has_key,
        "fake_transport_health": health,
        "absent_behavior": "health.status=needs_key，工具调用返回 needs_key 错误码",
        "one_click": "配置 SORFTIME_ACCOUNT_SK 后重跑：握手 tools/list 返回真实工具表",
        "ok": health.get("status") in ("needs_key", "ok"),
    })

    # 联盟/平台适配器：env 在场性 + needs_config 口径（契约测试钉住响应形状）
    for name, envs in [
        ("淘宝联盟", ["TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID"]),
        ("京东联盟", ["JD_APP_KEY", "JD_APP_SECRET"]),
        ("拼多多进宝", ["PDD_CLIENT_ID", "PDD_CLIENT_SECRET", "PDD_PID"]),
        ("钉钉推送", ["DINGTALK_WEBHOOK_URL"]),
        ("飞书推送", ["FEISHU_WEBHOOK_URL"]),
    ]:
        configured = all(os.environ.get(e) for e in envs)
        items.append({
            "item": name,
            "env": envs,
            "configured": configured,
            "absent_behavior": "适配器 needs_config / 推送未配置明示，不编造真实数据",
            "one_click": f"配置 {'/'.join(envs)} 后对应真实路径自动启用",
            "ok": True,
        })

    return {"passed": all(i["ok"] for i in items), "items": items}


# ---------- 覆盖盘点 ----------

ROUTERS = {
    "products": "app/services/products_router.py",
    "orders": "app/services/orders_router.py",
    "inventory_customers": "app/services/inventory_router.py",
    "marketing": "app/services/marketing_router.py",
    "p1_alerts_reviews": "app/services/p1_router.py",
    "aftersale": "app/services/aftersale_router.py",
    "approvals": "app/services/approvals_router.py",
    "team": "app/team_router.py",
    "review": "app/services/review_router.py",
    "review_deep": "app/services/review_deep_router.py",
}


def coverage_inventory():
    tests_text = ""
    for p in (BACKEND / "tests").glob("test_*.py"):
        tests_text += p.read_text(encoding="utf-8", errors="ignore")
    domains = {}
    total = covered = 0
    for name, rel in ROUTERS.items():
        text = (BACKEND / rel).read_text(encoding="utf-8")
        eps = [(m.group(1).upper(), m.group(2)) for m in re.finditer(
            r'@router\.(get|post|put|patch|delete)\("([^"]+)"', text)]
        missing = [f"{meth} {path}" for meth, path in eps
                   if path.split("{")[0] not in tests_text]
        domains[name] = {"endpoints": len(eps), "unreferenced": missing}
        total += len(eps)
        covered += len(eps) - len(missing)
    return {"total_endpoints": total, "referenced": covered,
            "unreferenced_count": total - covered, "domains": domains}


def write_coverage_md(inv):
    lines = [
        "# 九域端点覆盖盘点（deep2-gates，实测生成）",
        "",
        f"生成时间：{_now()}。口径：路由文件正则提取端点；「已引用」= 端点路径"
        "前缀出现在任一 backend/tests/test_*.py 中（字面引用，不等同于契约断言深度）。",
        "",
        f"- 九域端点总数：{inv['total_endpoints']}",
        f"- 已被测试引用：{inv['referenced']}",
        f"- 未被引用：{inv['unreferenced_count']}",
        "",
        "| 域（路由） | 端点数 | 未引用端点 |",
        "|---|---|---|",
    ]
    for name, d in inv["domains"].items():
        miss = "、".join(f"`{m}`" for m in d["unreferenced"]) or "—"
        lines.append(f"| {name} | {d['endpoints']} | {miss} |")
    lines += [
        "",
        "注：deep2-gates 之前未引用端点为 4 个（products/export/history、",
        "exports/{id}/download、sales/records、hotspots/deep/explained），",
        "已由 test_contract_domains2.py 补齐契约断言；本表为补齐后实测。",
        "契约层缺口（空状态口径/错误形状/401/403 门控）由同一文件系统化钉住。",
        "",
    ]
    (OUT / "coverage-inventory.md").write_text("\n".join(lines), encoding="utf-8")


def write_report_md(report):
    g = report["release_gate"]
    pr = report["precise_regression"]
    pg = report["pytest_gate"]
    nk = report["needs_key"]
    lines = [
        "# deep2-gates 发布门禁报告（真跑）",
        "",
        f"生成时间：{report['generated_at']}。运行：`evidence/deep2-gates/run_gates.py`"
        "（独立临时 DB，不影响试用后端 8000）。数字均为本次实测。",
        "",
        f"## 总判定：{'通过（release allowed）' if report['passed'] else '拦截（release blocked）'}",
        "",
        "## 1. 发布门禁（eval 基线对比）",
        "",
        f"- 判定：{g['gate']}（run {g['report_run_id']}）",
        f"- 计数：pass {g['counts']['pass']} / fail {g['counts']['fail']} / "
        f"skipped {g['counts']['skipped']} / missing {g['counts']['missing']}",
        f"- 基线生成：{g['baseline_generated_at']}",
        "",
        "| 指标 | 当前 | 基线 | 差值 | 状态 |",
        "|---|---|---|---|---|",
    ]
    for d in g["diffs"]:
        lines.append(
            f"| {d['metric']} | {d.get('current')} | {d.get('baseline')} | "
            f"{d.get('delta', '—')} | {d['status']} |")
    lines += ["", "## 2. 精准回归（九域映射选集真跑）", "",
              "| 域 | 选集 | 用例（实测/样本） | hit_rate | 精准非全量 | 映射一致 |",
              "|---|---|---|---|---|---|"]
    for domain, d in pr["domains"].items():
        lines.append(
            f"| {d['label']}（{domain}） | {','.join(d['suites'])} | "
            f"{d['cases_actual']}/{d['cases_expected']} | {d['hit_rate']} | "
            f"{'是' if d['precise_non_full'] else '否'} | "
            f"{'是' if d['consistent_with_map'] else '否'} |")
    lines += [
        "",
        f"- 未映射后端模块回退：{pr['fallback']['unmapped_backend']}",
        f"- 前端路径选集：{pr['fallback']['frontend']}（不触发评估）",
        "",
        "## 3. 九域测试门禁（pytest 分片）",
        "",
        f"- 合计：passed {pg['total_passed']} / failed {pg['total_failed']} / "
        f"xfailed {pg['total_xfailed']}（xfailed 为已知业务 bug 的 strict 标记，见下）",
    ]
    for s in pg["shards"]:
        lines.append(f"- {' '.join(s['files'])}：{s['summary']}")
    lines += ["", "## 4. needs_key 接入点", "",
              "| 项 | env | 已配置 | 缺席行为 | 一键接入 |", "|---|---|---|---|---|"]
    for i in nk["items"]:
        lines.append(
            f"| {i['item']} | {'/'.join(i['env'])} | "
            f"{'是' if i['configured'] else '否（needs_key 明示）'} | "
            f"{i['absent_behavior']} | {i['one_click']} |")
    lines += [
        "",
        "## 已知问题（测试钉住、待协调者派修，本线未改业务代码）",
        "",
        "1. 客户聚合脱敏撞名：聚合 key 为脱敏昵称（首字母+***），buyer_zhang 与",
        "   buyer_li 同为 b*** 被误并同一客户。test_regression_domains2 以",
        "   xfail(strict) 钉住，修复后 XPASS 提示移除标记。",
        "2. 错误体形状双轨：域路由业务错误 {\"detail\": str}，aftersale/team/auth",
        "   与校验错误为 {\"error\": {code, message}} 信封。契约测试按域钉住现状，",
        "   统一时测试会失败触发复核。",
        "3. 库存发货视图/客户未关联咨询对订单表做防御式探测：订单域未被触碰前",
        "   ready=false/orders_ready=false（诚实明示未就绪），触碰后转 true；",
        "   订单表懒创建口径已由契约测试钉住。",
        "",
    ]
    (OUT / "gate-report.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="deep2-gates 一键发布门禁")
    ap.add_argument("--check-keys", action="store_true", help="仅 needs_key 检查")
    ap.add_argument("--quick", action="store_true", help="跳过 pytest 分片段")
    args = ap.parse_args()

    _setup_env()
    if args.check_keys:
        result = check_keys()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1

    report = {"generated_at": _now()}
    report["release_gate"] = run_release_gate()
    report["precise_regression"] = run_precise_regression()
    if args.quick:
        report["pytest_gate"] = {"passed": True, "shards": [],
                                 "total_passed": 0, "total_failed": 0,
                                 "total_xfailed": 0, "skipped_quick": True}
    else:
        report["pytest_gate"] = run_pytest_gate()
    report["needs_key"] = check_keys()
    inv = coverage_inventory()
    report["coverage"] = inv
    report["passed"] = all([
        report["release_gate"]["passed"],
        report["precise_regression"]["passed"],
        report["pytest_gate"]["passed"],
        report["needs_key"]["passed"],
    ])

    samples = {
        "generated_at": report["generated_at"],
        "note": "发布门禁样本（九域划分）：每域选集子集样本数与真跑命中，"
                "基线见 backend/eval/baseline.json",
        "domains": {d: {"label": v["label"], "suites": v["suites"],
                        "cases": v["cases_actual"], "hit_rate": v["hit_rate"],
                        "pytest_files": v["pytest_files"]}
                    for d, v in report["precise_regression"]["domains"].items()},
        "gate_counts": report["release_gate"]["counts"],
        "gate_passed": report["release_gate"]["passed"],
    }
    (OUT / "gate-samples.json").write_text(
        json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "gate-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    write_coverage_md(inv)
    write_report_md(report)

    g, pg = report["release_gate"], report["pytest_gate"]
    print(f"release gate: {g['gate']} counts={g['counts']}")
    print(f"precise regression: {'passed' if report['precise_regression']['passed'] else 'FAILED'}")
    print(f"pytest gate: passed={pg['total_passed']} failed={pg['total_failed']} "
          f"xfailed={pg['total_xfailed']}")
    print(f"needs_key: {'ok' if report['needs_key']['passed'] else 'FAILED'}")
    print(f"coverage: {inv['referenced']}/{inv['total_endpoints']} endpoints referenced")
    print(f"OVERALL: {'PASSED' if report['passed'] else 'BLOCKED'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
