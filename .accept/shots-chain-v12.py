import sys, json, urllib.request
from playwright.sync_api import sync_playwright
PASS = sys.argv[1]
BASE = "http://127.0.0.1:4173"
OUT = "/home/hatch/workspace/commercepilot/docs/screenshots"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/home/hatch/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome", args=["--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(BASE + "/", wait_until="networkidle", timeout=60000)
    pg.fill('input[autocomplete="username"]', "admin")
    pg.fill('input[type="password"]', PASS)
    pg.get_by_role("button", name="登录").click()
    pg.wait_for_timeout(7000)
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button,a')]; const t=els.find(e=>e.textContent.trim()==='Agent 团队'); if(t) t.click(); }""")
    pg.wait_for_timeout(3500)
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button,[role=tab]')]; const t=els.find(e=>e.textContent.trim().startsWith('深度分析')); if(t) t.click(); }""")
    pg.wait_for_timeout(4000)
    # 填问题并生成计划
    ta = pg.locator("textarea").first
    ta.fill("车载收纳现在入场晚不晚")
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button')]; const t=els.find(e=>/生成.*计划|调查计划/.test(e.textContent)); if(t) t.click(); }""")
    pg.wait_for_timeout(6000)
    pg.screenshot(path=f"{OUT}/v12-ops-chain-plan.png")
    print("plan shot")
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button')]; const t=els.find(e=>/按计划执行|确认.*执行|开始.*分析|执行调查/.test(e.textContent)); if(t) t.click(); }""")
    pg.wait_for_timeout(12000)
    pg.screenshot(path=f"{OUT}/v12-ops-chain-running.png")
    print("running shot")
    for i in range(24):
        pg.wait_for_timeout(10000)
        done = pg.evaluate("""() => /证据不足|结论|置信度/.test(document.body.innerText) && !/运行中|正在/.test(document.body.innerText.slice(0,4000))""")
        txt = pg.evaluate("""() => document.body.innerText.slice(0,300)""")
        print(i, txt[:60].replace(chr(10),' '))
        if done: break
    pg.screenshot(path=f"{OUT}/v12-ops-chain-done.png")
    print("done shot")
    b.close()
