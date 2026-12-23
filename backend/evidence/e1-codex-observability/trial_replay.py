"""E1 试用栈回放验证：已有 codex run 事件离线消费（零 credits）。

从试用服务 EnvironmentFile 载入环境（不打印任何密钥值），对试用
PG 执行 consume_pending 追赶至覆盖率稳定，输出覆盖率/面板聚合/
data_time/v_run_cost 的计数证据（JSON 到 stdout）。
"""
import json
import os
import sys
from pathlib import Path

ENV_FILE = Path.home() / "workspace/goals/commercepilot-agent" \
    / "hidden_files/trial.env"
for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
os.environ["CP_OBS_POLLER"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import db  # noqa: E402
from app.codex_kernel import observability_adapter as obs  # noqa: E402

rounds = []
for _ in range(20):
    result = obs.consume_pending(limit=200)
    rounds.append({"consumed": result["consumed"],
                   "failed": result["failed"],
                   "pending": result["pending"],
                   "coverage": result["coverage"]["coverage_label"]})
    if result["pending"] == 0 or result["consumed"] == 0:
        break

panel = obs.panel_data(limit=10)
c = db.conn()
try:
    view = c.execute(
        "SELECT engine, COUNT(*) AS n, COALESCE(SUM(credits),0) AS credits"
        " FROM v_run_cost GROUP BY engine").fetchall()
    view_rows = [{k: r[k] for k in r.keys()} for r in view]
    dt = c.execute(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN data_time IS NOT NULL THEN 1 ELSE 0 END) AS filled"
        " FROM agent_evidence").fetchone()
    trace_n = c.execute(
        "SELECT COUNT(DISTINCT run_id) FROM trace_events"
        " WHERE node='codex_observability'").fetchone()[0]
    score_n = c.execute(
        "SELECT COUNT(DISTINCT run_id) FROM trace_scores"
        " WHERE source='codex_observability'").fetchone()[0]
finally:
    c.close()

print(json.dumps({
    "rounds": rounds,
    "coverage": panel["coverage"],
    "five_metrics": panel["five_metrics"],
    "cost": panel["cost"],
    "evidence_freshness": panel["evidence_freshness"],
    "langfuse_connection": panel["langfuse"]["connection_state"],
    "langfuse_label": panel["langfuse"]["connection_label"],
    "v_run_cost_by_engine": view_rows,
    "agent_evidence_data_time": {"total": dt["total"],
                                 "filled": dt["filled"]},
    "runs_with_trace": trace_n,
    "runs_with_scores": score_n,
    "recent_runs": panel["recent_runs"][:5],
}, ensure_ascii=False, indent=2, default=str))
