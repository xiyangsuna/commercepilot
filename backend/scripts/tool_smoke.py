#!/usr/bin/env python3
"""工具活体冒烟健康检查（可重复运行；CI 契约见 docs/tool-health-plan.md）。

用法：
  python scripts/tool_smoke.py              # 全量冒烟，落库供健康面板
  python scripts/tool_smoke.py --ci         # CI 模式：有 fail 即非零退出
  python scripts/tool_smoke.py --tools calc_profit,query_weather
  python scripts/tool_smoke.py --allow-writes   # 写工具真实执行（隔离库用）
  python scripts/tool_smoke.py --json       # JSON 报告输出
  python scripts/tool_smoke.py --no-persist # 不落库

退出码：0=无 fail；1=存在 fail（坏工具）；2=冒烟框架异常。
needs_config / network_degraded 不判失败（配置缺口与环境问题单列呈现）。
"""
import argparse
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def main() -> int:
    ap = argparse.ArgumentParser(description="CommercePilot 工具活体冒烟")
    ap.add_argument("--ci", action="store_true", help="CI 模式（fail 即非零退出）")
    ap.add_argument("--tools", default="", help="逗号分隔的工具名子集")
    ap.add_argument("--allow-writes", action="store_true",
                    help="写工具真实执行（默认跳过，gate 验证代替）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    ap.add_argument("--no-persist", action="store_true", help="不落库")
    args = ap.parse_args()

    from app import db
    db.init_db()
    from app import tool_health

    tools = [t.strip() for t in args.tools.split(",") if t.strip()] or None
    try:
        report = tool_health.run_smoke(
            tools=tools, allow_writes=args.allow_writes,
            persist=not args.no_persist,
            source="ci" if args.ci else "script")
    except Exception as e:
        print(f"冒烟框架异常：{type(e).__name__}: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"工具冒烟 {report['run_id']}：共 {report['total']} 个工具，"
              f"健康 {report['healthy']}（{report['healthy_rate']}），"
              f"落库={'是' if report.get('persisted') else '否'}")
        print(f"状态分布：{report['summary']}")
        for r in report["results"]:
            mark = "OK " if r["ok"] else "BAD"
            print(f"[{mark}] {r['tool']:<32} {r['status']:<16} "
                  f"{r['latency_ms']:>6}ms  {r['detail'][:80]}")
        if report["failures"]:
            print("\n失败工具（须修复或下线）：")
            for r in report["failures"]:
                print(f"  - {r['tool']}: {r['error_kind']} {r['error_summary'][:160]}")
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
