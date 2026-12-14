import sys, time
from playwright.sync_api import sync_playwright

PASS = sys.argv[1]
BASE = "http://127.0.0.1:4173"
OUT = "/home/hatch/workspace/commercepilot/docs/screenshots"

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/home/hatch/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome", args=["--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1440, "height": 1000})
    pg.goto(BASE + "/", wait_until="networkidle", timeout=60000)
    pg.fill('input[autocomplete="username"]', "admin")
    pg.fill('input[type="password"]', PASS)
    for attempt in range(4):
        pg.get_by_role("button", name="登录").click()
        pg.wait_for_timeout(8000)
        if pg.locator("textarea").count() or pg.get_by_text("今日待办", exact=True).count():
            break
        print("login attempt", attempt, "not in yet; body has fail:", "登录失败" in pg.locator("body").inner_text())
        pg.wait_for_timeout(12000)
    pg.evaluate("""() => {
      const els = [...document.querySelectorAll('button, a')];
      const el = els.find(e => e.textContent.trim() === 'Agent 团队');
      if (el) { el.scrollIntoView(); el.click(); }
    }""")
    pg.wait_for_timeout(2500)
    for _ in range(6):
        pg.evaluate("""() => {
          const els = [...document.querySelectorAll('[role=tab], button, a')];
          const el = els.find(e => e.textContent.trim() === '深度分析');
          if (el) el.click();
        }""")
        pg.wait_for_timeout(2500)
        if pg.locator("textarea").count():
            break
    pg.screenshot(path=f"{OUT}/v11-debug-analysis-tab.png")
    ta = pg.locator("textarea").first
    ta.wait_for(state="visible", timeout=15000)
    ta.fill("车载收纳现在入场晚不晚")
    pg.get_by_role("button", name="生成调查计划").click(timeout=8000)
    # 等计划出现
    for _ in range(30):
        pg.wait_for_timeout(3000)
        if pg.get_by_text("调查计划", exact=False).count() > 1 or pg.get_by_role("button", name="确认并执行").count() or pg.get_by_role("button", name="开始执行").count():
            break
    pg.screenshot(path=f"{OUT}/v11-ops-team-analysis-plan.png")
    print("plan shot done")
    for name in ["确认并执行", "开始执行", "确认计划并执行", "执行调查"]:
        try:
            pg.get_by_role("button", name=name).first.click(timeout=3000)
            print("clicked", name)
            break
        except Exception:
            continue
    # 运行中：等时间线出现运行态后截
    pg.wait_for_timeout(20000)
    pg.screenshot(path=f"{OUT}/v11-ops-team-analysis-running.png")
    print("running shot done")
    # 等完成：结论出现
    done = False
    for _ in range(60):
        pg.wait_for_timeout(5000)
        txt = pg.locator("body").inner_text()
        if "证据不足" in txt or "结论合成" in txt and ("置信度" in txt or "行动建议" in txt):
            done = True
            break
        if "已完成" in txt and "Critic" in txt:
            done = True
            break
    pg.wait_for_timeout(3000)
    pg.screenshot(path=f"{OUT}/v11-ops-team-analysis-done.png")
    print("done shot, detected=", done)
    b.close()
