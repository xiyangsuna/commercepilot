import sys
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
    pg.wait_for_timeout(4000)
    for tab, shot in [("待批准集合","team-approvals"),("协作流水线","team-pipelines"),("协作图","team-graph"),("运行回放","team-replay"),("深度分析","team-analysis"),("知识库","team-knowledge"),("我的运行","team-runs")]:
        ok = pg.evaluate("""(label) => { const els=[...document.querySelectorAll('button,[role=tab]')]; const t=els.find(e=>e.textContent.trim().startsWith(label)); if(t){t.click(); return true;} return false; }""", tab)
        print(tab, ok)
        pg.wait_for_timeout(4500)
        pg.screenshot(path=f"{OUT}/v12-ops-{shot}.png")
    b.close()
print("team shots done")
