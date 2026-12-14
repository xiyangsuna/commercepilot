import sys
from playwright.sync_api import sync_playwright

PASS = sys.argv[1]
BASE = "http://127.0.0.1:4173"
OUT = "/home/hatch/workspace/commercepilot/docs/screenshots"

OPS = [
    ("today", "今日待办"),
    ("selection", "选品决策"),
    ("listing", "上架物料"),
    ("products", "在售商品"),
    ("orders", "订单管理"),
    ("aftersale", "售后工单"),
    ("inventory", "库存台账"),
    ("shipments", "发货记录"),
    ("customers", "客户档案"),
    ("reviews", "评价管理"),
    ("support", "客服处理"),
    ("marketing", "活动策划"),
    ("hotspots", "热点日报"),
    ("alerts", "经营告警"),
    ("review", "经营复盘"),
    ("team", "Agent 团队"),
]

def click_nav(pg, label):
    loc = pg.locator("aside, nav").get_by_text(label, exact=True).first
    loc.scroll_into_view_if_needed(timeout=8000)
    loc.click(timeout=8000)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/home/hatch/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome", args=["--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(BASE + "/", wait_until="networkidle", timeout=60000)
    pg.fill('input[autocomplete="username"]', "admin")
    pg.fill('input[type="password"]', PASS)
    pg.get_by_role("button", name="登录").click()
    pg.wait_for_timeout(7000)
    for key, label in OPS:
        try:
            click_nav(pg, label)
        except Exception as e:
            print("nav fail", key, str(e)[:100])
            continue
        pg.wait_for_timeout(4500)
        pg.screenshot(path=f"{OUT}/v12-ops-{key}.png")
        print("ops", key, "done")
    try:
        click_nav(pg, "Agent 团队")
        pg.wait_for_timeout(3000)
        for tab, shot in [("待批准集合", "team-approvals"), ("协作流水线", "team-pipelines"), ("协作图", "team-graph"), ("运行回放", "team-replay"), ("深度分析", "team-analysis"), ("知识库", "team-knowledge"), ("我的运行", "team-runs")]:
            try:
                pg.get_by_role("tab", name=tab).click(timeout=4000)
            except Exception:
                pg.get_by_text(tab, exact=True).first.click(timeout=4000)
            pg.wait_for_timeout(5000)
            pg.screenshot(path=f"{OUT}/v12-ops-{shot}.png")
            print("team tab", shot, "done")
    except Exception as e:
        print("team tabs fail", str(e)[:150])
    b.close()
print("ops screenshots done")
