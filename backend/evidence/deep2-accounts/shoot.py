"""Playwright 截图：注册页 + 管理后台用户管理页（8001 隔离服务）。"""
import os
from pathlib import Path

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8001"
OUT = Path(__file__).resolve().parents[3] / "docs" / "screenshots"
CHROME = str(Path.home() / ".cache/ms-playwright/chromium-1248/chrome-linux64/chrome")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        # ---- 注册页 ----
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(BASE + "/", wait_until="networkidle")
        page.get_by_role("button", name="还没有账号？立即注册").click()
        page.get_by_placeholder("3–64 位字母、数字、下划线、点或连字符").fill("newbie1")
        page.get_by_placeholder("请输入密码").fill("newbie-pass-123")
        page.get_by_placeholder("请再次输入密码").fill("newbie-pass-123")
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / "v13-register.png"), full_page=True)
        page.get_by_role("button", name="注册", exact=True).click()
        page.get_by_text("注册成功").wait_for(timeout=10000)
        # 注册账号真实登录验证
        page.get_by_placeholder("请输入密码").fill("newbie-pass-123")
        page.get_by_role("button", name="登录", exact=True).click()
        page.wait_for_timeout(2500)
        assert "newbie1" in page.content(), "注册账号登录后未进入运营端"
        page.close()

        # ---- 管理后台用户页（owner 登录）----
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/admin.html#users", wait_until="networkidle")
        page.get_by_placeholder("请输入用户名").fill("sang")
        page.get_by_placeholder("请输入密码").fill("shot-owner-pass-1")
        page.get_by_role("button", name="登录", exact=True).click()
        page.get_by_text("用户与角色管理").wait_for(timeout=15000)
        page.get_by_text("owner 所有者").first.wait_for(timeout=10000)
        page.get_by_text("开放注册").first.wait_for(timeout=10000)
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT / "v13-admin-users.png"), full_page=True)
        content = page.content()
        for marker in ("owner 所有者", "newbie1", "重置密码", "开放注册", "权限矩阵"):
            assert marker in content, f"用户页缺少标记: {marker}"
        browser.close()
    print("screenshots ok:", OUT / "v13-register.png", OUT / "v13-admin-users.png")


if __name__ == "__main__":
    main()
