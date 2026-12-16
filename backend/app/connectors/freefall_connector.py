"""Freefall 连接器：经 MCP 协议接入 walidboulanouar/freefall 的
MCP server，把桌面电脑操作做成工具注册表里的正式工具。

借用决策（docs/borrow-list.md「Freefall 连接器集成」）：Freefall
（MIT）以协议接入方式集成——本模块是 MCP 客户端薄适配，不复制其
源码、不运行其安装脚本/桌面二进制；Freefall 由用户在自己的 Mac
上自行安装并以 `freefall mcp`（stdio）或 `freefall mcp --http
127.0.0.1:8766`（Streamable HTTP + Bearer token）启动，本连接器
只按配置连接。未安装/未配置/不可达时诚实返回 needs_config /
unreachable 并附安装指引（docs/connectors/freefall.md）。

Freefall MCP 工具面（研读其 src/freefall/mcp/__init__.py 与
commands.py 行命令语法后映射，2026-12-16）：
- freefall_observe：最新 JPEG 帧 + 帧序号/mode/label/任务状态
- freefall_run_task(text, mode?, provider?, decider?)：启动任务
- freefall_task_status(id) / freefall_tasks：任务跟踪
- freefall_act(lines)：行命令经其安全门执行（click/type/press/
  scroll/drag/double/move/hold/release/wait/open/point/元素 #N）
- freefall_point(instruction)：单步鼠标动作交指针车道
- freefall_decide(questions)：predicate/choice/score 类型化问题
- freefall_stop / freefall_set_mode(mode)：停止与模式切换
  （mode ∈ dry-run/background/drive/guide；drive 需应用端同意）

本项目治理对接（与 browser_tools 同口径）：
- 工具经 tools_robust 网关执行：权限域/审计/超时/幂等策略；
  写动作（act/run_task/point/set_mode）side_effect=commit +
  approval_required，未批准网关直接拒绝，审批不可绕；
- 应用/域名白名单：act/run_task/point 须声明目标 app 且在
  app_allowlist 内；浏览器类 app 须声明 domain 且在
  domain_allowlist 内（已配置时）；open_app 目标 app 必须在
  白名单内。白名单为空 = 未授权任何应用，写动作拒绝；
- dry-run 预览：结构化动作先校验成行命令计划（type 文本掩码）
  + 动作前帧证据，零 act 调用；
- 截图证据必存：observe/act 前后帧落证据文件（sha256 + 帧哈希
  链），关联 run/tool_call；
- 取消：复用 agent_cancel 运行令牌，取消即 best-effort 调用
  freefall_stop 且后续动作拒绝（迟到不写）；
- 工具面仅限 Freefall MCP 暴露的动作：结构化动作白名单生成行
  命令，不提供任意行命令/任意命令执行通道；say/copy/绘图等
  非商家运营动词不生成。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

# ---------------------------------------------------------------- 常量

FREEFALL_MODES = ("dry-run", "background", "drive", "guide")
REMOTE_TOOLS = (
    "freefall_observe", "freefall_run_task", "freefall_task_status",
    "freefall_tasks", "freefall_act", "freefall_point",
    "freefall_decide", "freefall_stop", "freefall_set_mode",
)

INSTALL_GUIDE_ZH = (
    "Freefall 未就绪。Freefall 是 macOS 14+ 的桌面应用（MIT 开源），"
    "需由你在自己的 Mac 上自行安装，本项目不会运行其安装脚本或下载二进制：\n"
    "1) 按官方方式安装：Homebrew `brew install --cask walidboulanouar/freefall/freefall`，"
    "或从 GitHub 仓库 walidboulanouar/freefall 按 README 从源码构建；\n"
    "2) 打开 Freefall 应用，授予屏幕录制与辅助功能权限，并配置模型 provider；\n"
    "3) 启动 MCP server：stdio 方式在本机运行 `freefall mcp`（与 CommercePilot 后端同机时"
    "在管理端填启动命令 `freefall mcp`）；HTTP 方式生成令牌 `openssl rand -hex 32` 后以"
    "环境变量 FREEFALL_MCP_TOKEN 启动 `freefall mcp --http 127.0.0.1:8766`，"
    "在管理端填地址 http://127.0.0.1:8766/mcp 并在后端环境设置同名令牌变量；\n"
    "4) 在管理端「Freefall 连接器」启用并填写应用白名单（如 Safari、备忘录等你授权的应用名），"
    "保存后点测试连接。drive 模式还需在 Freefall 应用端显式同意。"
    "详细步骤见 docs/connectors/freefall.md。"
)

_BROWSER_APPS = {
    "safari", "google chrome", "chrome", "arc", "firefox", "microsoft edge",
    "edge", "brave", "opera", "vivaldi", "chromium", "浏览器", "谷歌浏览器",
}
_TERMINAL_APPS = {
    "terminal", "iterm", "iterm2", "powershell", "cmd", "console",
    "windows terminal", "终端", "命令提示符",
}
_NAMED_KEYS = {
    "enter", "return", "tab", "esc", "escape", "space", "delete",
    "backspace", "up", "down", "left", "right", "home", "end",
    "pageup", "pagedown", "insert", "capslock",
    "cmd", "command", "ctrl", "control", "alt", "option", "shift", "fn",
    "meta", "win", "super",
} | {f"f{i}" for i in range(1, 25)}
_KEY_RE = re.compile(r"^[a-z0-9]+(\+[a-z0-9]+)*$")
_SHELL_META = (";", "|", "&", "`", "$(", ">", "<", "\n", "\r")
_MAX_ACTIONS = 20
_MAX_TYPE_CHARS = 2000
_MAX_POINT_CHARS = 200


class FreefallNeedsConfig(Exception):
    """Freefall 未就绪（未安装/未配置/已停用）。"""


class FreefallBlocked(Exception):
    """安全门拒绝（白名单外/模式不允许/取消/非法动作）。"""


class FreefallUnavailable(Exception):
    """MCP 传输失败（不可达/协议错误）。"""


# ---------------------------------------------------------------- 配置

def _gov_db_value() -> dict:
    """读 admin_governance_config 的 freefall_connector 落库值（容错）。"""
    try:
        from .. import db
        c = db.conn()
        try:
            row = c.execute(
                "SELECT value_json FROM admin_governance_config WHERE key=?",
                ("freefall_connector",)).fetchone()
        finally:
            c.close()
        if row:
            value = json.loads(row["value_json"] or "{}")
            return value if isinstance(value, dict) else {}
    except Exception:
        pass
    return {}


def _env_bool(name, default):
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def _env_list(name):
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


def resolve_config() -> dict:
    """生效配置：治理落库 > env > 默认（令牌只读 env，不落库）。"""
    gov = _gov_db_value()

    def pick(key, env_name, default, cast=None):
        if gov.get(key) is not None and gov.get(key) != "":
            v = gov.get(key)
        elif env_name and os.environ.get(env_name, "").strip():
            v = os.environ.get(env_name).strip()
        else:
            v = default
        return cast(v) if cast else v

    enabled = gov.get("enabled")
    if enabled is None:
        enabled = _env_bool("FREEFALL_ENABLED", True)
    allow_drive = gov.get("allow_drive")
    if allow_drive is None:
        allow_drive = _env_bool("FREEFALL_ALLOW_DRIVE", False)
    allowed_modes = gov.get("allowed_modes") or _env_list("FREEFALL_ALLOWED_MODES") \
        or ["dry-run", "background", "guide"]
    allowed_modes = [m for m in allowed_modes if m in FREEFALL_MODES]
    try:
        timeout_s = float(pick("timeout_s", "FREEFALL_TIMEOUT_S", 30))
    except (TypeError, ValueError):
        timeout_s = 30.0
    return {
        "enabled": bool(enabled),
        "transport": pick("transport", "FREEFALL_TRANSPORT", "stdio"),
        "command": pick("command", "FREEFALL_MCP_COMMAND", "freefall mcp"),
        "endpoint": pick("endpoint", "FREEFALL_MCP_URL",
                         "http://127.0.0.1:8766/mcp"),
        "token_set": bool(os.environ.get("FREEFALL_MCP_TOKEN", "").strip()),
        "default_mode": pick("default_mode", "FREEFALL_DEFAULT_MODE", "dry-run"),
        "allowed_modes": allowed_modes,
        "allow_drive": bool(allow_drive),
        "app_allowlist": gov.get("app_allowlist")
        or _env_list("FREEFALL_APP_ALLOWLIST"),
        "domain_allowlist": gov.get("domain_allowlist")
        or _env_list("FREEFALL_DOMAIN_ALLOWLIST"),
        "planner_model": pick("planner_model", "FREEFALL_PLANNER_MODEL", "")
        or os.environ.get("PLANNER_MODEL", "").strip(),
        "decider_model": pick("decider_model", "FREEFALL_DECIDER_MODEL", "")
        or os.environ.get("DECIDER_MODEL", "").strip(),
        "risk_floor": pick("risk_floor", "FREEFALL_RISK_FLOOR", "medium"),
        "timeout_s": max(2.0, min(120.0, timeout_s)),
    }


def validate_command(command: str) -> list:
    """校验 stdio 启动命令：无 shell 元字符、无安装/下载类命令。

    连接器只启动用户配置的 Freefall MCP 命令本身（默认
    `freefall mcp`），绝不经 shell 执行，绝不运行安装脚本。
    """
    raw = (command or "").strip()
    if not raw:
        raise FreefallBlocked("Freefall MCP 启动命令为空")
    if any(m in raw for m in _SHELL_META):
        raise FreefallBlocked("启动命令含 shell 元字符，拒绝（不经 shell 执行）")
    try:
        argv = shlex.split(raw)
    except ValueError as e:
        raise FreefallBlocked(f"启动命令解析失败：{e}")
    if not argv:
        raise FreefallBlocked("Freefall MCP 启动命令为空")
    joined = " ".join(argv).lower()
    for bad in ("curl", "wget", "install.sh", "install ", "brew", "pip",
                "npm", "sh -c", "bash -c", "powershell -c"):
        if bad in joined:
            raise FreefallBlocked(
                f"启动命令含安装/下载类片段「{bad.strip()}」，拒绝："
                "Freefall 由用户自行安装，连接器只启动其 MCP server")
    return argv


def _command_missing(argv: list) -> str:
    exe = argv[0]
    if "/" in exe:
        return "" if Path(exe).is_file() else exe
    return "" if shutil.which(exe) else exe


def _config_missing(cfg: dict) -> list:
    missing = []
    if cfg["transport"] == "stdio":
        try:
            argv = validate_command(cfg["command"])
        except FreefallBlocked as e:
            missing.append(str(e))
        else:
            miss = _command_missing(argv)
            if miss:
                missing.append(f"未找到 Freefall 可执行文件「{miss}」"
                               "（未安装或不在 PATH）")
    elif cfg["transport"] == "http":
        endpoint = (cfg["endpoint"] or "").strip()
        parsed = urlparse(endpoint)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            missing.append("FREEFALL_MCP_URL 未配置或非法（须为 http(s) 地址）")
        elif parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            missing.append("Freefall MCP HTTP 只允许本机回环地址"
                           "（127.0.0.1/localhost），拒绝远程地址")
        if not cfg["token_set"]:
            missing.append("FREEFALL_MCP_TOKEN 未设置（HTTP 方式必需 Bearer 令牌，"
                           "只经后端环境变量提供，不落库）")
    else:
        missing.append(f"未知传输方式：{cfg['transport']}（须为 stdio 或 http）")
    return missing


def _ensure_configured(cfg: dict) -> None:
    if not cfg["enabled"]:
        raise FreefallNeedsConfig(
            "needs_config: Freefall 连接器已在管理端停用（启用开关关闭）")
    missing = _config_missing(cfg)
    if missing:
        raise FreefallNeedsConfig(
            "needs_config: Freefall 连接器未就绪：" + "；".join(missing)
            + "。安装与配置指引见 docs/connectors/freefall.md")


# ---------------------------------------------------------------- MCP 客户端

class _StdioTransport:
    """stdio JSON-RPC 传输：子进程逐行收发（无 shell）。"""

    def __init__(self, argv: list, timeout_s: float):
        self._argv = argv
        self._timeout = timeout_s
        self._proc = None
        self._next_id = 0
        self._lock = threading.Lock()

    def _start(self):
        self._proc = subprocess.Popen(
            self._argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def _readline(self, timeout: float) -> str:
        import select
        fd = self._proc.stdout.fileno()
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            raise FreefallUnavailable(f"Freefall MCP stdio 响应超时（{timeout}s）")
        line = self._proc.stdout.readline()
        if not line:
            raise FreefallUnavailable("Freefall MCP stdio 连接已关闭（进程退出）")
        return line

    def request(self, method: str, params: dict = None) -> dict:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
                self._handshake_locked()
            self._next_id += 1
            req_id = self._next_id
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method,
                       "params": params or {}}
            try:
                self._proc.stdin.write(json.dumps(payload) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                self.close()
                raise FreefallUnavailable(f"Freefall MCP stdio 写入失败：{e}")
            deadline = time.time() + self._timeout
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise FreefallUnavailable("Freefall MCP stdio 响应超时")
                line = self._readline(remaining)
                try:
                    resp = json.loads(line)
                except ValueError:
                    continue  # 非 JSON 行（日志）跳过
                if resp.get("id") != req_id:
                    continue  # 通知/其他响应跳过
                return resp

    def _handshake_locked(self):
        self._next_id += 1
        init = {"jsonrpc": "2.0", "id": self._next_id, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05",
                           "capabilities": {},
                           "clientInfo": {"name": "commercepilot",
                                          "version": "0.2.0"}}}
        self._proc.stdin.write(json.dumps(init) + "\n")
        self._proc.stdin.flush()
        deadline = time.time() + self._timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise FreefallUnavailable("Freefall MCP initialize 超时")
            resp = json.loads(self._readline(remaining))
            if resp.get("id") == self._next_id:
                if "error" in resp:
                    raise FreefallUnavailable(
                        f"Freefall MCP initialize 失败：{resp['error']}")
                break
        self._proc.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        self._proc.stdin.flush()

    def close(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


class _HttpTransport:
    """Streamable HTTP 传输（Freefall stateless_http + Bearer 令牌）。"""

    def __init__(self, endpoint: str, timeout_s: float):
        self._endpoint = endpoint
        self._timeout = timeout_s
        self._next_id = 0
        self._session_id = ""
        self._initialized = False
        self._lock = threading.Lock()

    def _post(self, payload: dict) -> dict:
        token = os.environ.get("FREEFALL_MCP_TOKEN", "").strip()
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": "2024-11-05"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        req = urllib.request.Request(
            self._endpoint, data=json.dumps(payload).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or ""
                if sid:
                    self._session_id = sid
                body = resp.read().decode("utf-8", "replace")
                ctype = resp.headers.get("Content-Type") or ""
        except urllib.error.HTTPError as e:
            raise FreefallUnavailable(
                f"Freefall MCP HTTP {e.code}（检查地址与 FREEFALL_MCP_TOKEN）")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FreefallUnavailable(f"Freefall MCP HTTP 不可达：{e}")
        if "text/event-stream" in ctype:
            for line in body.splitlines():
                if line.startswith("data:"):
                    try:
                        return json.loads(line[5:].strip())
                    except ValueError:
                        continue
            raise FreefallUnavailable("Freefall MCP HTTP SSE 响应无 JSON 数据")
        if not body.strip():
            return {}
        try:
            return json.loads(body)
        except ValueError:
            raise FreefallUnavailable("Freefall MCP HTTP 响应非 JSON")

    def request(self, method: str, params: dict = None) -> dict:
        with self._lock:
            if not self._initialized:
                self._next_id += 1
                resp = self._post({"jsonrpc": "2.0", "id": self._next_id,
                                   "method": "initialize",
                                   "params": {"protocolVersion": "2024-11-05",
                                              "capabilities": {},
                                              "clientInfo": {
                                                  "name": "commercepilot",
                                                  "version": "0.2.0"}}})
                if "error" in resp:
                    raise FreefallUnavailable(
                        f"Freefall MCP initialize 失败：{resp['error']}")
                self._post({"jsonrpc": "2.0",
                            "method": "notifications/initialized"})
                self._initialized = True
            self._next_id += 1
            return self._post({"jsonrpc": "2.0", "id": self._next_id,
                               "method": method, "params": params or {}})

    def close(self):
        self._initialized = False
        self._session_id = ""


class FreefallMCPClient:
    """Freefall MCP 客户端：initialize/tools/list/tools/call。"""

    def __init__(self, cfg: dict = None):
        self.cfg = cfg or resolve_config()
        _ensure_configured(self.cfg)
        if self.cfg["transport"] == "http":
            self._transport = _HttpTransport(self.cfg["endpoint"],
                                             self.cfg["timeout_s"])
        else:
            self._transport = _StdioTransport(
                validate_command(self.cfg["command"]), self.cfg["timeout_s"])

    def _rpc(self, method: str, params: dict = None) -> dict:
        resp = self._transport.request(method, params)
        if "error" in resp:
            err = resp["error"] or {}
            raise FreefallUnavailable(
                f"Freefall MCP {method} 错误：{err.get('message') or err}")
        return resp.get("result") or {}

    def list_tools(self) -> list:
        result = self._rpc("tools/list")
        return result.get("tools") or []

    def call_tool(self, name: str, arguments: dict = None) -> dict:
        result = self._rpc("tools/call", {"name": name,
                                          "arguments": arguments or {}})
        if result.get("isError"):
            text = _content_text(result)
            raise FreefallUnavailable(
                f"Freefall 工具 {name} 返回错误：{text[:300] or 'isError'}")
        return result

    def close(self):
        self._transport.close()


_client_cache: dict = {}
_client_lock = threading.Lock()
_transport_factory = None  # 测试注入点（返回 client 的工厂）


def set_client_factory(factory) -> None:
    """测试注入假 MCP 客户端工厂（生产保持 None → 真实传输）。"""
    global _transport_factory
    _transport_factory = factory
    with _client_lock:
        for client in _client_cache.values():
            try:
                client.close()
            except Exception:
                pass
        _client_cache.clear()


def get_client(cfg: dict = None) -> FreefallMCPClient:
    cfg = cfg or resolve_config()
    if _transport_factory is not None:
        return _transport_factory(cfg)
    key = (cfg["transport"], cfg["command"], cfg["endpoint"])
    with _client_lock:
        client = _client_cache.get(key)
        if client is None:
            client = FreefallMCPClient(cfg)
            _client_cache[key] = client
        return client


def _content_text(result: dict) -> str:
    parts = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
    return "\n".join(parts)


def _parse_result(result: dict):
    """MCP tools/call 结果 → Python 值（structuredContent 优先）。"""
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    text = _content_text(result)
    if text:
        try:
            return json.loads(text)
        except ValueError:
            return text
    return None


# ---------------------------------------------------------------- 健康检查

_health_cache: dict = {"at": 0.0, "value": None}


def freefall_status(probe: bool = True, cfg: dict = None) -> dict:
    """连接器健康状态：connected / needs_config / unreachable / disabled。

    probe=True 时真实 initialize + tools/list（5s 内缓存）；
    未配置直接 needs_config 并附安装指引，不假成功。
    """
    cfg = cfg or resolve_config()
    base = {
        "connector": "freefall", "label": "Freefall（桌面电脑操作）",
        "transport": cfg["transport"],
        "command": cfg["command"] if cfg["transport"] == "stdio" else "",
        "endpoint": cfg["endpoint"] if cfg["transport"] == "http" else "",
        "token_set": cfg["token_set"],
        "default_mode": cfg["default_mode"],
        "allowed_modes": cfg["allowed_modes"],
        "allow_drive": cfg["allow_drive"],
        "app_allowlist": cfg["app_allowlist"],
        "domain_allowlist": cfg["domain_allowlist"],
        "planner_model": cfg["planner_model"],
        "decider_model": cfg["decider_model"],
        "risk_floor": cfg["risk_floor"],
        "enabled": cfg["enabled"],
        "install_guide": INSTALL_GUIDE_ZH,
        "docs": "docs/connectors/freefall.md",
    }
    if not cfg["enabled"]:
        return {**base, "status": "disabled", "configured": False,
                "missing": ["连接器已停用（管理端启用开关关闭）"],
                "remote_tools": [], "missing_remote_tools": list(REMOTE_TOOLS),
                "detail_zh": "Freefall 连接器已停用，在管理端启用后可用。"}
    missing = _config_missing(cfg)
    if missing:
        return {**base, "status": "needs_config", "configured": False,
                "missing": missing, "remote_tools": [],
                "missing_remote_tools": list(REMOTE_TOOLS),
                "detail_zh": "Freefall 未就绪：" + "；".join(missing)}
    if not probe:
        return {**base, "status": "configured_unverified", "configured": True,
                "missing": [], "remote_tools": [],
                "missing_remote_tools": [],
                "detail_zh": "配置齐全，未探活（probe=False）。"}
    now = time.time()
    if _health_cache["value"] and now - _health_cache["at"] < 5:
        return _health_cache["value"]
    try:
        client = get_client(cfg)
        tools = client.list_tools()
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        missing_remote = [t for t in REMOTE_TOOLS if t not in names]
        value = {**base, "status": "connected", "configured": True,
                 "missing": [], "remote_tools": names,
                 "missing_remote_tools": missing_remote,
                 "detail_zh": ("已连接 Freefall MCP，远端工具 "
                               f"{len(names)} 个"
                               + (f"；缺失 {', '.join(missing_remote)}"
                                  if missing_remote else "（工具面齐全）"))}
    except FreefallNeedsConfig as e:
        value = {**base, "status": "needs_config", "configured": False,
                 "missing": [str(e)], "remote_tools": [],
                 "missing_remote_tools": list(REMOTE_TOOLS),
                 "detail_zh": str(e)}
    except FreefallUnavailable as e:
        value = {**base, "status": "unreachable", "configured": True,
                 "missing": [], "remote_tools": [],
                 "missing_remote_tools": list(REMOTE_TOOLS),
                 "detail_zh": f"Freefall MCP 不可达：{e}。"
                              "确认 Freefall 应用与 MCP server 已启动。"}
    _health_cache.update({"at": now, "value": value})
    return value


# ---------------------------------------------------------------- 证据（帧链）

_frame_state = {"seq": 0, "last_sha256": ""}
_frame_lock = threading.Lock()


def _evidence_dir() -> Path:
    raw = os.environ.get("FREEFALL_EVIDENCE_DIR", "").strip()
    if raw:
        d = Path(raw)
    else:
        try:
            from .. import config
            d = config.DATA_DIR / "freefall_evidence"
        except Exception:
            d = Path(__file__).resolve().parent.parent / "data" / "freefall_evidence"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _capture_frame(result: dict, tool: str, phase: str,
                   run_id=None, tool_call_id=None) -> dict:
    """从 observe 结果提取 JPEG 帧落证据（sha256 + 哈希链）。"""
    meta = {}
    image_b64 = ""
    for item in result.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "image" and item.get("data"):
            image_b64 = str(item["data"])
        elif item.get("type") == "text":
            try:
                parsed = json.loads(item.get("text") or "")
                if isinstance(parsed, dict):
                    meta = parsed
            except ValueError:
                pass
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        meta = {**structured, **meta}
    if not image_b64 and meta.get("jpeg"):
        image_b64 = str(meta.pop("jpeg"))
    meta.pop("jpeg", None)
    raw = b""
    if image_b64:
        try:
            raw = base64.b64decode(image_b64)
        except Exception:
            raw = b""
    digest = hashlib.sha256(raw).hexdigest() if raw else ""
    with _frame_lock:
        _frame_state["seq"] += 1
        seq = _frame_state["seq"]
        prev = _frame_state["last_sha256"]
        if digest:
            _frame_state["last_sha256"] = digest
    path = ""
    if raw:
        p = _evidence_dir() / f"freefall-{tool}-{phase}-f{seq}-{digest[:8]}.jpg"
        p.write_bytes(raw)
        path = str(p)
    remote_seq = None
    for key in ("seq", "frame_seq", "frameSeq", "sequence"):
        if meta.get(key) is not None:
            remote_seq = meta.get(key)
            break
    return {
        "kind": "freefall_screenshot", "sha256": digest, "path": path,
        "phase": phase, "frame_seq": seq, "prev_sha256": prev,
        "remote_frame_seq": remote_seq,
        "captured_at": time.time(), "run_id": run_id or "",
        "tool_call_id": tool_call_id or "", "tool": tool,
        "frame_meta": meta,
    }


def _frame_ref(evidence: dict) -> dict:
    return {"frame_seq": evidence.get("frame_seq"),
            "sha256": evidence.get("sha256", ""),
            "prev_sha256": evidence.get("prev_sha256", ""),
            "remote_frame_seq": evidence.get("remote_frame_seq"),
            "phase": evidence.get("phase", ""),
            "path": evidence.get("path", ""),
            "tool": evidence.get("tool", "")}


def _observe(client, tool, phase, run_id=None, tool_call_id=None) -> dict:
    result = client.call_tool("freefall_observe", {})
    return _capture_frame(result, tool, phase, run_id, tool_call_id)


# ---------------------------------------------------------------- 安全门

def _check_cancel(run_id) -> None:
    if not run_id:
        return
    try:
        from .. import agent_cancel
        token = agent_cancel.get_run_token(run_id)
    except Exception:
        token = None
    if token is not None and token.is_cancelled():
        try:
            get_client().call_tool("freefall_stop", {})
        except Exception:
            pass
        raise FreefallBlocked(
            f"运行 {run_id} 已取消：Freefall 动作中止并已请求 stop（迟到不写）")


def _norm_app(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "").strip().lower())


def _check_app_allowed(cfg: dict, app: str, *, required: bool = True) -> str:
    app = str(app or "").strip()
    allow = [_norm_app(a) for a in cfg["app_allowlist"]]
    if not allow:
        raise FreefallBlocked(
            "应用白名单为空：未授权任何桌面应用，写动作拒绝。"
            "先在管理端 Freefall 连接器配置授权应用（如 Safari）")
    if required and not app:
        raise FreefallBlocked("写动作须声明目标应用 app（须在应用白名单内）")
    if app and _norm_app(app) not in allow:
        raise FreefallBlocked(
            f"应用「{app}」不在授权白名单内（白名单："
            f"{', '.join(cfg['app_allowlist'])}），拒绝操作")
    return app


def _check_domain_allowed(cfg: dict, app: str, domain: str) -> str:
    domain = str(domain or "").strip().lower()
    domain = re.sub(r"^https?://", "", domain).split("/")[0].split(":")[0]
    allow = [str(d).strip().lower() for d in cfg["domain_allowlist"]]
    if domain:
        if allow and not any(domain == d or domain.endswith("." + d)
                             for d in allow):
            raise FreefallBlocked(
                f"域名 {domain} 不在授权白名单内（白名单："
                f"{', '.join(allow)}），拒绝操作")
        return domain
    if _norm_app(app) in _BROWSER_APPS and allow:
        raise FreefallBlocked(
            f"目标应用「{app}」为浏览器：须声明目标域名 domain 且在"
            "域名白名单内，拒绝无域名声明的浏览器操作")
    return ""


def _check_mode_allowed(cfg: dict, mode: str) -> str:
    mode = str(mode or cfg["default_mode"]).strip()
    if mode not in FREEFALL_MODES:
        raise FreefallBlocked(
            f"非法 Freefall 模式：{mode}（须为 {'/'.join(FREEFALL_MODES)}）")
    if mode not in cfg["allowed_modes"]:
        raise FreefallBlocked(
            f"模式 {mode} 不在管理端允许模式内"
            f"（允许：{', '.join(cfg['allowed_modes'])}），拒绝")
    if mode == "drive" and not cfg["allow_drive"]:
        raise FreefallBlocked(
            "drive 模式未获管理端允许（allow_drive 关闭）："
            "drive 还需 Freefall 应用端显式同意，拒绝")
    return mode


def _check_current_mode(cfg: dict, frame_meta: dict) -> None:
    mode = str((frame_meta or {}).get("mode") or "").strip()
    if mode:
        _check_mode_allowed(cfg, mode)


def _risk_notes(cfg: dict, app: str, lines: list, texts: list) -> list:
    notes = [f"风险地板：{cfg['risk_floor']}（管理端配置；桌面写动作"
             "一律经人工审批，地板只升不降）"]
    if _norm_app(app) in _TERMINAL_APPS:
        notes.append("目标为终端类应用：输入可能触发命令执行，审批时须逐行核对")
    joined = " ".join(texts).lower()
    for kw in ("delete", "删除", "send", "发送", "pay", "支付", "付款",
               "password", "密码", "submit", "提交"):
        if kw in joined:
            notes.append(f"动作含高风险词「{kw}」：Freefall 安全门会再确认，"
                         "本项目审批须重点核对")
            break
    if any(l.startswith("open ") for l in lines):
        notes.append("含打开应用动作：仅限白名单应用")
    return notes


# ---------------------------------------------------------------- 行命令构建

def _quote(text: str) -> str:
    s = (str(text).replace("\\", "\\\\").replace('"', '\\"')
         .replace("\n", "\\n").replace("\t", "\\t"))
    return f'"{s}"'


def _coord(value, label) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise FreefallBlocked(f"{label} 须为整数坐标，got: {value!r}")
    if v < 0 or v > 10000:
        raise FreefallBlocked(f"{label} 坐标越界（0-10000）：{v}")
    return v


def _element_id(value) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise FreefallBlocked(f"element_id 须为整数，got: {value!r}")
    if v < 0 or v > 100000:
        raise FreefallBlocked(f"element_id 越界（0-100000）：{v}")
    return v


def _check_keys(keys: str) -> str:
    chord = str(keys or "").strip().lower()
    if not _KEY_RE.match(chord):
        raise FreefallBlocked(f"非法按键组合：{keys!r}（形如 cmd+s / enter）")
    for part in chord.split("+"):
        if part not in _NAMED_KEYS and not re.fullmatch(r"[a-z0-9]", part):
            raise FreefallBlocked(f"未知按键：{part}（组合 {keys!r}）")
    return chord


def build_command_lines(actions, cfg: dict = None) -> tuple:
    """结构化动作 → Freefall 行命令（白名单动词，非法一律拒绝）。

    返回 (lines, summaries, texts)。texts 为 type/point/open 的
    明文汇总（仅供风险词扫描，不入预览/结果展示）。
    """
    cfg = cfg or resolve_config()
    actions = actions or []
    if not isinstance(actions, list) or not actions:
        raise FreefallBlocked("freefall.act 需至少一个结构化动作")
    if len(actions) > _MAX_ACTIONS:
        raise FreefallBlocked(f"freefall.act 单次动作上限 {_MAX_ACTIONS} 步")
    lines, summaries, texts = [], [], []
    for i, act in enumerate(actions, 1):
        if not isinstance(act, dict):
            raise FreefallBlocked(f"第 {i} 步动作格式非法（需对象）")
        kind = str(act.get("action") or "").strip()
        if kind == "click":
            x, y = _coord(act.get("x"), "x"), _coord(act.get("y"), "y")
            button = str(act.get("button") or "left").strip().lower()
            if button not in ("left", "right", "middle"):
                raise FreefallBlocked(f"第 {i} 步 button 非法：{button}")
            try:
                count = int(act.get("count") or 1)
            except (TypeError, ValueError):
                raise FreefallBlocked(f"第 {i} 步 count 须为整数")
            if count < 1 or count > 3:
                raise FreefallBlocked(f"第 {i} 步 count 须在 1-3")
            line = f"click {x} {y}"
            if button != "left":
                line += f" {button}"
            if count > 1:
                line += f" x{count}"
            lines.append(line)
            summaries.append(f"点击坐标 ({x},{y})"
                             + (f" {button}键" if button != "left" else "")
                             + (f" ×{count}" if count > 1 else ""))
        elif kind == "double_click":
            x, y = _coord(act.get("x"), "x"), _coord(act.get("y"), "y")
            lines.append(f"double {x} {y}")
            summaries.append(f"双击坐标 ({x},{y})")
        elif kind == "move":
            x, y = _coord(act.get("x"), "x"), _coord(act.get("y"), "y")
            lines.append(f"move {x} {y}")
            summaries.append(f"移动指针到 ({x},{y})")
        elif kind == "drag":
            x1, y1 = _coord(act.get("x1"), "x1"), _coord(act.get("y1"), "y1")
            x2, y2 = _coord(act.get("x2"), "x2"), _coord(act.get("y2"), "y2")
            lines.append(f"drag {x1} {y1} {x2} {y2}")
            summaries.append(f"拖拽 ({x1},{y1})→({x2},{y2})")
        elif kind == "scroll":
            x, y = _coord(act.get("x"), "x"), _coord(act.get("y"), "y")
            try:
                dx, dy = int(act.get("dx") or 0), int(act.get("dy") or 0)
            except (TypeError, ValueError):
                raise FreefallBlocked(f"第 {i} 步 dx/dy 须为整数")
            if abs(dx) > 5000 or abs(dy) > 5000:
                raise FreefallBlocked(f"第 {i} 步滚动量越界（±5000）")
            lines.append(f"scroll {x} {y} {dx} {dy}")
            summaries.append(f"在 ({x},{y}) 滚动 dx={dx} dy={dy}")
        elif kind == "type":
            text = str(act.get("text") or "")
            if not text:
                raise FreefallBlocked(f"第 {i} 步 type 需 text")
            if len(text) > _MAX_TYPE_CHARS:
                raise FreefallBlocked(
                    f"第 {i} 步 type 文本超长（上限 {_MAX_TYPE_CHARS} 字符）")
            lines.append(f"type {_quote(text)}")
            summaries.append(f"输入 {len(text)} 字符（明文不入预览）")
            texts.append(text)
        elif kind == "press":
            chord = _check_keys(act.get("keys"))
            lines.append(f"press {chord}")
            summaries.append(f"按键 {chord}")
        elif kind in ("hold", "release"):
            target = str(act.get("key") or "").strip().lower()
            if target == "mouse":
                button = str(act.get("button") or "left").strip().lower()
                if button not in ("left", "right", "middle"):
                    raise FreefallBlocked(f"第 {i} 步 button 非法：{button}")
                lines.append(f"{kind} mouse {button}" if kind == "hold"
                             else "release mouse")
                summaries.append(f"{'按住' if kind == 'hold' else '释放'}鼠标{button}键")
            else:
                chord = _check_keys(target)
                if "+" in chord:
                    raise FreefallBlocked(f"第 {i} 步 {kind} 只接受单个按键")
                lines.append(f"{kind} {chord}")
                summaries.append(f"{'按住' if kind == 'hold' else '释放'}按键 {chord}")
        elif kind == "wait":
            try:
                ms = int(act.get("ms") or 0)
            except (TypeError, ValueError):
                raise FreefallBlocked(f"第 {i} 步 ms 须为整数")
            if ms < 0 or ms > 10000:
                raise FreefallBlocked(f"第 {i} 步 wait 须在 0-10000ms")
            lines.append(f"wait {ms}")
            summaries.append(f"等待 {ms}ms")
        elif kind == "click_element":
            eid = _element_id(act.get("element_id"))
            lines.append(f"click #{eid}")
            summaries.append(f"点击元素 #{eid}")
        elif kind == "press_element":
            eid = _element_id(act.get("element_id"))
            lines.append(f"press #{eid}")
            summaries.append(f"触发元素 #{eid}")
        elif kind == "focus_element":
            eid = _element_id(act.get("element_id"))
            lines.append(f"focus #{eid}")
            summaries.append(f"聚焦元素 #{eid}")
        elif kind == "type_element":
            eid = _element_id(act.get("element_id"))
            text = str(act.get("text") or "")
            if not text:
                raise FreefallBlocked(f"第 {i} 步 type_element 需 text")
            if len(text) > _MAX_TYPE_CHARS:
                raise FreefallBlocked(
                    f"第 {i} 步 type_element 文本超长（上限 {_MAX_TYPE_CHARS} 字符）")
            lines.append(f"type #{eid} {_quote(text)}")
            summaries.append(f"向元素 #{eid} 输入 {len(text)} 字符（明文不入预览）")
            texts.append(text)
        elif kind == "open_app":
            app = _check_app_allowed(cfg, act.get("app"))
            if len(app) > 200:
                raise FreefallBlocked(f"第 {i} 步 app 名称过长")
            lines.append(f"open {_quote(app)}")
            summaries.append(f"打开/切换到应用「{app}」")
            texts.append(app)
        elif kind == "point":
            instruction = str(act.get("instruction") or "").strip()
            if not instruction:
                raise FreefallBlocked(f"第 {i} 步 point 需 instruction")
            if len(instruction) > _MAX_POINT_CHARS:
                raise FreefallBlocked(
                    f"第 {i} 步 point 指令超长（上限 {_MAX_POINT_CHARS} 字符）")
            lines.append(f"point {_quote(instruction)}")
            summaries.append(f"指针车道单步：{instruction}")
            texts.append(instruction)
        elif kind == "inspect":
            x, y = _coord(act.get("x"), "x"), _coord(act.get("y"), "y")
            w, h = _coord(act.get("w"), "w"), _coord(act.get("h"), "h")
            lines.append(f"inspect {x} {y} {w} {h}")
            summaries.append(f"检视区域 ({x},{y}) {w}×{h}")
        else:
            raise FreefallBlocked(
                f"第 {i} 步动作不支持：{kind!r}。仅允许结构化白名单动作"
                "（click/double_click/move/drag/scroll/type/press/hold/"
                "release/wait/click_element/press_element/focus_element/"
                "type_element/open_app/point/inspect），"
                "不提供任意命令通道")
    return lines, summaries, texts


def _mask_line(line: str) -> str:
    """展示用掩码：type 文本只露长度（防敏感输入入预览/审计）。"""
    m = re.match(r'^(type (?:#\d+ )?)"(.*)"$', line)
    if m:
        return f'{m.group(1)}"<{len(m.group(2))} chars>"'
    return line


def _preview(tool, cfg, app, domain, lines, summaries, texts,
             evidence_before=None, extra=None) -> dict:
    masked = [_mask_line(l) for l in lines]
    out = {
        "dry_run": True, "executed": False, "tool": tool,
        "app": app, "domain": domain,
        "lines": masked, "summaries": summaries,
        "plan": [f"{i}. {s}" for i, s in enumerate(summaries, 1)]
        + ["执行后回读屏幕帧并截图取证确认效果"],
        "expected_effect": "按计划在授权应用内执行桌面动作，执行后以"
                           "动作后帧与 Freefall 安全门回执确认",
        "impact_scope": f"授权应用「{app}」"
                        + (f" 域名 {domain}" if domain else "")
                        + " 内的桌面操作；不涉及白名单外应用",
        "rollback": "桌面动作无自动回滚：执行前后帧证据留痕，误操作经"
                    "应用内撤销（cmd+z）或人工在应用内改回；发送/删除/"
                    "付款类动作 Freefall 安全门会再确认",
        "risk_notes": _risk_notes(cfg, app, lines, texts),
        "risk_floor": cfg["risk_floor"],
        "freefall_mode_note": "执行时 Freefall 当前模式须在允许模式内；"
                              "dry-run 模式下 Freefall 本身只记录不真执行",
    }
    if evidence_before is not None:
        out["evidence_before"] = evidence_before
        out["frames"] = [_frame_ref(evidence_before)]
    if extra:
        out.update(extra)
    return out


# ---------------------------------------------------------------- 工具实现

_SCOPE = ("Supervisor", "Analyst", "Selector", "Support")


def freefall_health(probe: bool = True, run_id: str = None,
                    tool_call_id: str = None) -> dict:
    return freefall_status(probe=bool(probe))


def freefall_observe(run_id: str = None, tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    client = get_client(cfg)
    ev = _observe(client, "freefall.observe", "after", run_id, tool_call_id)
    return {"status": "ok", "executed": True,
            "frame": ev["frame_meta"], "evidence": [ev],
            "frames": [_frame_ref(ev)],
            "note": "帧为 Freefall 最新屏幕帧；证据图已落盘（sha256 链）"}


def freefall_preview(actions: list = None, app: str = "", domain: str = "",
                     run_id: str = None, tool_call_id: str = None) -> dict:
    """显式预览（read）：校验动作计划并取动作前帧，零 act 调用。"""
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    app = _check_app_allowed(cfg, app)
    domain = _check_domain_allowed(cfg, app, domain)
    lines, summaries, texts = build_command_lines(actions, cfg)
    client = get_client(cfg)
    ev = _observe(client, "freefall.preview", "before", run_id, tool_call_id)
    _check_current_mode(cfg, ev["frame_meta"])
    return _preview("freefall.act", cfg, app, domain, lines, summaries,
                    texts, evidence_before=ev)


def freefall_act(actions: list = None, app: str = "", domain: str = "",
                 dry_run: bool = False, run_id: str = None,
                 tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    app = _check_app_allowed(cfg, app)
    domain = _check_domain_allowed(cfg, app, domain)
    lines, summaries, texts = build_command_lines(actions, cfg)
    client = get_client(cfg)
    before = _observe(client, "freefall.act", "before", run_id, tool_call_id)
    _check_current_mode(cfg, before["frame_meta"])
    if dry_run:
        return _preview("freefall.act", cfg, app, domain, lines, summaries,
                        texts, evidence_before=before)
    _check_cancel(run_id)  # 写动作前复检：迟到取消不触发 act
    result = client.call_tool("freefall_act", {"lines": lines})
    results = _parse_result(result)
    after = _observe(client, "freefall.act", "after", run_id, tool_call_id)
    return {"status": "ok", "executed": True, "dry_run": False,
            "app": app, "domain": domain,
            "lines": [_mask_line(l) for l in lines],
            "summaries": summaries,
            "results": results,
            "freefall_mode": (after["frame_meta"] or {}).get("mode")
            or (before["frame_meta"] or {}).get("mode") or "",
            "evidence": [before, after],
            "frames": [_frame_ref(before), _frame_ref(after)]}


def freefall_point(instruction: str = "", app: str = "", domain: str = "",
                   dry_run: bool = False, run_id: str = None,
                   tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    app = _check_app_allowed(cfg, app)
    domain = _check_domain_allowed(cfg, app, domain)
    instruction = str(instruction or "").strip()
    if not instruction:
        raise FreefallBlocked("freefall.point 需 instruction")
    if len(instruction) > _MAX_POINT_CHARS:
        raise FreefallBlocked(f"point 指令超长（上限 {_MAX_POINT_CHARS} 字符）")
    lines, summaries, texts = build_command_lines(
        [{"action": "point", "instruction": instruction}], cfg)
    client = get_client(cfg)
    before = _observe(client, "freefall.point", "before", run_id, tool_call_id)
    _check_current_mode(cfg, before["frame_meta"])
    if dry_run:
        return _preview("freefall.point", cfg, app, domain, lines, summaries,
                        texts, evidence_before=before)
    _check_cancel(run_id)
    result = client.call_tool("freefall_point", {"instruction": instruction})
    after = _observe(client, "freefall.point", "after", run_id, tool_call_id)
    return {"status": "ok", "executed": True, "dry_run": False,
            "app": app, "domain": domain, "instruction": instruction,
            "results": _parse_result(result),
            "evidence": [before, after],
            "frames": [_frame_ref(before), _frame_ref(after)]}


def freefall_run_task(text: str = "", app: str = "", domain: str = "",
                      mode: str = "", dry_run: bool = False,
                      run_id: str = None, tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    app = _check_app_allowed(cfg, app)
    domain = _check_domain_allowed(cfg, app, domain)
    text = str(text or "").strip()
    if not text:
        raise FreefallBlocked("freefall.run_task 需任务文本 text")
    if len(text) > 2000:
        raise FreefallBlocked("任务文本超长（上限 2000 字符）")
    mode = _check_mode_allowed(cfg, mode or cfg["default_mode"])
    provider = cfg["planner_model"] or None
    decider = cfg["decider_model"] or None
    client = get_client(cfg)
    before = _observe(client, "freefall.run_task", "before", run_id,
                      tool_call_id)
    summaries = [f"在应用「{app}」以 {mode} 模式启动 Freefall 任务：{text[:120]}"]
    if dry_run:
        return _preview("freefall.run_task", cfg, app, domain, [], summaries,
                        [text], evidence_before=before,
                        extra={"mode": mode, "provider": provider,
                               "decider": decider,
                               "expected_effect": "启动 Freefall 任务并返回 "
                                                  "task_id，后续以 "
                                                  "freefall.task_status 跟踪"})
    _check_cancel(run_id)
    result = client.call_tool("freefall_run_task", {
        "text": text, "mode": mode, "provider": provider,
        "decider": decider})
    task = _parse_result(result)
    after = _observe(client, "freefall.run_task", "after", run_id,
                     tool_call_id)
    task_id = None
    if isinstance(task, dict):
        task_id = task.get("task_id") or task.get("id")
    return {"status": "ok", "executed": True, "dry_run": False,
            "app": app, "domain": domain, "mode": mode,
            "provider": provider, "decider": decider,
            "task": task, "task_id": task_id,
            "evidence": [before, after],
            "frames": [_frame_ref(before), _frame_ref(after)],
            "note": "任务在 Freefall 侧异步执行；以 freefall.task_status "
                    "跟踪，freefall.stop 可中止"}


def freefall_task_status(task_id: int = 0, run_id: str = None,
                         tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    client = get_client(cfg)
    result = client.call_tool("freefall_task_status",
                              {"id": _element_id(task_id)})
    return {"status": "ok", "task": _parse_result(result)}


def freefall_tasks(run_id: str = None, tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    client = get_client(cfg)
    result = client.call_tool("freefall_tasks", {})
    return {"status": "ok", "tasks": _parse_result(result)}


def freefall_decide(questions: list = None, run_id: str = None,
                    tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    questions = questions or []
    if not isinstance(questions, list) or not questions:
        raise FreefallBlocked("freefall.decide 需至少一个类型化问题")
    if len(questions) > 10:
        raise FreefallBlocked("freefall.decide 单次问题上限 10 个")
    cleaned = []
    for i, q in enumerate(questions, 1):
        if not isinstance(q, dict):
            raise FreefallBlocked(f"第 {i} 个问题格式非法（需对象）")
        name = str(q.get("name") or "").strip()
        kind = str(q.get("kind") or "").strip()
        instructions = str(q.get("instructions") or "").strip()
        if not name or kind not in ("predicate", "choice", "score") \
                or not instructions:
            raise FreefallBlocked(
                f"第 {i} 个问题须含 name/kind(predicate|choice|score)/instructions")
        entry = {"name": name, "kind": kind, "instructions": instructions}
        if kind == "choice":
            options = [str(o) for o in (q.get("options") or []) if str(o).strip()]
            if not options:
                raise FreefallBlocked(f"第 {i} 个 choice 问题须含 options")
            entry["options"] = options
        if kind == "score":
            try:
                levels = int(q.get("levels") or 0)
            except (TypeError, ValueError):
                levels = 0
            if levels < 2 or levels > 10:
                raise FreefallBlocked(f"第 {i} 个 score 问题 levels 须在 2-10")
            entry["levels"] = levels
        cleaned.append(entry)
    client = get_client(cfg)
    ev = _observe(client, "freefall.decide", "before", run_id, tool_call_id)
    result = client.call_tool("freefall_decide", {"questions": cleaned})
    return {"status": "ok", "answers": _parse_result(result),
            "questions": cleaned, "evidence": [ev],
            "frames": [_frame_ref(ev)]}


def freefall_stop(run_id: str = None, tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    client = get_client(cfg)
    result = client.call_tool("freefall_stop", {})
    return {"status": "ok", "executed": True,
            "result": _parse_result(result),
            "note": "已请求 Freefall 停止当前任务与待执行命令"}


def freefall_set_mode(mode: str = "", dry_run: bool = False,
                      run_id: str = None, tool_call_id: str = None) -> dict:
    cfg = resolve_config()
    _ensure_configured(cfg)
    _check_cancel(run_id)
    mode = _check_mode_allowed(cfg, mode)
    client = get_client(cfg)
    before = _observe(client, "freefall.set_mode", "before", run_id,
                      tool_call_id)
    if dry_run:
        return _preview("freefall.set_mode", cfg, "", "", [],
                        [f"切换 Freefall 模式为 {mode}"], [],
                        evidence_before=before,
                        extra={"mode": mode,
                               "expected_effect": f"Freefall 空闲时切换到 "
                                                  f"{mode} 模式"
                                                  + ("（drive 仍需应用端同意）"
                                                     if mode == "drive" else "")})
    _check_cancel(run_id)
    result = client.call_tool("freefall_set_mode", {"mode": mode})
    after = _observe(client, "freefall.set_mode", "after", run_id,
                     tool_call_id)
    return {"status": "ok", "executed": True, "dry_run": False,
            "mode": mode, "result": _parse_result(result),
            "evidence": [before, after],
            "frames": [_frame_ref(before), _frame_ref(after)]}


# ---------------------------------------------------------------- 注册元数据

_ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": [
            "click", "double_click", "move", "drag", "scroll", "type",
            "press", "hold", "release", "wait", "click_element",
            "press_element", "focus_element", "type_element", "open_app",
            "point", "inspect"]},
        "x": {"type": "integer"}, "y": {"type": "integer"},
        "x1": {"type": "integer"}, "y1": {"type": "integer"},
        "x2": {"type": "integer"}, "y2": {"type": "integer"},
        "w": {"type": "integer"}, "h": {"type": "integer"},
        "dx": {"type": "integer"}, "dy": {"type": "integer"},
        "button": {"type": "string", "enum": ["left", "right", "middle"]},
        "count": {"type": "integer"},
        "text": {"type": "string"}, "keys": {"type": "string"},
        "key": {"type": "string"}, "ms": {"type": "integer"},
        "element_id": {"type": "integer"}, "app": {"type": "string"},
        "instruction": {"type": "string"},
    },
    "required": ["action"],
}

FREEFALL_TOOL_DEFS = {
    "freefall.health": {
        "fn": freefall_health, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "Freefall 连接器健康检查（connected/needs_config/unreachable/disabled，未就绪附安装指引）",
        "input_schema": {"type": "object", "properties": {
            "probe": {"type": "boolean"}}, "required": []}},
    "freefall.observe": {
        "fn": freefall_observe, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "看屏幕：取 Freefall 最新帧（帧序号/mode/label/任务状态）并截图落证据",
        "input_schema": {"type": "object", "properties": {}, "required": []}},
    "freefall.preview": {
        "fn": freefall_preview, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "桌面动作 dry-run 预览：结构化动作校验成行命令计划+动作前帧证据，零执行",
        "input_schema": {"type": "object", "properties": {
            "actions": {"type": "array", "items": _ACTION_SCHEMA},
            "app": {"type": "string", "description": "目标应用（须在白名单内）"},
            "domain": {"type": "string", "description": "浏览器目标域名（须在白名单内）"}},
            "required": ["actions", "app"]}},
    "freefall.act": {
        "fn": freefall_act, "side_effect": "commit", "risk_level": "high",
        "approval_required": True, "category": "execution",
        "description": "在授权应用内执行桌面动作（点击/输入/滚动/按键/元素操作；commit 须人工批准，dry-run 只预览；动作前后截图取证）",
        "input_schema": {"type": "object", "properties": {
            "actions": {"type": "array", "items": _ACTION_SCHEMA},
            "app": {"type": "string"}, "domain": {"type": "string"},
            "dry_run": {"type": "boolean"}},
            "required": ["actions", "app"]}},
    "freefall.point": {
        "fn": freefall_point, "side_effect": "commit", "risk_level": "high",
        "approval_required": True, "category": "execution",
        "description": "单步鼠标动作交 Freefall 指针车道（如「点击 Apply 按钮」；commit 须人工批准）",
        "input_schema": {"type": "object", "properties": {
            "instruction": {"type": "string"}, "app": {"type": "string"},
            "domain": {"type": "string"}, "dry_run": {"type": "boolean"}},
            "required": ["instruction", "app"]}},
    "freefall.run_task": {
        "fn": freefall_run_task, "side_effect": "commit", "risk_level": "high",
        "approval_required": True, "category": "execution",
        "description": "在授权应用内启动 Freefall 任务（planner/decider 按管理端两级模型映射；commit 须人工批准，返回 task_id）",
        "input_schema": {"type": "object", "properties": {
            "text": {"type": "string"}, "app": {"type": "string"},
            "domain": {"type": "string"},
            "mode": {"type": "string",
                     "enum": ["dry-run", "background", "drive", "guide"]},
            "dry_run": {"type": "boolean"}},
            "required": ["text", "app"]}},
    "freefall.task_status": {
        "fn": freefall_task_status, "side_effect": "read",
        "risk_level": "low", "approval_required": False,
        "category": "perception",
        "description": "查询单个 Freefall 任务状态（含完成态与备注）",
        "input_schema": {"type": "object", "properties": {
            "task_id": {"type": "integer"}}, "required": ["task_id"]}},
    "freefall.tasks": {
        "fn": freefall_tasks, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "列出 Freefall 会话内任务（进行中/排队/完成/停止）",
        "input_schema": {"type": "object", "properties": {}, "required": []}},
    "freefall.decide": {
        "fn": freefall_decide, "side_effect": "read", "risk_level": "low",
        "approval_required": False, "category": "perception",
        "description": "就当前屏幕向 Freefall decider 提类型化问题（predicate/choice/score），只判断不动作",
        "input_schema": {"type": "object", "properties": {
            "questions": {"type": "array", "items": {"type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string",
                             "enum": ["predicate", "choice", "score"]},
                    "instructions": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "levels": {"type": "integer"}},
                "required": ["name", "kind", "instructions"]}}},
            "required": ["questions"]}},
    "freefall.stop": {
        "fn": freefall_stop, "side_effect": "draft", "risk_level": "low",
        "approval_required": False, "category": "execution",
        "description": "停止 Freefall 当前任务与待执行命令（安全动作，免审批立即执行）",
        "input_schema": {"type": "object", "properties": {}, "required": []}},
    "freefall.set_mode": {
        "fn": freefall_set_mode, "side_effect": "commit",
        "risk_level": "medium", "approval_required": True,
        "category": "execution",
        "description": "切换 Freefall 输入模式（dry-run/background/drive/guide；commit 须人工批准，drive 需管理端允许+应用端同意）",
        "input_schema": {"type": "object", "properties": {
            "mode": {"type": "string",
                     "enum": ["dry-run", "background", "drive", "guide"]},
            "dry_run": {"type": "boolean"}}, "required": ["mode"]}},
}

FREEFALL_MCP_DESCRIPTORS = [
    {"name": name, "description": d["description"],
     "inputSchema": d["input_schema"],
     "annotations": {
         "readOnlyHint": d["side_effect"] == "read",
         "destructiveHint": d["side_effect"] == "commit",
         "idempotentHint": d["side_effect"] == "commit",
         "side_effect": d["side_effect"],
         "risk_level": d["risk_level"],
         "approval_required": d["approval_required"],
         "safety_gate": "app_allowlist+approval+dry_run+evidence"
         if d["side_effect"] == "commit" else "gateway"}}
    for name, d in FREEFALL_TOOL_DEFS.items()
]

_TIMEOUTS = {"freefall.act": 60.0, "freefall.run_task": 45.0,
             "freefall.point": 45.0, "freefall.observe": 30.0,
             "freefall.decide": 30.0, "freefall.preview": 30.0}


def build_freefall_tool_specs():
    """返回 tools_robust.ToolSpec 列表（经连接器工具路径并入注册表）。"""
    from ..tools_robust import ToolSpec
    specs = []
    for name, d in FREEFALL_TOOL_DEFS.items():
        specs.append(ToolSpec(
            name=name, fn=d["fn"], description=d["description"],
            timeout_s=_TIMEOUTS.get(name, 20.0),
            max_retries=1 if d["side_effect"] == "read" else 0,
            idempotent=d["side_effect"] == "commit",
            permission_scope=_SCOPE, category=d["category"],
            side_effect=d["side_effect"], risk_level=d["risk_level"],
            # 桌面动作是会话状态动作：同参数两次点击是两个动作，
            # 不按参数哈希跨运行去重（与 browser_tools 同口径）
            idempotency_policy="none",
            approval_required=d["approval_required"],
            input_schema=d["input_schema"],
            result_provenance="connectors.freefall_connector（Freefall MCP）"))
    return specs
