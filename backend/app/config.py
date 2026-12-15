import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_DIR / "data"


def load_env_file(path: Path | None = None) -> int:
    """进程环境优先；服务器或生产模式仅加载显式指定的环境文件。"""
    configured_path = os.environ.get("CP_ENV_FILE")
    if path is None and not configured_path:
        mode = os.environ.get("CP_RUNTIME_MODE", "").strip().lower()
        production = os.environ.get("CP_PROFILE", "").strip().lower() in ("production", "prod")
        if mode == "server" or (mode != "local" and production):
            return 0
    env_path = path or Path(configured_path or (BACKEND_DIR / ".env"))
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    injected = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            injected += 1
    return injected


load_env_file()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def qoder_local_login_enabled() -> bool:
    return _env_flag("QODER_USE_LOCAL_LOGIN", False)


def profile() -> str:
    """运行 profile（CP_PROFILE）：production / development / test，未设置按 development。"""
    return os.environ.get("CP_PROFILE", "").strip().lower() or "development"


def is_production_profile() -> bool:
    """是否为生产 profile（production/prod）。"""
    return profile() in ("production", "prod")


def seed_demo_enabled() -> bool:
    """演示种子数据开关（去 Mock，enterprise-pg-demock B 线）。

    语义：显式 CP_SEED_DEMO=1/0 优先；未显式设置时由 profile 决定——
    生产 profile（CP_PROFILE=production）默认关（不播种演示工单、不进入
    演示热点/品牌/离线种子候选），开发 profile 默认开（保留可开关的联调数据）。
    """
    raw = os.environ.get("CP_SEED_DEMO", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return not is_production_profile()


def warmup_enabled() -> bool:
    """启动预热开关（CP_WARMUP，默认关）：本地运行开启，预拉热点/关注词。"""
    return _env_flag("CP_WARMUP", False)


def bridge_base_url() -> str:
    """Muse 桥接源头基址（OpenAI 兼容 /v1）。

    env 别名：MUSE_BRIDGE_BASE_URL 优先，其次 MUSE_BRIDGE_SOURCE_URL；
    未设置时用本机源头默认 http://127.0.0.1:8791/v1。非本机部署
    （如 Mac 本地经隧道连源头）填隧道地址即可，缺 /v1 后缀自动补齐。
    """
    raw = (os.environ.get("MUSE_BRIDGE_BASE_URL", "").strip()
           or os.environ.get("MUSE_BRIDGE_SOURCE_URL", "").strip()
           or "http://127.0.0.1:8791/v1").rstrip("/")
    if not raw.endswith("/v1"):
        raw += "/v1"
    return raw


def bridge_queue_fallback_allowed() -> bool:
    """源头不可达时是否允许回退本地文件队列。

    文件队列靠与源头同机的定时工作者作答：源头在本机（127.0.0.1/
    localhost）时回退有意义；源头在远端（隧道地址）时本地队列没有
    工作者，回退只会长等超时——此时直接判源头不可达、回退规则模式。
    env MUSE_BRIDGE_QUEUE_FALLBACK=1/0 可强制覆盖。
    """
    raw = os.environ.get("MUSE_BRIDGE_QUEUE_FALLBACK", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    from urllib.parse import urlparse
    host = (urlparse(bridge_base_url()).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")

def db_path() -> Path:
    p = os.environ.get("COMMERCEPILOT_DB_PATH")
    if p: return Path(p)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "commercepilot.db"

def database_url() -> str:
    """PostgreSQL 连接串（企业级主存储）。未配置返回空串 → SQLite 本地兜底。"""
    return os.environ.get("DATABASE_URL", "").strip()

def is_postgres() -> bool:
    u = database_url().lower()
    return u.startswith("postgresql://") or u.startswith("postgres://")

def db_identity() -> str:
    """当前数据库身份键（schema 记忆/缓存隔离用）：PG 用连接串，SQLite 用文件路径。"""
    return database_url() if is_postgres() else str(db_path())

def checkpoint_path() -> Path:
    p = os.environ.get("COMMERCEPILOT_CHECKPOINT_PATH")
    if p: return Path(p)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR / "checkpoints.db"

# ---------- LLM 配置（企业级 P0-6：OpenAI-compatible 统一解析） ----------
#
# 解析顺序：
#   1. 显式 LLM_BASE_URL + LLM_API_KEY（+ LLM_MODEL），任意 OpenAI-compatible 服务
#   2. DEEPSEEK_API_KEY → DeepSeek 直连（https://api.deepseek.com）
#   3. OPENAI_API_KEY → OpenAI（https://api.openai.com/v1）
# 成本/可靠性旋钮：LLM_TIMEOUT_S、LLM_MAX_RETRIES、LLM_MAX_COST_CNY
# （单次专家运行成本上限）、LLM_PRICE_IN_PER_1K、LLM_PRICE_OUT_PER_1K
# （每 1K token 单价，CNY；缺省按 provider 给保守估值，可由环境覆盖）。

_PROVIDER_DEFAULTS = {
    "deepseek": {"base_url": "https://api.deepseek.com", "model": "deepseek-chat",
                 "litellm_prefix": "deepseek",
                 "price_in_per_1k": 0.001, "price_out_per_1k": 0.002},
    "dashscope": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "model": "qwen-plus", "litellm_prefix": "dashscope",
                  "price_in_per_1k": 0.0008, "price_out_per_1k": 0.002},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini",
               "litellm_prefix": "openai",
               "price_in_per_1k": 0.0011, "price_out_per_1k": 0.0043},
    "ollama": {"base_url": "http://localhost:11434", "model": "commercepilot-support:v1",
               "litellm_prefix": "ollama",
               "price_in_per_1k": 0.0, "price_out_per_1k": 0.0},
    "custom": {"base_url": "", "model": "", "litellm_prefix": "openai",
               "price_in_per_1k": 0.001, "price_out_per_1k": 0.002},
    # Muse 桥接：用户的个人 Agent 充当模型后端，经本地 HTTP 源头
    # （OpenAI 兼容，scripts/muse_bridge_source.py）接入，文件队列兜底
    # （见 agents/muse_bridge.py）；真实 key 配置后自动让位。
    "muse_bridge": {"base_url": "http://127.0.0.1:8791/v1",
                    "model": "muse-spark-1.3-bridge",
                    "litellm_prefix": "muse_bridge",
                    "price_in_per_1k": 0.0, "price_out_per_1k": 0.0},
    # Qoder：官方 qodercli 无头模式（PAT 鉴权，credits 计费，
    # token 用量不回传故单价记 0、台账记 credits）
    "qoder": {"base_url": "qoder-cli://local", "model": "Ultimate",
              "litellm_prefix": "qoder",
              "price_in_per_1k": 0.0, "price_out_per_1k": 0.0},
}

# provider 解析优先级（主 provider 在前，其余已配置的依次作 fallback）
_PROVIDER_ORDER = ["custom", "deepseek", "dashscope", "openai",
                   "qoder", "muse_bridge", "ollama"]

import contextvars

# 当前请求的操作者（auth 中间件写入；后台系统任务为 None）。
# Muse 桥接的「仅限所有者本人」守卫依赖它区分本人/他人调用。
current_actor: contextvars.ContextVar = contextvars.ContextVar(
    "cp_current_actor", default=None)


def set_current_actor(user) -> None:
    if user:
        current_actor.set({"username": user.get("username", ""),
                           "role": user.get("role", "")})
    else:
        current_actor.set(None)


def owner_username() -> str:
    """所有者特殊账号用户名（env OWNER_USERNAME，未设置返回空串）。"""
    return os.environ.get("OWNER_USERNAME", "").strip()


def owner_password() -> str:
    """所有者账号初始密码（仅 env 读取，绝不落盘/入日志明文）。"""
    return os.environ.get("OWNER_PASSWORD", "")


def bridge_owner() -> str:
    """Muse 桥接的唯一授权账号名（所有者特殊账号）。

    口径（2026-12-14 用户澄清）：显式 MUSE_BRIDGE_OWNER 优先，其次
    所有者账号 OWNER_USERNAME。普通 admin（非 owner）不再兼容放行——
    桥接只服务所有者本人，其他账号须配置自己的模型密钥。
    两者皆未配置时返回空串（仅 role=owner 的登录账号可触发）。
    """
    return (os.environ.get("MUSE_BRIDGE_OWNER") or owner_username() or "")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default

@dataclass
class LLMConfig:
    provider: str = ""          # deepseek | openai | custom | ""（未配置）
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout_s: float = 30.0
    max_retries: int = 2
    max_cost_cny: float = 1.0   # 单次专家运行成本上限（CNY）
    price_in_per_1k: float = 0.001
    price_out_per_1k: float = 0.002
    max_tool_rounds: int = 4
    litellm_model: str = ""       # LiteLLM 路由模型名（如 deepseek/deepseek-chat）
    fallbacks: list = None        # [{provider, litellm_model, api_key, api_base}]
    rpm: int = 60                 # 网关限流（每分钟请求数，0=不限）
    usd_cny_rate: float = 7.2     # LiteLLM USD 成本折算 CNY 汇率

    @property
    def enabled(self) -> bool:
        if not (self.base_url and self.model):
            return False
        if self.provider == "qoder":
            return bool(self.api_key) or qoder_local_login_enabled()
        # deep2-models：本地/云凭证类提供商可无单 key 生效
        return bool(self.api_key) or self.provider in (
            "ollama", "muse_bridge", "lmstudio", "vllm", "bedrock", "vertex_ai",
            "claude_code")

    def provider_chain(self) -> list:
        """主 provider + fallback 链（网关按序尝试）。"""
        chain = [{"provider": self.provider, "litellm_model": self.litellm_model,
                  "api_key": self.api_key, "api_base": self.base_url}]
        chain += list(self.fallbacks or [])
        return chain

    def cost_cny(self, prompt_tokens: int, completion_tokens: int) -> float:
        return round(prompt_tokens / 1000.0 * self.price_in_per_1k
                     + completion_tokens / 1000.0 * self.price_out_per_1k, 6)

def _provider_entry(provider: str):
    """读取单个 provider 的环境配置；未配置返回 None。"""
    if provider == "custom":
        if os.environ.get("LLM_API_KEY") and os.environ.get("LLM_BASE_URL"):
            return {"base_url": os.environ["LLM_BASE_URL"],
                    "api_key": os.environ["LLM_API_KEY"],
                    "model": os.environ.get("LLM_MODEL", "")}
        return None
    if provider == "deepseek" and os.environ.get("DEEPSEEK_API_KEY"):
        return {"base_url": os.environ.get("DEEPSEEK_BASE_URL", ""),
                "api_key": os.environ["DEEPSEEK_API_KEY"],
                "model": os.environ.get("DEEPSEEK_MODEL", "") or os.environ.get("LLM_MODEL", "")}
    if provider == "dashscope" and os.environ.get("DASHSCOPE_API_KEY"):
        return {"base_url": os.environ.get("DASHSCOPE_BASE_URL", ""),
                "api_key": os.environ["DASHSCOPE_API_KEY"],
                "model": os.environ.get("DASHSCOPE_MODEL", "") or os.environ.get("LLM_MODEL", "")}
    if provider == "openai" and os.environ.get("OPENAI_API_KEY"):
        return {"base_url": os.environ.get("OPENAI_BASE_URL", ""),
                "api_key": os.environ["OPENAI_API_KEY"],
                "model": os.environ.get("OPENAI_MODEL", "") or os.environ.get("LLM_MODEL", "")}
    if provider == "muse_bridge" and os.environ.get("MUSE_BRIDGE", "").lower() in ("1", "true", "yes"):
        return {"base_url": bridge_base_url(),
                "api_key": os.environ.get("MUSE_BRIDGE_SOURCE_TOKEN", "").strip(),
                "model": os.environ.get("MUSE_BRIDGE_MODEL", "") or "muse-spark-1.3-bridge"}
    if provider == "qoder" and (os.environ.get("QODER_PERSONAL_ACCESS_TOKEN")
                                or qoder_local_login_enabled()):
        from .agents.model_providers import find_qoder_cli
        if not find_qoder_cli():
            return None
        return {"base_url": "qoder-cli://local",
                "api_key": os.environ.get("QODER_PERSONAL_ACCESS_TOKEN", ""),
                "model": os.environ.get("QODER_MODEL", "") or os.environ.get("LLM_MODEL", "")}
    if provider == "ollama" and (os.environ.get("OLLAMA_MODEL") or os.environ.get("OLLAMA_BASE_URL")):
        return {"base_url": os.environ.get("OLLAMA_BASE_URL", ""),
                "api_key": "",
                "model": os.environ.get("OLLAMA_MODEL", "")}
    return None


def _litellm_model(provider: str, model: str) -> str:
    prefix = _PROVIDER_DEFAULTS[provider]["litellm_prefix"]
    return model if model.startswith(prefix + "/") else f"{prefix}/{model}"


def _scene_llm_config(scene: str):
    """场景路由解析（deep2-models 最小扩展）：路由命中且已配置时返回
    对应 LLMConfig；未命中/未配置返回 None 走既有 env 链（不静默换模型，
    未配置状态由模型配置页明示）。"""
    try:
        from .agents.model_providers import resolve_scene
        r = resolve_scene(scene)
    except Exception:
        return None
    if not r or not r.get("configured"):
        return None
    if r["provider"] == "muse_bridge":
        return LLMConfig(
            provider="muse_bridge", base_url=r["base_url"],
            api_key=r["api_key"],
            model=r["model"], timeout_s=_env_float("LLM_TIMEOUT_S", 30.0),
            max_retries=_env_int("LLM_MAX_RETRIES", 2),
            max_cost_cny=_env_float("LLM_MAX_COST_CNY", 1.0),
            max_tool_rounds=_env_int("LLM_MAX_TOOL_ROUNDS", 4),
            rpm=_env_int("LLM_RPM", 60),
            usd_cny_rate=_env_float("LLM_USD_CNY_RATE", 7.2),
            price_in_per_1k=0.0, price_out_per_1k=0.0,
            litellm_model=r["litellm_model"], fallbacks=[])
    return LLMConfig(
        provider=r["provider"], base_url=r["base_url"], api_key=r["api_key"],
        model=r["model"], timeout_s=_env_float("LLM_TIMEOUT_S", 30.0),
        max_retries=_env_int("LLM_MAX_RETRIES", 2),
        max_cost_cny=_env_float("LLM_MAX_COST_CNY", 1.0),
        max_tool_rounds=_env_int("LLM_MAX_TOOL_ROUNDS", 4),
        rpm=_env_int("LLM_RPM", 60),
        usd_cny_rate=_env_float("LLM_USD_CNY_RATE", 7.2),
        price_in_per_1k=_env_float("LLM_PRICE_IN_PER_1K", 0.001),
        price_out_per_1k=_env_float("LLM_PRICE_OUT_PER_1K", 0.002),
        litellm_model=r["litellm_model"], fallbacks=[])


def llm_config(scene: str = None) -> LLMConfig:
    # deep2-models：scene 非空时先查场景路由（模型配置页保存），
    # 命中且已配置则按场景取模型；否则回退下方既有 env 解析链。
    if scene:
        scene_cfg = _scene_llm_config(scene)
        if scene_cfg is not None:
            return scene_cfg
    timeout_s = _env_float("LLM_TIMEOUT_S", 30.0)
    max_retries = _env_int("LLM_MAX_RETRIES", 2)
    max_cost = _env_float("LLM_MAX_COST_CNY", 1.0)
    max_rounds = _env_int("LLM_MAX_TOOL_ROUNDS", 4)
    rpm = _env_int("LLM_RPM", 60)
    rate = _env_float("LLM_USD_CNY_RATE", 7.2)

    configured = [(p, _provider_entry(p)) for p in _PROVIDER_ORDER]
    configured = [(p, e) for p, e in configured if e]
    if not configured:
        return LLMConfig(timeout_s=timeout_s, max_retries=max_retries,
                         max_cost_cny=max_cost, max_tool_rounds=max_rounds,
                         rpm=rpm, usd_cny_rate=rate, fallbacks=[])

    def build_entry(provider, entry):
        d = _PROVIDER_DEFAULTS[provider]
        model = entry["model"] or d["model"]
        return {"provider": provider,
                "base_url": (entry["base_url"] or d["base_url"]).rstrip("/"),
                "api_key": entry["api_key"], "model": model,
                "litellm_model": _litellm_model(provider, model)}

    built = [build_entry(p, e) for p, e in configured]
    primary = built[0]
    d = _PROVIDER_DEFAULTS[primary["provider"]]
    return LLMConfig(
        provider=primary["provider"], base_url=primary["base_url"],
        api_key=primary["api_key"], model=primary["model"],
        timeout_s=timeout_s, max_retries=max_retries, max_cost_cny=max_cost,
        max_tool_rounds=max_rounds, rpm=rpm, usd_cny_rate=rate,
        price_in_per_1k=_env_float("LLM_PRICE_IN_PER_1K", d["price_in_per_1k"]),
        price_out_per_1k=_env_float("LLM_PRICE_OUT_PER_1K", d["price_out_per_1k"]),
        litellm_model=primary["litellm_model"],
        fallbacks=[{"provider": b["provider"], "litellm_model": b["litellm_model"],
                    "api_key": b["api_key"], "api_base": b["base_url"]}
                   for b in built[1:]],
    )


def _gateway_name() -> str:
    import importlib.util
    return "litellm" if importlib.util.find_spec("litellm") else "httpx（未安装 litellm，直连回退）"


def llm_status() -> dict:
    """LLM 模式明示（API/界面共用）：不暴露密钥，只给模式与缺口。"""
    cfg = llm_config()
    if cfg.enabled and cfg.provider == "muse_bridge":
        try:
            from .agents.muse_bridge import source_status
            bridge_source = source_status()
        except Exception:
            bridge_source = {"configured": bool(cfg.api_key),
                             "healthy": False, "base_url": cfg.base_url,
                             "error": "源头状态探活失败"}
        if bridge_source.get("healthy"):
            fallback_note = "源头健康，经 HTTP 源头作答"
        elif bridge_queue_fallback_allowed():
            fallback_note = "桥接源头不可达，调用自动回退本地文件队列"
        else:
            fallback_note = ("桥接源头不可达，已回退规则模式"
                             "（分析以规则执行器运行并明示降级）")
        return {"enabled": True, "mode": "llm",
                "mode_label": "Muse 桥接（源头服务）",
                "provider": cfg.provider, "model": cfg.model,
                "base_url": cfg.base_url,
                "max_cost_cny_per_run": cfg.max_cost_cny,
                "timeout_s": cfg.timeout_s, "max_retries": cfg.max_retries,
                "gateway": "muse-bridge-source（HTTP 源头）",
                "litellm_model": cfg.litellm_model,
                "fallbacks": [f["provider"] for f in (cfg.fallbacks or [])],
                "rpm": cfg.rpm,
                "bridge_source": bridge_source,
                "fallback_notice": fallback_note,
                "note": "由所有者本人的 Muse 个人 Agent 经桥接源头服务"
                        "（OpenAI 兼容）作答；" + fallback_note + "；"
                        "成本记 0；仅限所有者本人触发，"
                        "他人请配置 DeepSeek/百炼等 API key；"
                        "配真实 key 后自动切换为实时 LLM"}
    if cfg.enabled and cfg.provider == "qoder":
        return {"enabled": True, "mode": "llm",
                "mode_label": "Qoder CLI（官方无头模式）",
                "provider": cfg.provider, "model": cfg.model,
                "base_url": cfg.base_url,
                "max_cost_cny_per_run": cfg.max_cost_cny,
                "timeout_s": cfg.timeout_s, "max_retries": cfg.max_retries,
                "gateway": "qodercli（官方 CLI 无头模式）",
                "litellm_model": cfg.litellm_model,
                "fallbacks": [f["provider"] for f in (cfg.fallbacks or [])],
                "rpm": cfg.rpm,
                "note": "经官方 qodercli -p 无头模式作答（PAT 或显式启用的本机登录）；"
                        "工具调用走提示词 JSON 协议，解析失败按纯文本降级；"
                        "按 credits 计费（台账记 credits，token 不回传）；"
                        "数值结论由确定性服务计算"}
    if cfg.enabled:
        return {"enabled": True, "mode": "llm", "mode_label": "LLM 模式",
                "provider": cfg.provider, "model": cfg.model,
                "base_url": cfg.base_url,
                "max_cost_cny_per_run": cfg.max_cost_cny,
                "timeout_s": cfg.timeout_s, "max_retries": cfg.max_retries,
                "gateway": _gateway_name(), "litellm_model": cfg.litellm_model,
                "fallbacks": [f["provider"] for f in (cfg.fallbacks or [])],
                "rpm": cfg.rpm,
                "note": "LLM 主导推理与工具取证；数值结论由确定性服务计算"}
    return {"enabled": False, "mode": "rule", "mode_label": "规则模式（未配置 LLM）",
            "provider": None, "model": None, "base_url": None,
            "max_cost_cny_per_run": cfg.max_cost_cny,
            "timeout_s": cfg.timeout_s, "max_retries": cfg.max_retries,
            "missing": ["DEEPSEEK_API_KEY / DASHSCOPE_API_KEY / OPENAI_API_KEY / "
                        "LLM_API_KEY+LLM_BASE_URL / OLLAMA_MODEL 任一"],
            "note": "未配置 LLM：专家结论由规则引擎产出，上架物料生成需配置 LLM 后可用"}

def has_openai_key() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))

def engine_mode() -> str:
    return "llm" if llm_config().enabled else "rules"

def executor_name() -> str:
    return "llm" if llm_config().enabled else "rule"

VERSION = "0.2.0"
