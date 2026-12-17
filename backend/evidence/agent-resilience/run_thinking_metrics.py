"""思考能力优化指标生成：基线 vs 优化（开关对比，git-less）。

基线 = 生产规则计划(_rule_plan)+旧反思口径(legacy_reflect)；
优化 = improve_plan+结构化反思（冲突纠错/假设登记表）。
运行：cd backend && ../.venv/bin/python evidence/agent-resilience/run_thinking_metrics.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))

from app import agent_thinking as th  # noqa: E402


def main():
    metrics = th.evaluate_thinking()
    metrics["generated_at"] = datetime.now(timezone.utc).isoformat()
    metrics["line"] = "线2 思考能力优化（规划质量与反思深度）"
    out = Path(__file__).resolve().parent / "thinking-metrics.json"
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps(metrics["summary"], ensure_ascii=False, indent=2))
    print(f"written: {out}")


if __name__ == "__main__":
    main()
