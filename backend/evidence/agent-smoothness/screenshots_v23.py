#!/usr/bin/env python3
"""v23 丝滑度截图：试用站真跑选品任务，逐阶段截图。

阶段：规划里程碑/骨架预览 → 工具进度 → 结论分节 → 完成回执。
产物 docs/screenshots/v23-smoothness/。
"""
import os
import time

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:4173"
OUT = os.path.expanduser(
    "~/workspace/commercepilot/docs/screenshots/v23-smoothness")
os.makedirs(OUT, exist_ok=True)

ENV = {}
for line in open(os.path.expanduser(
        "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")
PASSWORD = ENV["OWNER_PASSWORD"]


def shot(page, name):
    path = os.path.join(OUT, name)
    page.screenshot(path=path)
    print("shot", name, flush=True)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.goto(BASE + "/#agent", wait_until="networkidle")
    page.wait_for_timeout(1500)
    # 登录（若出现登录表单）
    if page.locator("input[type=password]").count():
        page.get_by_placeholder("请输入用户名").fill("sang")
        page.get_by_placeholder("请输入密码").fill(PASSWORD)
        page.get_by_role("button", name="登录").click()
        page.wait_for_timeout(2500)
    page.goto(BASE + "/#agent", wait_until="networkidle")
    page.wait_for_timeout(1500)
    # 输入任务
    box = page.locator("textarea").first
    box.click()
    box.fill("综合分析宠物用品：先判断宠物喂食器值不值得做，再测算利润，最后给上架文案草稿")
    page.keyboard.press("Enter")
    # 阶段 1：规划里程碑/骨架预览（提交后 ~6s）
    page.wait_for_timeout(6000)
    shot(page, "01-planning-milestones.png")
    # 阶段 2：规划等待中（~25s，状态行阶段文案）
    page.wait_for_timeout(19000)
    shot(page, "02-planning-wait-status.png")
    # 等待工具执行（轮询页面文本出现工具卡/执行中）
    deadline = time.time() + 240
    got_tool = got_conclusion = False
    while time.time() < deadline:
        text = page.inner_text("body")
        if not got_tool and "已运行" in text:
            shot(page, "03-tool-progress.png")
            got_tool = True
        if not got_conclusion and ("结论" in text and "已完成" not in text[:200]):
            pass
        if "本次你只需点" in text or "任务已完成" in text or "共用时" in text:
            page.wait_for_timeout(2000)
            shot(page, "04-conclusion-sections.png")
            page.mouse.wheel(0, 600)
            page.wait_for_timeout(800)
            shot(page, "05-completion-receipt.png")
            break
        page.wait_for_timeout(800)
    else:
        shot(page, "04-timeout-state.png")
    browser.close()
print("done")
