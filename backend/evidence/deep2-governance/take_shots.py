"""Playwright 截图：治理控制台菜单全貌 + 每项关键页（8001 临时实例）。"""
import os
import sys
from pathlib import Path

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(__file__).resolve().parents[3] / "docs" / "screenshots"
BASE = "http://127.0.0.1:8899/admin.html"
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome")

ROUTES = [
    ("管理概览", "v13-gov-overview.png"),
    ("用户管理", "v13-gov-users.png"),
    ("用户详情", "v13-gov-user-detail.png"),
    ("个性化配置", "v13-gov-personal.png"),
    ("组织管理", "v13-gov-org.png"),
    ("安全管控", "v13-gov-security.png"),
    ("用户终端", "v13-gov-terminals.png"),
    ("模型管理", "v13-gov-models.png"),
    ("数字员工", "v13-gov-employees.png"),
    ("AI 资产管理", "v13-gov-assets.png"),
    ("订阅与用量", "v13-gov-usage.png"),
    ("数据统计", "v13-gov-stats.png"),
    ("日志审计", "v13-gov-audit.png"),
    ("网页发布", "v13-gov-publish.png"),
    ("开放平台", "v13-gov-openplatform.png"),
    ("集成管理", "v13-gov-integrations.png"),
]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME,
                                    args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.goto(BASE, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(1500)
        # 登录（admin 临时账号）
        inputs = page.locator("input")
        inputs.nth(0).fill("admin")
        inputs.nth(1).fill("shot-admin-pass-1")
        page.get_by_role("button", name="登录").first.click()
        page.wait_for_timeout(3500)
        results = []
        for label, fname in ROUTES:
            page.get_by_text(label, exact=True).first.click()
            page.wait_for_timeout(2800)
            page.screenshot(path=str(OUT / fname), full_page=True)
            results.append(fname)
            print("shot", fname)
        # 菜单全貌：概览页视口版（侧边栏六分组全貌）
        page.get_by_text("管理概览", exact=True).first.click()
        page.wait_for_timeout(1800)
        page.screenshot(path=str(OUT / "v13-gov-menu.png"))
        results.append("v13-gov-menu.png")
        browser.close()
    print("DONE", len(results))


if __name__ == "__main__":
    sys.exit(main())
