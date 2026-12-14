import sys, time, json, urllib.request, http.cookiejar
from playwright.sync_api import sync_playwright

PASS = sys.argv[1]
BASE = "http://127.0.0.1:4173"
API = "http://127.0.0.1:8000"
OUT = "/home/hatch/workspace/commercepilot/docs/screenshots"

op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_login = op.open(urllib.request.Request(API + "/api/auth/login", data=json.dumps({"username": "admin", "password": PASS}).encode(), headers={"Content-Type": "application/json"}))
_cookie = _login.headers.get("Set-Cookie", "").split(";")[0]
print("cookie ok:", bool(_cookie))
def _req(url, data=None):
    h = {"Content-Type": "application/json", "Cookie": _cookie}
    return op.open(urllib.request.Request(url, data=json.dumps(data).encode() if data else None, headers=h))
resp = _req(API + "/api/analysis/chain/start", {"question": "车载收纳现在入场晚不晚", "category": "车载收纳", "market": "domestic"})
run = json.load(resp)
rid = run.get("run_id") or run.get("id")
print("chain run:", rid, run.get("status"))

def get_status():
    try:
        r = _req(API + f"/api/analysis/chain/{rid}")
        return json.load(r)
    except Exception as e:
        return {"status": "?", "err": str(e)}

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/home/hatch/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome", args=["--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(BASE + "/", wait_until="networkidle", timeout=60000)
    pg.fill('input[autocomplete="username"]', "admin")
    pg.fill('input[type="password"]', PASS)
    pg.get_by_role("button", name="登录").click()
    pg.wait_for_timeout(6000)
    loc = pg.locator("aside, nav").get_by_text("Agent 团队", exact=True).first
    loc.scroll_into_view_if_needed(timeout=8000)
    loc.click(timeout=8000)
    pg.wait_for_timeout(2500)
    try:
        pg.get_by_role("tab", name="深度分析").click(timeout=4000)
    except Exception:
        pg.get_by_text("深度分析", exact=True).first.click(timeout=4000)
    pg.wait_for_timeout(3000)
    # 选中刚启动的运行（如有列表项）
    try:
        pg.get_by_text(rid[:12], exact=False).first.click(timeout=3000)
    except Exception:
        pass
    # 运行中截图：轮询到 gather/experts 阶段
    shot_running = False
    for _ in range(40):
        st = get_status()
        stages = st.get("stages") or []
        cur = next((s.get("key") for s in stages if s.get("status") == "running"), None)
        print("status:", st.get("status"), "current:", cur)
        if cur in ("gather", "experts", "critic") and not shot_running:
            pg.wait_for_timeout(2000)
            pg.screenshot(path=f"{OUT}/v11-ops-team-analysis-running.png")
            shot_running = True
            print("running shot done")
        if st.get("status") in ("completed", "done", "failed", "error"):
            break
        time.sleep(4)
    pg.wait_for_timeout(4000)
    pg.screenshot(path=f"{OUT}/v11-ops-team-analysis-done.png")
    print("done shot, running_shot=", shot_running)
    b.close()
