"""E4 截图验收：本地库回放真实存量归因样本（白底默认态）。

口径：归因行/候选来自 trial-attribution-report.json 的真实存量样本
（80 条，分布与试用库只读统计一致）；详情回放时间线/scores 从试用库
只读导出同一 run 的 E1 trace 行。本地 SQLite 仅作验收载体，
截图标注「真实存量样本回放」，非真实经营数据冒充。
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EVID = Path(__file__).parent
DB_PATH = "/tmp/e4-shot.db"
PORT = 18790
for suffix in ("", "-wal", "-shm"):
    Path(DB_PATH + suffix).unlink(missing_ok=True)

env = {**os.environ,
       "COMMERCEPILOT_DB_PATH": DB_PATH,
       "COMMERCEPILOT_CHECKPOINT_PATH": "/tmp/e4-shot-ckpt.db",
       "ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "e4-shot-admin-pass",
       "CP_SERVE_FRONTEND": "1", "CP_OBS_POLLER": "0",
       "AUTOMATION_ENABLED": "0", "BACKUP_ENABLED": "0",
       "RATE_LIMIT_ENABLED": "0"}
for k in ("DATABASE_URL", "CP_TEST_DATABASE_URL"):
    env.pop(k, None)

# ---- 种子：真实样本回放进本地库
os.environ.update({k: env[k] for k in
                   ("COMMERCEPILOT_DB_PATH", "ADMIN_USERNAME",
                    "ADMIN_PASSWORD", "CP_OBS_POLLER")})
os.environ.pop("DATABASE_URL", None)
sys.path.insert(0, str(ROOT / "backend"))
from app import db  # noqa: E402
from app import observability_attribution as attr  # noqa: E402
from app.codex_kernel import observability_adapter as obs  # noqa: E402

db.init_db()
obs.ensure_e1_schema()
attr.ensure_attribution_schema()
report = json.loads((EVID / "trial-attribution-report.json")
                    .read_text(encoding="utf-8"))
samples = report["samples"]
c = db.conn()
try:
    for s in samples:
        c.execute(
            "INSERT OR IGNORE INTO runs(run_id, goal, status, run_status,"
            " result_quality, stop_reason, last_event_seq, created_at,"
            " updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (s["run_id"], s["goal"], s["run_status"], s["run_status"],
             s["result_quality"], s["stop_reason"], 0,
             s["created_at"], s["created_at"]))
        c.execute(
            "INSERT OR IGNORE INTO codex_run_map(run_id, engine)"
            " VALUES(?, 'codex')", (s["run_id"],))
        c.execute(
            "INSERT OR REPLACE INTO run_failure_attribution(run_id,"
            " category, tags_json, confidence, basis, signals_json,"
            " evidence_refs_json, method, model_status, run_status,"
            " result_quality, source_last_seq, candidate_generated,"
            " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (s["run_id"], s["category"], json.dumps(s["tags"]),
             s["confidence"], s["basis"],
             json.dumps({"goal": s["goal"], "run_status": s["run_status"],
                         "result_quality": s["result_quality"],
                         "stop_reason": s["stop_reason"]},
                        ensure_ascii=False),
             json.dumps([{"kind": "stop_reason",
                          "value": s["stop_reason"] or "—",
                          "note": "真实存量样本信号"}], ensure_ascii=False),
             "auto_rule", "disabled", s["run_status"],
             s["result_quality"], 0, 0, s["created_at"], s["created_at"]))
    for cand in report["candidates"]["items"]:
        c.execute(
            "INSERT OR IGNORE INTO attribution_golden_candidates("
            "candidate_id, fingerprint, run_id, category, goal, expected,"
            " basis, status, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (cand["candidate_id"], cand["fingerprint"],
             cand["source_run_id"], cand["category"], cand["goal"],
             cand["expected"], cand["basis"], "pending_review",
             cand["created_at"]))
        c.execute("UPDATE run_failure_attribution"
                  " SET candidate_generated=1 WHERE run_id=?",
                  (cand["source_run_id"],))
    c.commit()
finally:
    c.close()

# 详情回放：从试用库只读导出一条样本的 E1 trace/scores
detail_run = report["candidates"]["items"][0]["source_run_id"]
trial_env = Path.home() / "workspace/goals/commercepilot-agent" \
    / "hidden_files/trial.env"
trial = {}
for line in trial_env.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        trial[k.strip()] = v.strip().strip('"').strip("'")
import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402
conn = psycopg.connect(trial["DATABASE_URL"], autocommit=True,
                       row_factory=dict_row)
conn.execute("SET default_transaction_read_only = on")
trace_rows = conn.execute(
    "SELECT seq, event_type, agent, payload_json, created_at, executor,"
    " model, duration_ms, tokens_in, tokens_out, cost_usd, cost_note,"
    " node, trace_id, parent_id, observation_type FROM trace_events"
    " WHERE run_id=%s AND node='codex_observability' ORDER BY seq",
    (detail_run,)).fetchall()
score_rows = conn.execute(
    "SELECT trace_id, name, value, comment, created_at, source"
    " FROM trace_scores WHERE run_id=%s"
    " AND source='codex_observability'", (detail_run,)).fetchall()
conn.close()
c = db.conn()
try:
    for t in trace_rows:
        c.execute(
            "INSERT INTO trace_events(run_id, seq, event_type, agent,"
            " payload_json, created_at, executor, model, duration_ms,"
            " tokens_in, tokens_out, cost_usd, cost_note, node, trace_id,"
            " parent_id, observation_type)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (detail_run, t["seq"], t["event_type"], t["agent"],
             t["payload_json"] if isinstance(t["payload_json"], str)
             else json.dumps(t["payload_json"], ensure_ascii=False),
             str(t["created_at"]), t["executor"], t["model"],
             t["duration_ms"], t["tokens_in"], t["tokens_out"],
             t["cost_usd"], t["cost_note"], t["node"], t["trace_id"],
             t["parent_id"], t["observation_type"]))
    for s in score_rows:
        c.execute(
            "INSERT INTO trace_scores(trace_id, run_id, name, value,"
            " comment, created_at, source) VALUES(?,?,?,?,?,?,?)",
            (s["trace_id"], detail_run, s["name"], s["value"],
             s["comment"], str(s["created_at"]), s["source"]))
    # 标记已观测，避免本地面板 consume 用空事件重建覆盖导入的真实 trace；
    # 归因 updated_at 置最新使详情样本在列表首行
    detail_status = next(s["run_status"] for s in samples
                         if s["run_id"] == detail_run)
    c.execute(
        "INSERT OR REPLACE INTO codex_observation_state(run_id, engine,"
        " run_status, source_last_seq, trace_event_count, score_count,"
        " observed_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
        (detail_run, "codex", detail_status, 0, len(trace_rows),
         len(score_rows), "2026-12-23T00:00:00+00:00",
         "2026-12-23T00:00:00+00:00"))
    c.execute("UPDATE run_failure_attribution"
              " SET updated_at='2026-12-23T00:00:00+00:00'"
              " WHERE run_id=?", (detail_run,))
    c.commit()
finally:
    c.close()
print(f"seeded samples={len(samples)} detail_run={detail_run}"
      f" trace={len(trace_rows)} scores={len(score_rows)}")

# ---- 起本地后端 + Playwright 截图（白底默认态）
proc = subprocess.Popen(
    [str(ROOT / ".venv/bin/python"), "-m", "uvicorn", "app.main:app",
     "--host", "127.0.0.1", "--port", str(PORT)],
    cwd=str(ROOT / "backend"), env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/api/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(1)
    from playwright.sync_api import sync_playwright
    shots = ROOT / "docs/screenshots/v30-e4-m3"
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(f"http://127.0.0.1:{PORT}/admin.html#llm",
                  wait_until="networkidle")
        page.fill('input[placeholder="请输入用户名"]', "admin")
        page.fill('input[placeholder="请输入密码"]', "e4-shot-admin-pass")
        page.click('button[type="submit"]')
        page.wait_for_selector("text=失败归因（E4）", timeout=30000)
        page.wait_for_selector("text=已归因失败/低分运行", timeout=60000)
        page.wait_for_selector("text=回流 golden 候选（共 8 条", timeout=30000)
        bg = page.evaluate(
            "getComputedStyle(document.body).backgroundColor")
        print("body background:", bg)
        panel = page.locator("text=失败归因（E4）").first
        panel.scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        page.screenshot(path=str(shots / "e4-01-attribution-panel.png"))
        # 详情/回放：点第一条候选来源运行所在行的详情（列表首行）
        page.locator("button", has_text="详情/回放").first.click()
        page.wait_for_selector("text=归因详情", timeout=15000)
        page.locator("text=归因详情").first.scroll_into_view_if_needed()
        page.wait_for_timeout(800)
        page.screenshot(path=str(shots / "e4-02-attribution-detail.png"))
        browser.close()
    print("screenshots done")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
