"""Agent-first 改造截图：工作台/运行现场/审批卡/移动端/管理端门禁。

用法：先以 CP_SERVE_FRONTEND=1 启动后端（同源托管 frontend/dist），
再运行本脚本（环境变量 CP_SHOT_BASE 默认 http://127.0.0.1:8011，
CP_SHOT_USER/CP_SHOT_PASS 为登录账号）。脚本经 API 种子演示数据并
创建闭环 A 运行至 waiting_approval，再用 Playwright 截图落
docs/screenshots/v17-agent-first/。
"""
import json
import os
import sys
import time
import urllib.request
import http.cookiejar

BASE = os.environ.get("CP_SHOT_BASE", "http://127.0.0.1:8011")
USER = os.environ.get("CP_SHOT_USER", "admin")
PASS = os.environ.get("CP_SHOT_PASS", "shot-admin-2026")
OUT = os.path.join(os.path.dirname(__file__), "..", "..",
                   "docs", "screenshots", "v17-agent-first")

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=60) as r:
        return json.loads(r.read().decode() or "{}")


def main():
    os.makedirs(OUT, exist_ok=True)
    call("POST", "/api/auth/login", {"username": USER, "password": PASS})
    created = call("POST", "/api/agent/tasks", {
        "instruction": "检查最近7天订单和库存异常，优先处理影响发货的问题，给我可执行方案；不要给客户发消息，也不要下采购单",
        "context": {"domain": "orders", "shop_id": "demo-shop-001",
                    "resource_ids": [], "time_range": {"kind": "last_days", "days": 7}},
        "constraints": {"allow_external_send": False, "allow_purchase": False,
                        "allow_listing": False, "forbidden_actions": []},
        "budget": {"max_steps": 12, "max_wall_seconds": 300,
                   "max_credits": 3, "max_tool_calls": 40},
        "expected_artifacts": ["anomaly_report", "support_draft"],
        "idempotency_key": f"shot-{int(time.time())}",
    })
    run_id = created["run_id"]
    print("run:", run_id)
    snap = {}
    for _ in range(60):
        snap = call("GET", f"/api/agent/runs/{run_id}")
        if snap.get("run_status") in ("waiting_approval", "completed",
                                      "waiting_input", "failed"):
            break
        time.sleep(2)
    print("status:", snap.get("run_status"), snap.get("result_quality"))

    cookies = [{"name": c.name, "value": c.value, "domain": "127.0.0.1",
                "path": "/"} for c in cj]
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.add_cookies(cookies)
        ctx.add_init_script(
            "localStorage.setItem('cp_session', JSON.stringify("
            "{user:{username:'admin',role:'admin'},"
            "frontends:['ops','admin'],source:'backend'}))")
        page = ctx.new_page()
        page.goto(BASE + "/#/", wait_until="networkidle")
        page.wait_for_timeout(2500)
        page.screenshot(path=os.path.join(OUT, "agent-workspace.png"))
        page.goto(BASE + f"/#/agent/runs/{run_id}", wait_until="networkidle")
        page.wait_for_timeout(3000)
        page.screenshot(path=os.path.join(OUT, "agent-run-detail.png"))
        # 审批卡特写：滚动到审批区
        try:
            el = page.locator("button").filter(has_text="批准").first
            el.scroll_into_view_if_needed(timeout=5000)
            page.wait_for_timeout(800)
        except Exception:
            pass
        page.screenshot(path=os.path.join(OUT, "agent-approval-card.png"))
        # 管理端门禁
        page.goto(BASE + "/admin.html#eval", wait_until="networkidle")
        page.wait_for_timeout(3500)
        page.screenshot(path=os.path.join(OUT, "admin-gate-metrics.png"))
        # 移动端运行现场
        mctx = browser.new_context(viewport={"width": 390, "height": 844},
                                   is_mobile=True)
        mctx.add_cookies(cookies)
        mctx.add_init_script(
            "localStorage.setItem('cp_session', JSON.stringify("
            "{user:{username:'admin',role:'admin'},"
            "frontends:['ops','admin'],source:'backend'}))")
        mpage = mctx.new_page()
        mpage.goto(BASE + f"/#/agent/runs/{run_id}", wait_until="networkidle")
        try:
            mpage.wait_for_selector("text=等待批准", timeout=15000)
        except Exception:
            mpage.wait_for_timeout(4000)
        mpage.screenshot(path=os.path.join(OUT, "agent-run-mobile.png"))
        browser.close()
    print("screenshots ->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
