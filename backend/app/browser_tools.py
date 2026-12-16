"""浏览器操作工具（Freefall 集成线）。

设计借鉴 walidboulanouar/freefall（MIT）模式（模式借鉴，未复制
源码；借用决策见 docs/borrow-list.md，映射表见
docs/codex-workbench-freefall.md）：
1. 流式动作 + 每步观察取证：每步动作前后截图，截图落证据文件并以
   sha256 关联 run/tool_call；深度轮补齐帧环（frame_seq 单调序 +
   sha256 哈希链）与 browser.loop 观察→动作→再观察循环
   （Freefall Frame seq / brain loop → 本项目 evidence 体系）；
2. dry-run 安全门：默认先预览（Freefall dry_run=True 默认、--live
   才真执行且需确认）→ 本项目映射为 commit 工具 approval_required
   + run 级 dry_run 只产预览不执行，预览含影响范围与回滚方式；
3. 中断：Freefall Esc 两次全停 → 本项目 interrupt 注册表与 run
   取消令牌端到端打通（取消即中断会话、写动作前复检、迟到不写）。

浏览器驱动选型：Playwright 官方（Apache-2.0）同步 API 薄适配；
browser-use（MIT）为 LLM 自主浏览框架，与本项目既有工具网关/
审批/证据体系重叠且自主性过强，故不引入其运行时，仅借其交互
模式（见 BROWSER_POLICY 与 borrow-list）：
借用模式：indexed elements（元素 index+ref 稳定引用）、元素签名
校验（页面变化后旧 ref 失效须重新 snapshot）、动作规划
（browser.plan 先规划后执行、逐步预期效果）、每步观察回读。
禁用清单（红线，永不引入）：stealth/指纹伪装、过 bot 墙、
验证码破解、代理轮换、UA/指纹伪装、登录墙绕过。本机未装
Playwright 或未配置白名单/登录态时返回 needs_config，不假成功。

数据红线：仅操作 BROWSER_ALLOWLIST_DOMAINS 白名单域名；登录态由
用户以 storage_state/cookie 文件提供；不绕登录墙、不破验证码、
不伪造账号。
"""
from __future__ import annotations

import hashlib
import threading
import time
from urllib.parse import urlparse

from . import config

# browser-use 模式借用与禁用清单（机器可读，测试守卫；决策见 borrow-list）
BROWSER_POLICY = {
    "borrowed_patterns": [
        "indexed_elements_ref",        # 元素 index + ref 稳定引用（e{index}）
        "element_signature_staleness",  # 元素签名校验：页面变化后旧 ref 失效
        "action_planning",             # browser.plan 先规划、逐步预期效果
        "observe_after_each_step",     # 每步动作后回读 snapshot+截图取证
    ],
    "forbidden_capabilities": [
        "stealth_fingerprint_spoofing",  # stealth/指纹伪装
        "bot_wall_bypass",               # 过 bot 墙
        "captcha_solving",               # 验证码破解
        "proxy_rotation",                # 代理轮换
        "user_agent_spoofing",           # UA 伪装
        "login_wall_bypass",             # 登录墙绕过
    ],
    "scope": "仅公开页面与用户授权商家后台（域名白名单+审批门控不变）",
}

# ---------------------------------------------------------------- 驱动层

class BrowserBlocked(Exception):
    """安全门拒绝（白名单外/协议非法/中断）。"""


class NeedsConfig(Exception):
    """浏览器未就绪（驱动/白名单/登录态缺失）。"""


class FakeDriver:
    """测试用假驱动：内存页面，记录全部动作供零副作用断言。"""

    def __init__(self, pages=None):
        self.pages = pages or {}
        self.current_url = ""
        self.actions: list = []
        self._values: dict = {}

    def open(self, url):
        self.actions.append(("open", url))
        self.current_url = url
        return {"url": url, "title": self.pages.get(url, {}).get("title", "")}

    def snapshot(self):
        page = self.pages.get(self.current_url, {})
        elements = []
        for i, el in enumerate(page.get("elements", [])):
            ref = el.get("ref") or f"e{i}"
            elements.append({"ref": ref, "index": i,
                             "role": el.get("role", ""),
                             "tag": el.get("tag", ""),
                             "type": el.get("type", ""),
                             "name": el.get("name", ""),
                             "text": el.get("text", ""),
                             "href": el.get("href", ""),
                             "visible": el.get("visible", True),
                             "disabled": el.get("disabled", False),
                             "value": self._values.get(ref, el.get("value", ""))})
        return {"url": self.current_url, "title": page.get("title", ""),
                "elements": elements}

    def click(self, ref):
        self.actions.append(("click", ref))
        page = self.pages.get(self.current_url, {})
        for el in page.get("elements", []):
            if (el.get("ref") or "") == ref and el.get("navigates_to"):
                self.current_url = el["navigates_to"]
        return {"clicked": ref, "url": self.current_url}

    def fill(self, ref, value):
        self.actions.append(("fill", ref, value))
        self._values[ref] = value
        return {"filled": ref}

    def screenshot(self) -> bytes:
        return f"FAKE-SCREENSHOT url={self.current_url} actions={len(self.actions)}".encode()


class PlaywrightDriver:
    """Playwright 官方同步 API 薄适配（惰性导入；缺包抛 NeedsConfig）。"""

    def __init__(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            raise NeedsConfig(f"playwright 未安装：{e}")
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        state = config.browser_session_state_path()
        ctx_kwargs = {}
        if state:
            ctx_kwargs["storage_state"] = state
        self._page = self._browser.new_context(**ctx_kwargs).new_page()
        self._refs: dict = {}

    def open(self, url):
        self._page.goto(url, wait_until="domcontentloaded")
        return {"url": self._page.url, "title": self._page.title()}

    def snapshot(self):
        # indexed elements 形态借 browser-use 模式（自研薄实现于 Playwright）：
        # index+ref 稳定引用、tag/type/可见性/禁用态供动作规划与签名校验；
        # 不注入任何指纹伪装/反检测脚本（禁用清单见 BROWSER_POLICY）。
        items = self._page.evaluate(
            """() => Array.from(document.querySelectorAll(
                'a,button,input,textarea,select,[role=button]'))
              .slice(0, 200).map((el, i) => ({
                ref: 'e' + i, index: i,
                role: el.getAttribute('role') || el.tagName.toLowerCase(),
                tag: el.tagName.toLowerCase(),
                type: el.getAttribute('type') || '',
                name: el.getAttribute('aria-label') || el.getAttribute('name')
                      || el.getAttribute('placeholder') || '',
                href: el.getAttribute('href') || '',
                visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
                disabled: !!el.disabled,
                text: (el.innerText || el.value || '').slice(0, 120),
                value: (el.value || '').slice(0, 120)}))""")
        self._refs = {it["ref"]: it for it in items}
        return {"url": self._page.url, "title": self._page.title(),
                "elements": items}

    def _locator(self, ref):
        idx = int(str(ref).lstrip("e"))
        return self._page.locator(
            "a,button,input,textarea,select,[role=button]").nth(idx)

    def click(self, ref):
        self._locator(ref).click()
        return {"clicked": ref, "url": self._page.url}

    def fill(self, ref, value):
        self._locator(ref).fill(value)
        return {"filled": ref}

    def screenshot(self) -> bytes:
        return self._page.screenshot(type="png")

    def close(self):
        try:
            self._browser.close()
            self._pw.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- 会话与中断

_sessions: dict = {}
_interrupted: set = set()
_lock = threading.Lock()
_driver_factory = None  # 测试注入点


def set_driver_factory(factory):
    """测试注入假驱动工厂（生产保持 None → PlaywrightDriver）。"""
    global _driver_factory
    _driver_factory = factory


def request_interrupt(session_id: str = "default") -> None:
    """中断注册表（Freefall Esc 全停的本项目映射）：后续动作一律拒绝。"""
    with _lock:
        _interrupted.add(session_id)


def clear_interrupt(session_id: str = "default") -> None:
    with _lock:
        _interrupted.discard(session_id)


def _check_interrupt(session_id: str) -> None:
    with _lock:
        hit = session_id in _interrupted
    if hit:
        raise BrowserBlocked(f"浏览器会话 {session_id} 已被中断（interrupt）")


def get_session(session_id: str = "default"):
    with _lock:
        drv = _sessions.get(session_id)
    if drv is None:
        drv = _driver_factory() if _driver_factory else PlaywrightDriver()
        with _lock:
            _sessions[session_id] = drv
    return drv


def close_session(session_id: str = "default") -> None:
    with _lock:
        drv = _sessions.pop(session_id, None)
    close = getattr(drv, "close", None)
    if close:
        close()


# ---------------------------------------------------------------- 安全门

def validate_url(url: str) -> str:
    """白名单校验：http/https + 域名在商家授权白名单内（子域匹配）。"""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise BrowserBlocked(f"仅允许 http/https URL，got: {url!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise BrowserBlocked(f"URL 缺少域名：{url!r}")
    allow = config.browser_allowlist()
    if not allow:
        raise NeedsConfig("BROWSER_ALLOWLIST_DOMAINS 未配置：浏览器工具未就绪")
    if not any(host == d or host.endswith("." + d) for d in allow):
        raise BrowserBlocked(
            f"域名 {host} 不在商家授权白名单内（白名单：{', '.join(allow)}），拒绝操作")
    return url


def _ensure_ready() -> None:
    st = config.browser_status()
    if _driver_factory is not None:
        # 测试注入假驱动时仍要求白名单（安全门不因测试而失效）
        if not st["allowlist"]:
            raise NeedsConfig("BROWSER_ALLOWLIST_DOMAINS 未配置：浏览器工具未就绪")
        return
    if not st["configured"]:
        raise NeedsConfig("浏览器工具未就绪：" + "；".join(st["missing"]))


# ---------------------------------------------------------------- 证据

# 帧环（Freefall Frame seq + 变化门映射）：每会话单调帧序号与哈希链，
# 帧引用（frame_seq+sha256+prev_sha256）随工具进度事件流出，前端/审计
# 可按序回放「看屏幕→决策→动作→再观察」全过程且链上不可悄悄删帧。
_frame_state: dict = {}  # session_id -> {"seq": int, "last_sha256": str}


def _next_frame_ref(session_id: str, digest: str) -> dict:
    with _lock:
        st = _frame_state.setdefault(session_id, {"seq": 0, "last_sha256": ""})
        st["seq"] += 1
        ref = {"frame_seq": st["seq"], "prev_sha256": st["last_sha256"]}
        st["last_sha256"] = digest
        return ref


def frame_ref_of(evidence: dict) -> dict:
    """从证据引用提取帧引用（工具进度事件/前端回放用）。"""
    return {"frame_seq": evidence.get("frame_seq"),
            "sha256": evidence.get("sha256", ""),
            "prev_sha256": evidence.get("prev_sha256", ""),
            "phase": evidence.get("phase", ""),
            "path": evidence.get("path", ""),
            "tool": evidence.get("tool", "")}


def _capture_evidence(driver, session_id, tool, run_id=None,
                      tool_call_id=None, phase="after") -> dict:
    """截图取证：落证据文件，返回可关联 run/tool_call 的帧证据引用。"""
    raw = driver.screenshot()
    digest = hashlib.sha256(raw).hexdigest()
    ref = _next_frame_ref(session_id, digest)
    name = f"{session_id}-{tool}-{phase}-f{ref['frame_seq']}-{digest[:8]}.png"
    path = config.browser_evidence_dir() / name
    path.write_bytes(raw)
    return {"kind": "browser_screenshot", "sha256": digest,
            "path": str(path), "phase": phase,
            "frame_seq": ref["frame_seq"], "prev_sha256": ref["prev_sha256"],
            "captured_at": time.time(),
            "run_id": run_id or "", "tool_call_id": tool_call_id or "",
            "session_id": session_id, "tool": tool}


# ---------------------------------------------------------------- 快照强化（browser-use 模式）

_snapshot_state: dict = {}  # session_id -> {url, signatures:{ref: signature}}


def _element_signature(el: dict) -> str:
    """元素签名：role/tag/type/name/text 的稳定哈希，供 ref 失效校验。"""
    raw = "|".join(str(el.get(k) or "") for k in ("role", "tag", "type", "name", "text"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _sanitize_href(href: str) -> str:
    """href 脱敏：去掉查询串与片段（防 token 类参数入证据/上下文）。"""
    if not href:
        return ""
    p = urlparse(href)
    if p.scheme in ("http", "https"):
        return f"{p.scheme}://{p.netloc}{p.path}"
    return p.path or ""


def _enrich_snapshot(snap: dict) -> dict:
    """快照强化：index/签名/密码掩码/href 脱敏（证据 payload 脱敏）。"""
    elements = []
    for i, el in enumerate(snap.get("elements") or []):
        el = dict(el)
        el.setdefault("index", i)
        if el.get("type") == "password" and el.get("value"):
            el["value"] = "•••"
            el["value_masked"] = True
        if el.get("href"):
            el["href"] = _sanitize_href(el["href"])
        el["signature"] = _element_signature(el)
        elements.append(el)
    return {**snap, "elements": elements}


def _record_snapshot(session_id: str, snap: dict) -> None:
    with _lock:
        _snapshot_state[session_id] = {
            "url": snap.get("url", ""),
            "signatures": {el["ref"]: el.get("signature", "")
                           for el in snap.get("elements") or []},
        }


def _clear_snapshot_state(session_id: str) -> None:
    with _lock:
        _snapshot_state.pop(session_id, None)


def _fresh_snapshot(driver, session_id: str) -> dict:
    return _enrich_snapshot(driver.snapshot())


# ---------------------------------------------------------------- 预览（dry-run）

_BROWSER_ROLLBACK = {
    "browser.open_page": "只读打开页面：关闭页面即回滚，无业务副作用",
    "browser.click": "点击无自动回滚：执行后回读页面状态，误点经商家后台人工撤销/对账",
    "browser.fill": "填值未提交前可清空重填；若页面自动保存，须在商家后台人工改回",
}


def _preview(action: str, target: dict, expected: str, driver=None,
             session_id="default", run_id=None, tool_call_id=None) -> dict:
    """动作前 dry-run 预览：计划+预期效果+影响范围+回滚方式，零副作用。"""
    out = {"dry_run": True, "executed": False, "action": action,
           "target": target, "expected_effect": expected,
           "impact_scope": "商家授权白名单域名内当前页面单个元素/页面，"
                           "不涉及站外发送与资金动作（提交/付款类按钮仍经审批门）",
           "rollback": _BROWSER_ROLLBACK.get(
               action, "无自动回滚：执行后经回执人工核对"),
           "plan": [f"1. 定位目标 {target}",
                    f"2. 执行 {action}",
                    "3. 截图取证并回读页面状态确认效果"]}
    if driver is not None:
        try:
            out["evidence_before"] = _capture_evidence(
                driver, session_id, action, run_id, tool_call_id, phase="before")
        except Exception:
            pass
    return out


# ---------------------------------------------------------------- 工具实现

def browser_open_page(url: str, session_id: str = "default",
                      dry_run: bool = False, run_id: str = None,
                      tool_call_id: str = None) -> dict:
    validate_url(url)
    _check_interrupt(session_id)
    if dry_run:
        return _preview("browser.open_page", {"url": url},
                        "打开白名单商家后台页面并回读标题/URL")
    _ensure_ready()
    drv = get_session(session_id)
    before = _capture_evidence(drv, session_id, "browser.open_page",
                               run_id, tool_call_id, phase="before")
    _check_interrupt(session_id)  # 动作前复检：中断已到则不触发动作
    result = drv.open(url)
    _clear_snapshot_state(session_id)  # 页面已切换，旧 ref 全部失效
    after = _capture_evidence(drv, session_id, "browser.open_page",
                              run_id, tool_call_id, phase="after")
    return {"status": "ok", "result": result,
            "evidence": [before, after],
            "frames": [frame_ref_of(before), frame_ref_of(after)],
            "dry_run": False, "executed": True}


def browser_snapshot(session_id: str = "default", dry_run: bool = False,
                     run_id: str = None, tool_call_id: str = None) -> dict:
    _check_interrupt(session_id)
    _ensure_ready()
    drv = get_session(session_id)
    snap = _fresh_snapshot(drv, session_id)
    validate_url(snap.get("url") or "")
    _record_snapshot(session_id, snap)
    ev = _capture_evidence(drv, session_id, "browser.snapshot",
                           run_id, tool_call_id, phase="after")
    return {"status": "ok", "snapshot": snap, "evidence": [ev],
            "frames": [frame_ref_of(ev)],
            "dry_run": bool(dry_run), "executed": True}


def _find_element(driver, ref: str, session_id: str = "default") -> dict:
    """按 ref 定位元素并做签名失效校验（browser-use 模式）。

    已记录快照中该 ref 的签名与当前页面不一致（页面已变化/元素被
    替换）→ 旧 ref 失效，拒绝动作并要求重新 snapshot，防止点错元素。
    无记录时以当前快照为准并记录（兼容未先显式 snapshot 的调用）。
    """
    snap = _fresh_snapshot(driver, session_id)
    found = None
    for el in snap.get("elements", []):
        if el.get("ref") == ref:
            found = el
            break
    if found is None:
        raise BrowserBlocked(f"元素 ref {ref} 不在当前页面快照内（先 browser.snapshot）")
    with _lock:
        recorded = (_snapshot_state.get(session_id) or {}).get("signatures") or {}
    prev_sig = recorded.get(ref)
    if prev_sig and prev_sig != found.get("signature"):
        raise BrowserBlocked(
            f"元素 ref {ref} 已失效：页面自上次 snapshot 后已变化"
            "（元素签名不一致），请重新 browser.snapshot 后再操作")
    if not prev_sig:
        _record_snapshot(session_id, snap)
    return found


def browser_click(ref: str, session_id: str = "default",
                  dry_run: bool = False, run_id: str = None,
                  tool_call_id: str = None) -> dict:
    _check_interrupt(session_id)
    _ensure_ready()
    drv = get_session(session_id)
    el = _find_element(drv, ref, session_id)
    if dry_run:
        return _preview("browser.click", {"ref": ref, "element": el},
                        f"点击「{el.get('text') or el.get('name') or ref}」后回读页面变化",
                        driver=drv, session_id=session_id,
                        run_id=run_id, tool_call_id=tool_call_id)
    before = _capture_evidence(drv, session_id, "browser.click",
                               run_id, tool_call_id, phase="before")
    _check_interrupt(session_id)  # 写动作前复检：迟到中断不触发点击
    result = drv.click(ref)
    _clear_snapshot_state(session_id)  # 点击可能改变页面，旧 ref 失效
    after = _capture_evidence(drv, session_id, "browser.click",
                              run_id, tool_call_id, phase="after")
    return {"status": "ok", "result": result,
            "evidence": [before, after],
            "frames": [frame_ref_of(before), frame_ref_of(after)],
            "dry_run": False, "executed": True}


def browser_fill(ref: str, value: str, session_id: str = "default",
                 dry_run: bool = False, run_id: str = None,
                 tool_call_id: str = None) -> dict:
    _check_interrupt(session_id)
    _ensure_ready()
    drv = get_session(session_id)
    el = _find_element(drv, ref, session_id)
    if dry_run:
        return _preview("browser.fill",
                        {"ref": ref, "element": el, "value_length": len(value or "")},
                        f"向「{el.get('name') or ref}」填入 {len(value or '')} 字符（值不入预览明文）",
                        driver=drv, session_id=session_id,
                        run_id=run_id, tool_call_id=tool_call_id)
    before = _capture_evidence(drv, session_id, "browser.fill",
                               run_id, tool_call_id, phase="before")
    _check_interrupt(session_id)  # 写动作前复检：迟到中断不触发填值
    result = drv.fill(ref, value)
    _clear_snapshot_state(session_id)
    after = _capture_evidence(drv, session_id, "browser.fill",
                              run_id, tool_call_id, phase="after")
    return {"status": "ok", "result": result,
            "evidence": [before, after],
            "frames": [frame_ref_of(before), frame_ref_of(after)],
            "dry_run": False, "executed": True}


def browser_preview(action: str, ref: str = "", url: str = "",
                    session_id: str = "default", dry_run: bool = False,
                    run_id: str = None, tool_call_id: str = None) -> dict:
    """显式预览工具（read）：任何动作执行前先取计划与预期效果。"""
    _check_interrupt(session_id)
    if action == "browser.open_page":
        validate_url(url)
        return _preview(action, {"url": url}, "打开白名单商家后台页面")
    _ensure_ready()
    drv = get_session(session_id)
    el = _find_element(drv, ref, session_id)
    return _preview(action, {"ref": ref, "element": el},
                    "执行后回读页面状态并截图取证",
                    driver=drv, session_id=session_id,
                    run_id=run_id, tool_call_id=tool_call_id)


def browser_plan(actions: list = None, session_id: str = "default",
                 dry_run: bool = False, run_id: str = None,
                 tool_call_id: str = None) -> dict:
    """动作规划（browser-use 模式，read）：多步动作先规划后执行。

    逐项校验计划动作（open_page 走白名单校验；click/fill 校验 ref
    存在且签名未失效；fill 只记长度不记明文），产出逐步预期效果与
    副作用分级（commit 步标注须审批）。零副作用：不调用驱动动作。
    任一步校验失败整单拒绝并指出步号（不产出半截计划误导执行）。
    """
    _check_interrupt(session_id)
    actions = actions or []
    if not actions:
        raise BrowserBlocked("browser.plan 需至少一个计划动作")
    if len(actions) > 20:
        raise BrowserBlocked("browser.plan 单次计划动作上限 20 步")
    _ensure_ready()
    drv = get_session(session_id)
    steps = []
    for i, act in enumerate(actions, 1):
        if not isinstance(act, dict):
            raise BrowserBlocked(f"计划第 {i} 步格式非法（需对象）")
        name = act.get("action") or ""
        if name == "browser.open_page":
            validate_url(act.get("url") or "")
            steps.append({"step": i, "action": name,
                          "target": {"url": act.get("url")},
                          "expected_effect": "打开白名单商家后台页面并回读标题/URL",
                          "side_effect": "read", "approval_required": False})
        elif name in ("browser.click", "browser.fill"):
            ref = act.get("ref") or ""
            try:
                el = _find_element(drv, ref, session_id)
            except BrowserBlocked as e:
                raise BrowserBlocked(f"计划第 {i} 步校验失败：{e}")
            if el.get("disabled"):
                raise BrowserBlocked(f"计划第 {i} 步校验失败：元素 {ref} 已禁用")
            if name == "browser.click":
                steps.append({"step": i, "action": name,
                              "target": {"ref": ref, "index": el.get("index"),
                                         "element": el},
                              "expected_effect": f"点击「{el.get('text') or el.get('name') or ref}」后回读页面变化",
                              "side_effect": "commit", "approval_required": True})
            else:
                vlen = len(act.get("value") or "")
                steps.append({"step": i, "action": name,
                              "target": {"ref": ref, "index": el.get("index"),
                                         "element": el, "value_length": vlen},
                              "expected_effect": f"向「{el.get('name') or ref}」填入 {vlen} 字符（值不入计划明文）",
                              "side_effect": "commit", "approval_required": True})
        else:
            raise BrowserBlocked(f"计划第 {i} 步动作不支持：{name!r}")
    ev = _capture_evidence(drv, session_id, "browser.plan",
                           run_id, tool_call_id, phase="before")
    return {"status": "ok", "dry_run": True, "executed": False,
            "plan": steps, "step_count": len(steps),
            "commit_steps": [s["step"] for s in steps if s["side_effect"] == "commit"],
            "note": "计划已校验未执行；commit 步执行时仍须人工批准（审批门不变）",
            "evidence": [ev]}


def browser_loop(steps: list = None, session_id: str = "default",
                 dry_run: bool = False, run_id: str = None,
                 tool_call_id: str = None, max_steps: int = 10) -> dict:
    """观察→决策→动作→再观察循环（Freefall brain loop 形态映射）。

    每步：先 snapshot 观察取帧 → 校验目标 ref 签名（决策）→ 执行动作
    （前后帧取证）→ 回读 snapshot 确认页面状态。每步动作前复检中断：
    中断到达后立即停，后续步不执行、迟到步不触发写。dry_run 下每步
    只产预览不执行。返回逐步帧引用（frame_seq+sha256）供进度事件回放。
    commit 工具（本工具）经网关审批后才进入本循环。
    """
    _check_interrupt(session_id)
    steps = steps or []
    if not steps:
        raise BrowserBlocked("browser.loop 需至少一个步骤")
    cap = max(1, min(int(max_steps or 10), 20))
    if len(steps) > cap:
        raise BrowserBlocked(f"browser.loop 单次步数上限 {cap}")
    _ensure_ready()
    executed_steps = []
    all_frames = []
    all_evidence = []
    stopped_reason = ""
    for i, step in enumerate(steps, 1):
        try:
            _check_interrupt(session_id)
        except BrowserBlocked:
            stopped_reason = "interrupted"
            break
        if not isinstance(step, dict):
            raise BrowserBlocked(f"循环第 {i} 步格式非法（需对象）")
        action = step.get("action") or ""
        # 观察：动作前快照帧（open_page 无当前页时跳过观察帧）
        observe_frames = []
        if action != "browser.open_page":
            snap_out = browser_snapshot(session_id=session_id,
                                        run_id=run_id,
                                        tool_call_id=tool_call_id)
            observe_frames = snap_out.get("frames") or []
            all_frames.extend(observe_frames)
            all_evidence.extend(snap_out.get("evidence") or [])
        if action == "browser.open_page":
            out = browser_open_page(step.get("url") or "",
                                    session_id=session_id, dry_run=dry_run,
                                    run_id=run_id, tool_call_id=tool_call_id)
        elif action == "browser.click":
            out = browser_click(step.get("ref") or "", session_id=session_id,
                                dry_run=dry_run, run_id=run_id,
                                tool_call_id=tool_call_id)
        elif action == "browser.fill":
            out = browser_fill(step.get("ref") or "", step.get("value") or "",
                               session_id=session_id, dry_run=dry_run,
                               run_id=run_id, tool_call_id=tool_call_id)
        else:
            raise BrowserBlocked(f"循环第 {i} 步动作不支持：{action!r}")
        step_frames = out.get("frames") or []
        all_frames.extend(step_frames)
        all_evidence.extend(out.get("evidence") or [])
        # 再观察：动作后回读快照确认效果（dry-run 下跳过回读动作帧，
        # 观察本身只读可保留）
        reobserve_frames = []
        if not dry_run:
            try:
                _check_interrupt(session_id)
                snap2 = browser_snapshot(session_id=session_id, run_id=run_id,
                                         tool_call_id=tool_call_id)
                reobserve_frames = snap2.get("frames") or []
                all_frames.extend(reobserve_frames)
                all_evidence.extend(snap2.get("evidence") or [])
            except BrowserBlocked:
                stopped_reason = "interrupted_after_action"
                executed_steps.append({
                    "step": i, "action": action,
                    "executed": bool(out.get("executed")),
                    "observe_frames": observe_frames,
                    "action_frames": step_frames,
                    "reobserve_frames": reobserve_frames})
                break
        executed_steps.append({
            "step": i, "action": action,
            "executed": bool(out.get("executed")),
            "dry_run": bool(out.get("dry_run")),
            "observe_frames": observe_frames,
            "action_frames": step_frames,
            "reobserve_frames": reobserve_frames,
            "result": out.get("result")})
        if dry_run:
            # 预览模式下页面未变化，后续步 ref 仍按当前快照校验
            continue
    return {"status": "ok" if not stopped_reason else "stopped",
            "dry_run": bool(dry_run),
            "executed": any(s.get("executed") for s in executed_steps),
            "stopped_reason": stopped_reason,
            "steps": executed_steps, "step_count": len(executed_steps),
            "frames": all_frames,
            "evidence": all_evidence}


# ---------------------------------------------------------------- 注册元数据

_BROWSER_SCOPE = ("Supervisor", "Analyst", "Selector", "Support")

BROWSER_TOOL_DEFS = {
    "browser.open_page": {
        "fn": browser_open_page, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "打开商家授权白名单内的后台页面（白名单外拒绝；未配置返回 needs_config）",
        "input_schema": {"type": "object", "properties": {
            "url": {"type": "string", "description": "白名单域名内 URL"},
            "session_id": {"type": "string"}, "dry_run": {"type": "boolean"}},
            "required": ["url"]}},
    "browser.snapshot": {
        "fn": browser_snapshot, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "回读当前页面元素快照（ref/role/text）并截图取证",
        "input_schema": {"type": "object", "properties": {
            "session_id": {"type": "string"}}, "required": []}},
    "browser.preview": {
        "fn": browser_preview, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "动作前 dry-run 预览：返回将执行的动作计划与预期效果，零副作用",
        "input_schema": {"type": "object", "properties": {
            "action": {"type": "string",
                       "enum": ["browser.open_page", "browser.click", "browser.fill"]},
            "ref": {"type": "string"}, "url": {"type": "string"},
            "session_id": {"type": "string"}}, "required": ["action"]}},
    "browser.plan": {
        "fn": browser_plan, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "多步浏览器动作规划（browser-use 模式）：逐项校验 ref/白名单并产出逐步预期效果与副作用分级，零副作用；commit 步执行时仍须人工批准",
        "input_schema": {"type": "object", "properties": {
            "actions": {"type": "array", "items": {"type": "object", "properties": {
                "action": {"type": "string",
                           "enum": ["browser.open_page", "browser.click", "browser.fill"]},
                "ref": {"type": "string"}, "url": {"type": "string"},
                "value": {"type": "string"}}, "required": ["action"]}},
            "session_id": {"type": "string"}}, "required": ["actions"]}},
    "browser.click": {
        "fn": browser_click, "side_effect": "commit", "risk_level": "medium",
        "approval_required": True, "category": "execution",
        "description": "点击页面元素（commit：须人工批准；dry-run 下只预览不执行）",
        "input_schema": {"type": "object", "properties": {
            "ref": {"type": "string", "description": "snapshot 元素 ref"},
            "session_id": {"type": "string"}, "dry_run": {"type": "boolean"}},
            "required": ["ref"]}},
    "browser.fill": {
        "fn": browser_fill, "side_effect": "commit", "risk_level": "medium",
        "approval_required": True, "category": "execution",
        "description": "向页面输入框填值（commit：须人工批准；dry-run 下只预览不执行）",
        "input_schema": {"type": "object", "properties": {
            "ref": {"type": "string"}, "value": {"type": "string"},
            "session_id": {"type": "string"}, "dry_run": {"type": "boolean"}},
            "required": ["ref", "value"]}},
    "browser.loop": {
        "fn": browser_loop, "side_effect": "commit", "risk_level": "medium",
        "approval_required": True, "category": "execution",
        "description": "观察→决策→动作→再观察循环：逐步快照取帧、动作前后帧证据（frame_seq+sha256 哈希链）、步间中断复检；commit 须人工批准，dry-run 下逐步只预览",
        "input_schema": {"type": "object", "properties": {
            "steps": {"type": "array", "items": {"type": "object", "properties": {
                "action": {"type": "string",
                           "enum": ["browser.open_page", "browser.click", "browser.fill"]},
                "ref": {"type": "string"}, "url": {"type": "string"},
                "value": {"type": "string"}}, "required": ["action"]}},
            "session_id": {"type": "string"}, "dry_run": {"type": "boolean"},
            "max_steps": {"type": "integer"}},
            "required": ["steps"]}},
}

# MCP 对齐：与 Freefall MCP server 模式同构——同一工具面既供站内
# Agent 网关、也以 MCP 描述符暴露给外部 MCP 客户端，且走同一安全门
# （白名单/审批/dry-run），不另开绕过通道。描述符格式与
# connectors/mcp_tools.MCP_TOOL_DESCRIPTORS 一致。
BROWSER_MCP_DESCRIPTORS = [
    {"name": name, "description": d["description"],
     "inputSchema": d["input_schema"],
     "annotations": {"side_effect": d["side_effect"],
                     "approval_required": d["approval_required"],
                     "risk_level": d["risk_level"],
                     "safety_gate": "allowlist+approval+dry_run"}}
    for name, d in BROWSER_TOOL_DEFS.items()
]


def build_browser_tool_specs():
    """返回 tools_robust.ToolSpec 列表（与连接器工具同路径并入注册表）。"""
    from .tools_robust import ToolSpec
    specs = []
    for name, d in BROWSER_TOOL_DEFS.items():
        specs.append(ToolSpec(
            name=name, fn=d["fn"], description=d["description"],
            timeout_s=30.0, max_retries=1 if d["side_effect"] == "read" else 0,
            idempotent=d["side_effect"] == "commit",
            permission_scope=_BROWSER_SCOPE, category=d["category"],
            side_effect=d["side_effect"], risk_level=d["risk_level"],
            # 浏览器动作是会话状态动作：不同运行/会话的同参数点击是
            # 不同动作，不得按参数哈希跨运行去重（会返回假成功而不
            # 执行）；去重只认调用方显式幂等键（监督器 run+step 域）
            idempotency_policy="none",
            approval_required=d["approval_required"],
            input_schema=d["input_schema"],
            result_provenance="browser_tools（商家后台白名单页面）"))
    return specs
