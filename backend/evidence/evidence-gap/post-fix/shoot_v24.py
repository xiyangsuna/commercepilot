#!/usr/bin/env python3
"""v24 截图：证据不足清零轮真实呈现（真跑任务产物，不摆拍）。

01 降级结论（置信度徽标+缺口清单）：post-fix 审计 partial 运行
02 数据源健康矩阵：管理端 #sources
03 工具健康面板：管理端 #platform → 运行治理 → 工具健康
04 完整结论样本：审计 verified 运行
05 完整思考链一条线：审计运行详情（任务→推理→工具→结论→回执）
运行详情经 #agent 深链打开对应 run。
"""
import json, os, sys, urllib.request, http.cookiejar

BASE = "http://127.0.0.1:4173"
OUT = os.path.expanduser(
    "~/workspace/commercepilot/docs/screenshots/v24-evidence-gap")
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.expanduser(
        "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")


def load_recs():
    recs = {}
    for line in open(os.path.join(HERE, "audit-results-v2.jsonl")):
        line = line.strip()
        if line:
            r = json.loads(line)
            recs[r["id"]] = r
    return recs


def login_cookies(username, password):
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    req = urllib.request.Request(
        BASE + "/api/auth/login",
        data=json.dumps({"username": username,
                         "password": password}).encode(),
        headers={"Content-Type": "application/json"})
    with op.open(req, timeout=30) as r:
        body = json.loads(r.read().decode())
    cookies = [{"name": c.name, "value": c.value, "domain": "127.0.0.1",
                "path": "/"} for c in cj]
    return cookies, body


def main():
    os.makedirs(OUT, exist_ok=True)
    recs = load_recs()
    degraded = next((r for r in recs.values()
                     if r["quality"] == "partial" and r.get("receipt_ok")), None)
    verified = next((r for r in recs.values()
                     if r["quality"] == "verified" and r.get("receipt_ok")), None)
    chain = verified or degraded
    print("degraded:", degraded and (degraded["id"], degraded["run_id"]))
    print("verified:", verified and (verified["id"], verified["run_id"]))
    if not degraded:
        print("no degraded run"); return 1

    from playwright.sync_api import sync_playwright
    owner_cookies, owner_body = login_cookies("sang", ENV["OWNER_PASSWORD"])
    admin_cookies, _ = login_cookies("admin", ENV["ADMIN_PASSWORD"])

    def session_script(user, role, frontends):
        return ("localStorage.setItem('cp_session', JSON.stringify({user:"
                f"{{username:'{user}',role:'{role}'}},frontends:"
                f"{json.dumps(frontends)},source:'backend'}}))")

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies(owner_cookies)
        ctx.add_init_script(session_script("sang", "owner", ["ops"]))
        page = ctx.new_page()

        def open_run(run_id):
            page.goto(BASE + f"/#/agent/runs/{run_id}", wait_until="networkidle")
            page.wait_for_timeout(4000)

        # 01 降级结论呈现
        open_run(degraded["run_id"])
        try:
            el = page.locator("text=置信度").first
            el.scroll_into_view_if_needed(timeout=8000)
            page.wait_for_timeout(1000)
        except Exception:
            pass
        page.screenshot(path=os.path.join(OUT, "01-degraded-conclusion.png"))
        print("01 done")

        # 04 完整结论样本
        if verified:
            open_run(verified["run_id"])
            try:
                el = page.locator("text=置信度").first
                el.scroll_into_view_if_needed(timeout=8000)
                page.wait_for_timeout(1000)
            except Exception:
                pass
            page.screenshot(path=os.path.join(OUT, "04-verified-conclusion.png"))
            print("04 done")

        # 05 完整思考链一条线：滚到时间线顶部（任务开始→推理→工具→
        # 结论→回执同屏长图：高视口 + 内部滚动容器回顶）
        open_run(chain["run_id"])
        page.wait_for_timeout(2000)
        page.evaluate("""() => {
          const els = document.querySelectorAll('*');
          for (const el of els) {
            if (el.scrollHeight > el.clientHeight + 200) el.scrollTop = 0;
          }
          window.scrollTo(0, 0);
        }""")
        page.wait_for_timeout(1500)
        page.set_viewport_size({"width": 1440, "height": 2600})
        page.wait_for_timeout(1500)
        page.screenshot(path=os.path.join(OUT, "05-thinking-chain.png"))
        print("05 done")
        ctx.close()

        # 管理端
        actx = browser.new_context(viewport={"width": 1440, "height": 1000})
        actx.add_cookies(admin_cookies)
        actx.add_init_script(session_script("admin", "admin", ["ops", "admin"]))
        apage = actx.new_page()
        apage.goto(BASE + "/admin.html#sources", wait_until="networkidle")
        apage.wait_for_timeout(4000)
        try:
            el = apage.locator("text=数据源健康矩阵").first
            el.scroll_into_view_if_needed(timeout=8000)
            apage.wait_for_timeout(800)
        except Exception:
            pass
        apage.screenshot(path=os.path.join(OUT, "02-source-health-matrix.png"))
        print("02 done")

        apage.goto(BASE + "/admin.html#platform", wait_until="networkidle")
        apage.wait_for_timeout(4000)
        try:
            gov = apage.locator("button, [role='tab']").filter(
                has_text="运行治理").first
            gov.click(timeout=8000)
            apage.wait_for_timeout(2500)
            tab = apage.locator("button, [role='tab']").filter(
                has_text="工具健康").first
            tab.click(timeout=8000)
            apage.wait_for_timeout(3000)
        except Exception as e:
            print("tool-health tab click failed:", e)
        apage.screenshot(path=os.path.join(OUT, "03-tool-health-panel.png"))
        print("03 done")
        browser.close()
    print("screenshots ->", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
