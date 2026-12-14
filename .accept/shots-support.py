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
    for label, shot in [("客服处理","support"),("售后工单","aftersale"),("在售商品","products"),("活动策划","marketing")]:
        pg.evaluate("""(label) => { const els=[...document.querySelectorAll('button,a')]; const t=els.find(e=>e.textContent.trim().startsWith(label)); if(t) t.click(); }""", label)
        pg.wait_for_timeout(4500)
        pg.screenshot(path=f"{OUT}/v12-ops-{shot}.png")
        print(shot, "done")
    # 价格管理页签
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button,a')]; const t=els.find(e=>e.textContent.trim().startsWith('在售商品')); if(t) t.click(); }""")
    pg.wait_for_timeout(3500)
    pg.evaluate("""() => { const els=[...document.querySelectorAll('button,[role=tab]')]; const t=els.find(e=>e.textContent.trim().startsWith('价格管理')); if(t) t.click(); }""")
    pg.wait_for_timeout(3500)
    pg.screenshot(path=f"{OUT}/v12-ops-products-pricing.png")
    b.close()
print("done")
