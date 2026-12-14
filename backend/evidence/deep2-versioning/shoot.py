"""版本中心 Playwright 截图：总览 + diff 页（8001 临时实例 + vite dev 5174）。

运行：cd backend && NO_PROXY=127.0.0.1,localhost ../.venv/bin/python \
  evidence/deep2-versioning/shoot.py
输出：docs/screenshots/v13-versioning.png、v13-versioning-diff.png
"""
import os
from pathlib import Path

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
SHOTS = REPO / "docs" / "screenshots"
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome")
BASE = f"http://127.0.0.1:{os.environ.get('SHOT_VITE_PORT', '5174')}/admin.html"


def main():
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME,
                                    args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(BASE, wait_until="networkidle", timeout=60000)
        page.fill('input[placeholder="请输入用户名"]', "admin")
        page.fill('input[placeholder="请输入密码"]', "shot-admin-password")
        page.keyboard.press("Enter")
        page.wait_for_timeout(4000)
        # 进入版本中心
        page.click('text=版本中心', timeout=15000)
        # 等资产表真实数据渲染（骨架屏消失、Prompt 行出现）
        page.wait_for_selector("table tbody tr", timeout=60000)
        page.wait_for_function(
            "() => document.body.innerText.includes('深度分析结论')",
            timeout=60000)
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / "v13-versioning.png"),
                        full_page=True)
        print("overview shot done", flush=True)
        # 打开第一个 Prompt 资产时间线（v2 已发布，自动对比 v1→v2）
        page.select_option("select", index=1) if False else None
        rows = page.locator("table tbody tr")
        clicked = False
        for i in range(rows.count()):
            if "Prompt 模板" in rows.nth(i).inner_text():
                rows.nth(i).locator("button").first.click()
                clicked = True
                break
        assert clicked, "未找到 Prompt 资产行"
        page.wait_for_timeout(3500)
        # 滚到 diff 区
        page.locator("text=版本对比 v1").first.scroll_into_view_if_needed()
        page.wait_for_timeout(1200)
        page.screenshot(path=str(SHOTS / "v13-versioning-diff.png"),
                        full_page=True)
        print("diff shot done", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
