"""domain-team-center 证据运行：真实 DB 副本上跑团队中心全接口。

- 用 sqlite backup API 复制 backend/data/commercepilot.db 到证据目录
  work.db（不触碰线上库；WAL 安全）。
- 在副本上真实执行：一次团队运行（run_team）、一次深度分析链
  （create_run + run_chain 同步跑完六阶段）、一张客服工单。
- 调用 team 服务产出 overview / supervisor 生成+批准样本 / 回放 /
  流水线 / 工作台 / 驻场卡 / 图 / 渠道 JSON 落证据目录。
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))

# 1) 备份真实库到证据副本
src = BACKEND / "data" / "commercepilot.db"
dst = EVIDENCE / "work.db"
if dst.exists():
    dst.unlink()
s = sqlite3.connect(str(src))
d = sqlite3.connect(str(dst))
s.backup(d)
d.close()
s.close()

os.environ["COMMERCEPILOT_DB_PATH"] = str(dst)
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(EVIDENCE / "work-ckpt.db")
os.environ["SHOPME_OFFLINE"] = "1"

from app import db
from app.services import team

db.init_db()
team.ensure_schema()


def dump(name, payload):
    (EVIDENCE / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    print(f"wrote {name}")


# 2) 真实执行：团队运行 + 分析链 + 工单（在副本上）
from app.agents.graph import run_team
from app.agents import analysis_chain
from app.services.support import make_ticket

team_run = run_team("帮我看看车载香氛选品，值得做吗", "all")
print("team run:", team_run["run_id"], team_run["status"])

chain = analysis_chain.create_run("车载香氛现在入场晚不晚", "both", 10000)
chain_id = chain["id"] if isinstance(chain, dict) else chain
analysis_chain.run_chain(chain_id)
chain_state = analysis_chain.get_run(chain_id)
print("chain:", chain_id, chain_state["status"],
      (chain_state.get("conclusion") or {}).get("verdict"))

ticket = make_ticket("下单三天了还没发货，麻烦帮我催一下")
print("ticket:", ticket["id"], ticket["status"])

# 3) 团队中心接口样本
ov = team.overview()
dump("overview.json", ov)
print("overview summary:", json.dumps(ov["summary"], ensure_ascii=False))
for a in ov["agents"]:
    print(f"  {a['id']:<11} runs={a['today_runs']} outputs={a['today_outputs']} "
          f"pending={a['pending_approvals']} state={a['status']['state']}")

dump("pipelines.json", team.pipelines())
dump("workbench-selector.json", team.workbench("Selector"))
dump("workbench-support.json", team.workbench("Support"))
dump("resident-products.json", team.resident("products"))
dump("resident-customers.json", team.resident("customers"))
dump("graph.json", team.graph())
dump("channels.json", team.channels())

# 4) Supervisor 生成 + 批准样本
gen = team.generate_today()
dump("supervisor-today.json", gen)
print("supervisor created:", gen["created_count"], gen["by_type"])
gen2 = team.generate_today()
print("supervisor dedupe second run created:", gen2["created_count"],
      "skipped:", gen2["skipped_existing"])

approvals = []
todos = team.list_todos(status="pending")["items"]
for t in todos:
    if t["type"] in ("selection_suggestion", "support_approval"):
        res = team.approve_todo(t["id"], actor="evidence-run")
        approvals.append({"todo_id": t["id"], "type": t["type"],
                          "action": res["action"]})
        print("approved:", t["type"], res["action"]["kind"])
        break
dump("supervisor-approvals.json", {"approvals": approvals,
                                   "todos_after": team.list_todos()})

# 5) 回放样本：分析链 + 团队运行
dump("replay-chain.json", team.replay(chain_id))
dump("replay-team-run.json", team.replay(team_run["run_id"]))
rp = team.replay(chain_id)
print("replay chain timeline:", rp["total"], "events; stages:",
      rp["summary"]["stage_records"], "; cost_usd:", rp["summary"]["total_cost_usd"])
print("done")
