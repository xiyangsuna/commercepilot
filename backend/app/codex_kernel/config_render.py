"""CODEX_HOME 配置渲染：剥离集模板（P0 已验证，逐字沿用口径）。

四层纵深（P0 关卡 2 断言 PASS 的同一份口径）：
1. 工具面剥离：catalog.json（shell_type disabled / tool_mode direct /
   apply_patch null / multi_agent null / supports_search_tool false /
   experimental_supported_tools []）+ config 关全部危险 feature，
   web_search disabled，[agents] enabled=false，update_plan 开。
2. 沙箱兜底：sandbox_mode=read-only。
3. 审批兜底：宿主对 command/fileChange/permissions 一律 decline
   （approval_bridge）。
4. 进程隔离：独立 CODEX_HOME + shell_environment_policy inherit=none。
"""
from __future__ import annotations

import json
import os
import re
import shutil

_HERE = os.path.dirname(os.path.abspath(__file__))
CATALOG_TEMPLATE = os.path.join(_HERE, "catalog.json")

# P0 剥离集：必须保持关闭的 feature（断言测试以此为准）
DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "multi_agent", "multi_agent_v2",
    "view_image", "image_generation", "apps", "plugins", "computer_use",
    "browser_use", "browser_use_external", "sleep_tool", "goals",
    "memories",
)

CONFIG_TEMPLATE = '''model = "deepseek-v4-pro"
model_provider = "cp_router"
model_reasoning_summary = "auto"
model_catalog_json = "{catalog_path}"
web_search = "disabled"
approval_policy = "on-request"
sandbox_mode = "read-only"

[features]
shell_tool = false
unified_exec = false
multi_agent = false
multi_agent_v2 = false
view_image = false
image_generation = false
apps = false
plugins = false
computer_use = false
browser_use = false
browser_use_external = false
sleep_tool = false
goals = false
memories = false
hooks = true

[agents]
enabled = false

[tools.update_plan]
enabled = true

[shell_environment_policy]
inherit = "none"

[model_providers.cp_router]
name = "CommercePilot Deterministic Router (Qoder delegate backend)"
base_url = "{responses_base_url}"
env_key = "CP_ROUTER_API_KEY"
wire_api = "responses"
http_headers = {{ "X-CP-Internal-Token" = "{internal_token}" }}

{mcp_sections}
'''


def _mcp_sections(mcp_base_url: str, internal_token: str) -> str:
    """六域 MCP 配置段（P1b）：registry 单一事实源生成——enabled_tools
    白名单、per-tool approval_mode（写=prompt）、tool_timeout_sec 按
    域内最大工具超时。"""
    from ..mcp_servers import registry
    tools = registry.all_tools()
    lines: list[str] = []
    for server in registry.SERVERS:
        names = registry.tools_for_server(server)
        if not names:
            continue
        mcp_names = [tools[n]["mcp_name"] for n in names]
        timeout = max(int(tools[n]["timeout_s"]) for n in names)
        lines.append(f"[mcp_servers.{server}]")
        lines.append(f'url = "{mcp_base_url}/mcp/{server}"')
        lines.append("required = true")
        lines.append("startup_timeout_sec = 60")
        lines.append(f"tool_timeout_sec = {timeout}")
        lines.append('default_tools_approval_mode = "approve"')
        lines.append("enabled_tools = ["
                     + ", ".join(f'"{n}"' for n in mcp_names) + "]")
        lines.append('http_headers = { "X-CP-Internal-Token" = "'
                     + internal_token + '" }')
        lines.append("")
        for n in names:
            if tools[n]["approval_mode"] == "prompt":
                lines.append(
                    f"[mcp_servers.{server}.tools.{tools[n]['mcp_name']}]")
                lines.append('approval_mode = "prompt"')
                lines.append("")
    return "\n".join(lines)


def data_root() -> str:
    root = os.environ.get("CODEX_KERNEL_DATA_ROOT", "").strip()
    if root:
        return root
    backend = os.path.dirname(os.path.dirname(_HERE))
    return os.path.join(backend, "data", "codex-kernel")


def backend_port() -> int:
    try:
        return int(os.environ.get("CP_BACKEND_PORT", "8000"))
    except ValueError:
        return 8000


def safe_owner(owner_id: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(owner_id or "owner"))
    return s[:64] or "owner"


def codex_home_for(owner_id: str) -> str:
    return os.path.join(data_root(), "homes", safe_owner(owner_id))


def scratch_for(owner_id: str) -> str:
    return os.path.join(data_root(), "scratch", safe_owner(owner_id))


def internal_token() -> str:
    """内部端点共享 token：env 优先，否则数据根 token 文件（0600）。

    token 只进 CODEX_HOME config 与请求头，不落证据/日志。
    """
    tok = os.environ.get("CODEX_KERNEL_INTERNAL_TOKEN", "").strip()
    if tok:
        return tok
    root = data_root()
    os.makedirs(root, exist_ok=True)
    path = os.path.join(root, "internal-token")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    import secrets
    tok = secrets.token_hex(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(tok)
    return tok


def render_home(owner_id: str) -> str:
    """生成/刷新该用户的 CODEX_HOME（config.toml + catalog），返回 home。"""
    home = codex_home_for(owner_id)
    os.makedirs(home, exist_ok=True)
    os.makedirs(scratch_for(owner_id), exist_ok=True)
    catalog_dst = os.path.join(data_root(), "catalog.json")
    os.makedirs(data_root(), exist_ok=True)
    shutil.copyfile(CATALOG_TEMPLATE, catalog_dst)
    port = backend_port()
    cfg = CONFIG_TEMPLATE.format(
        catalog_path=catalog_dst,
        responses_base_url=f"http://127.0.0.1:{port}/internal/codex/v1",
        mcp_sections=_mcp_sections(f"http://127.0.0.1:{port}",
                                   internal_token()),
        internal_token=internal_token(),
    )
    with open(os.path.join(home, "config.toml"), "w", encoding="utf-8") as f:
        f.write(cfg)
    return home


def catalog_stripping_assertions() -> dict:
    """catalog 剥离字段自检（供测试/启动探针复用）。"""
    with open(CATALOG_TEMPLATE, encoding="utf-8") as f:
        cat = json.load(f)
    m = (cat.get("models") or [{}])[0]
    checks = {
        "shell_type_disabled": m.get("shell_type") == "disabled",
        "tool_mode_direct": m.get("tool_mode") == "direct",
        "apply_patch_null": m.get("apply_patch_tool_type") is None,
        "multi_agent_null": m.get("multi_agent_version") is None,
        "search_tool_false": m.get("supports_search_tool") is False,
        "experimental_tools_empty": m.get("experimental_supported_tools") == [],
    }
    return {"checks": checks, "pass": all(checks.values()),
            "slug": m.get("slug")}
