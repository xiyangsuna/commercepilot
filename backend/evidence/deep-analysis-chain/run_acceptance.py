"""验收真跑：车载收纳现在入场晚不晚（真实源，无 SHOPME_OFFLINE）。

用法：cd backend && ~/workspace/commercepilot/.venv/bin/python evidence/deep-analysis-chain/run_acceptance.py
产出：chain-run.json（完整链条）、summary.md（验收数字与口径）。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import db

db.init_db()
from app.services.knowledge import load_seed_playbooks

load_seed_playbooks()
try:
    from app.services.defaults import seed_all

    print("defaults:", seed_all())
except Exception as e:
    print("defaults seed skipped:", e)

from app.agents.analysis_chain import make_plan, start_chain

QUESTION = "车载收纳现在入场晚不晚"
plan = make_plan(QUESTION, "both", 10000)
print("decision:", plan["understanding"]["decision_type"], plan["understanding"]["keyword"])
print("sub_questions:", len(plan["plan"]["sub_questions"]))

run = start_chain(QUESTION, "both", 10000,
                  sub_questions=plan["plan"]["sub_questions"], wait=True)
out_dir = Path(__file__).resolve().parent
(out_dir / "chain-run.json").write_text(
    json.dumps(run, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

concl = run.get("conclusion") or {}
real_ev = [e for e in run["evidence"] if not e["is_demo"]]
lines = [
    "# 验收真跑：车载收纳现在入场晚不晚（六阶段深度链条）",
    "",
    f"- run_id：{run['run_id']}，状态：{run['status']}",
    f"- 决策类型：{run['understanding']['decision_type']}，关键词：{run['keyword']}",
    f"- 子问题：{len(run['plan']['sub_questions'])} 个",
    f"- 证据：{len(run['evidence'])} 条（非演示 {len(real_ev)} 条）",
    f"- 专家发现：{len(run['findings'])} 条",
    f"- Critic 质疑-回应：{len(run['critic_pairs'])} 对",
    f"- 结论：{concl.get('verdict')}（{concl.get('verdict_label')}）",
    f"- 置信度：{(concl.get('confidence') or {}).get('score')}（{(concl.get('confidence') or {}).get('level')}）",
    f"- 门槛：passed={ (concl.get('gate') or {}).get('passed') }，"
    f"独立来源 {(concl.get('gate') or {}).get('independent_source_count')}，"
    f"带价样本 {(concl.get('gate') or {}).get('priced_count')}",
    "",
    "## 各阶段耗时",
    "",
    "| 阶段 | 状态 | 耗时ms |",
    "|---|---|---|",
]
for s in run["stages"]:
    lines.append(f"| {s['label']} | {s['status']} | {s['duration_ms']} |")
lines += ["", "## 工具调用", ""]
for t in run["tool_calls"]:
    lines.append(f"- {t['tool']}：{t['status']}（{t.get('duration_ms')}ms）")
lines += ["", "## 结论正文", "", concl.get("conclusion") or "（无）", ""]
if concl.get("missing_items"):
    lines += ["## 缺失项", ""] + [f"- {m}" for m in concl["missing_items"]] + [""]
sens = concl.get("sensitivity") or {}
lines += ["## 敏感度", "", f"- 状态：{sens.get('status')}",
          f"- 说明：{sens.get('insufficient_note') or '见 summary_lines'}"]
for l in sens.get("summary_lines") or []:
    lines.append(f"- {l}")
lines += ["", "## 口径", "",
          "- 真实源：domestic_price 回退链（苏宁等，无 key 时按真实状态记录，不回退演示冒充）",
          "- 专家：无 LLM key 时规则专家（确定性，基于证据数字）",
          "- 门槛：独立来源<2 或 Critic 未跑完 或 带价样本不足 → 证据不足",
          "- 完整链条 JSON：chain-run.json"]
(out_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
