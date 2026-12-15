#!/usr/bin/env python3
"""覆盖率门禁（deep-rag-eval）：核心模块行覆盖阈值检查，可独立运行。

用法（backend/ 下，venv 已装 pytest-cov）：
    python scripts/coverage_gate.py                # 跑全量测试并检查
    python scripts/coverage_gate.py --reuse        # 复用已有 coverage JSON 只检查
    python scripts/coverage_gate.py --threshold 70 --json-out evidence/deep-rag-eval/coverage_gate.json

口径：pytest + pytest-cov 采集 app/ 行覆盖；核心模块逐个与阈值比对
（起步口径 ≥70%），任一核心模块低于阈值或测试失败 → 退出码非零并
输出逐模块实测与差距。实测数字为准，不预设达标结论。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
CORE_MODULES = [
    "app/services/knowledge.py",
    "app/services/selection.py",
    "app/services/support.py",
    "app/services/hotspots.py",
    "app/services/analysis.py",
    "app/agents/guardrails.py",
    "app/eval/runner.py",
    "app/eval/ab.py",
    "app/eval/rag_ab.py",
    "app/eval/llm_judge_baseline.py",
]
DEFAULT_COV_JSON = BACKEND_DIR / "evidence" / "deep-rag-eval" / "coverage.json"


def run_pytest_with_coverage(cov_json: Path, tests: str = "tests") -> int:
    cov_json.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # 临时目录放工作区而非 /tmp：长跑时 /tmp 可能被系统清理，导致
    # pytest tmp_path 中途消失、批量 setup error（2026-12-13 实测 183 errors）
    work_tmp = BACKEND_DIR / ".covgate-tmp"
    work_tmp.mkdir(parents=True, exist_ok=True)
    env["COVERAGE_FILE"] = str(work_tmp / ".coverage")
    env["TMPDIR"] = str(work_tmp)
    cmd = [sys.executable, "-m", "pytest", *tests.split(), "-q",
           f"--basetemp={work_tmp / 'pytest-basetemp'}",
           "--cov=app", f"--cov-report=json:{cov_json}",
           "--cov-report=term-missing:skip-covered", "-p", "no:cacheprovider",
           "--tb=short", "-rf",
           f"--junitxml={work_tmp / 'junit.xml'}"]
    # 并行与单测超时（插件可用时启用；CI 已装 pytest-xdist/pytest-timeout）：
    # xdist 按文件分发（loadfile），PG 模式 conftest 按 worker 隔离 schema
    import importlib.util as _ilu
    if _ilu.find_spec("xdist") is not None:
        cmd += ["-n", "auto", "--dist", "loadfile"]
    if _ilu.find_spec("pytest_timeout") is not None:
        cmd += ["--timeout=300"]
    print("运行:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=BACKEND_DIR, env=env)
    return proc.returncode


def load_coverage(cov_json: Path) -> dict:
    data = json.loads(Path(cov_json).read_text(encoding="utf-8"))
    out = {}
    for path, info in data.get("files", {}).items():
        norm = path.replace("\\", "/")
        if norm.startswith("app/"):
            rel = norm
        elif "/app/" in norm:
            rel = "app/" + norm.split("/app/", 1)[1]
        else:
            continue
        s = info.get("summary", {})
        out[rel] = {
            "covered_lines": s.get("covered_lines", 0),
            "num_statements": s.get("num_statements", 0),
            "percent_covered": round(s.get("percent_covered", 0.0), 2),
            "missing_lines": s.get("missing_lines", 0),
        }
    total = data.get("totals", {})
    return {"files": out,
            "total_percent": round(total.get("percent_covered", 0.0), 2),
            "total_statements": total.get("num_statements", 0)}


def check_gate(coverage: dict, threshold: float, core_modules=CORE_MODULES) -> dict:
    rows = []
    for mod in core_modules:
        info = coverage["files"].get(mod)
        if info is None:
            rows.append({"module": mod, "percent": None, "passed": False,
                         "detail": "覆盖率数据缺失（未被测试导入或路径不匹配）"})
            continue
        pct = info["percent_covered"]
        rows.append({"module": mod, "percent": pct,
                     "covered_lines": info["covered_lines"],
                     "num_statements": info["num_statements"],
                     "missing_lines": info["missing_lines"],
                     "passed": pct >= threshold,
                     "detail": "达标" if pct >= threshold else
                     f"低于阈值 {round(threshold - pct, 2)} 个百分点"})
    passed = all(r["passed"] for r in rows)
    return {"threshold": threshold, "passed": passed, "modules": rows,
            "total_percent": coverage["total_percent"],
            "total_statements": coverage["total_statements"],
            "core_modules": list(core_modules)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="核心模块覆盖率门禁")
    ap.add_argument("--threshold", type=float, default=70.0,
                    help="核心模块行覆盖阈值（%%，起步口径 70）")
    ap.add_argument("--reuse", action="store_true",
                    help="复用已有 coverage JSON，不重跑 pytest")
    ap.add_argument("--cov-json", default=str(DEFAULT_COV_JSON))
    ap.add_argument("--json-out", default=None, help="门禁结果 JSON 输出路径")
    ap.add_argument("--tests", default="tests")
    args = ap.parse_args(argv)
    cov_json = Path(args.cov_json)
    pytest_rc = 0
    if not args.reuse:
        pytest_rc = run_pytest_with_coverage(cov_json, tests=args.tests)
    if not cov_json.exists():
        print(f"覆盖率 JSON 不存在: {cov_json}（pytest 退出码 {pytest_rc}）")
        return 2
    coverage = load_coverage(cov_json)
    result = check_gate(coverage, args.threshold)
    result["pytest_returncode"] = pytest_rc
    result["cov_json"] = str(cov_json)
    print(f"\n核心模块覆盖率门禁（阈值 {args.threshold}%）")
    print(f"{'模块':<38} {'行覆盖%':>8} {'已覆盖/总行':>14}  判定")
    for r in result["modules"]:
        pct = f"{r['percent']:.2f}" if r["percent"] is not None else "—"
        lines = (f"{r.get('covered_lines', '—')}/{r.get('num_statements', '—')}"
                 if r["percent"] is not None else "—")
        print(f"{r['module']:<38} {pct:>8} {lines:>14}  "
              f"{'PASS' if r['passed'] else 'FAIL'}（{r['detail']}）")
    print(f"全仓 app/ 行覆盖：{result['total_percent']}%"
          f"（{result['total_statements']} 行）")
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(f"门禁结果: {out}")
    if pytest_rc != 0:
        print(f"pytest 失败（退出码 {pytest_rc}），门禁不通过")
        return 1
    print("门禁结论:", "通过" if result["passed"] else "不通过（见上 FAIL 明细）")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
