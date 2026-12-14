"""连接器平面统一接口（deep2-notify，M 线定版）。

全项目连接器平面（Q 线 IM 频道层、P 线集成管理按此对接）：
每个外部平台一个适配器（官方 SDK/MCP 优先、薄封装），统一接口：

    class PlatformConnector:
        platform_id: str
        label: str
        def config_fields(self) -> list[ConfigField]      # 配置中心表单定义
        def capabilities(self) -> dict                    # 能力声明
        def connect_test(self, cfg: dict) -> dict         # 一键连接测试
        def send_message(self, cfg: dict, msg: OutboundMessage) -> dict
        def create_task(self, cfg: dict, task: TaskRequest) -> dict
        def sync_status(self, cfg: dict) -> dict
        def handle_callback(self, cfg: dict, headers: dict, raw_body: bytes) -> InboundEvent

约定：
- cfg 为配置中心解析后的配置 dict（键为各平台配置字段名，如
  SLACK_WEBHOOK_URL）；适配器不直接读 env，env 回退在配置中心解析层完成。
- 所有发送类方法返回统一结果 dict：
  {ok, status, detail_zh, category_zh, retryable, platform_code,
   attempts, target, platform_ref}
  status ∈ connected | error | needs_config | disabled；
  detail_zh 为可直接展示的中文原因，密钥永不出现在结果中。
- create_task 语义：在平台侧创建一个待处理任务（审批卡片/任务卡）；
  返回 {ok, ..., approval_mode: "callback"|"link", platform_ref}。
  平台不支持回调时 approval_mode=link（签名 URL 跳站内审批，明示）。
- handle_callback 返回 InboundEvent（归一化入站事件），由事件总线
  （notify_dispatch）路由到站内状态机；验签失败抛 ConnectorError。
  平台挑战类请求（PING/地址校验/challenge）以 event_type="challenge"
  返回，response 字段携带应答体。
- 事件总线事件类型：hotspot_daily（日报就绪）/ alert（告警）/
  analysis_report / approval_request（待审批）/ task_done（任务完成）/ test。
"""
import hashlib
import hmac
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .base import ConnectorError, target_kind

EVENT_KINDS = ("hotspot_daily", "alert", "analysis_report",
               "approval_request", "task_done", "test")
EVENT_LABELS = {
    "hotspot_daily": "热点日报",
    "alert": "告警",
    "analysis_report": "分析报告",
    "approval_request": "待审批",
    "task_done": "任务完成",
    "test": "连接测试",
}

# 中文错误分类（运行记录展示口径）
CAT_NOT_CONFIGURED = "未配置"
CAT_DISABLED = "已停用"
CAT_AUTH = "密钥或签名无效"
CAT_NETWORK = "网络不通"
CAT_RATE_LIMIT = "平台限流"
CAT_PLATFORM_ERROR = "平台服务端错误"
CAT_BAD_REQUEST = "请求格式或目标有误"
CAT_TEMPLATE = "模板或权限未就绪"
CAT_UNKNOWN = "未知错误"


@dataclass
class ConfigField:
    key: str                    # 配置键（同时作为 env 回退名）
    label: str                  # 中文标签
    required: bool = False
    secret: bool = False        # 密钥类：加密存储、脱敏展示
    help: str = ""              # 获取方式说明
    placeholder: str = ""
    input_type: str = "text"    # text | password | textarea | select
    options: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"key": self.key, "label": self.label,
                "required": self.required, "secret": self.secret,
                "help": self.help, "placeholder": self.placeholder,
                "input_type": self.input_type, "options": list(self.options)}


@dataclass
class OutboundMessage:
    title: str
    body: str = ""                       # Markdown 正文
    fields: list = field(default_factory=list)   # [(label, value)]
    link_url: str = ""
    kind: str = "notice"                 # 事件类型或 notice
    severity: str = "info"               # info | warning | critical


@dataclass
class TaskRequest:
    task_id: str                         # 站内任务/审批单号
    kind: str                            # approval | custom
    title: str
    summary: str
    detail: str = ""
    approve_url: str = ""                # 签名 URL（link 模式）
    reject_url: str = ""
    ref_id: str = ""


@dataclass
class InboundEvent:
    event_type: str          # approval_decision | task_status | challenge | ignored
    platform: str
    task_id: str = ""
    decision: str = ""       # approve | reject（approval_decision 时）
    actor: str = ""
    detail: str = ""
    response: Any = None     # challenge 应答体（dict 或 str）
    response_status: int = 200
    raw_summary: str = ""    # 脱敏摘要（不存原始体/密钥）

    def to_dict(self) -> dict:
        return {"event_type": self.event_type, "platform": self.platform,
                "task_id": self.task_id, "decision": self.decision,
                "actor": self.actor, "detail": self.detail,
                "response_status": self.response_status}


def result_ok(platform: str, detail: str = "发送成功", platform_code: Any = None,
              attempts: int = 1, target: str = "", platform_ref: str = "",
              **extra) -> dict:
    r = {"ok": True, "platform": platform, "status": "connected",
         "detail_zh": detail, "category_zh": "", "retryable": False,
         "platform_code": platform_code, "attempts": attempts,
         "target": target, "platform_ref": platform_ref}
    r.update(extra)
    return r


def result_fail(platform: str, detail: str, category: str = CAT_UNKNOWN,
                retryable: bool = False, platform_code: Any = None,
                attempts: int = 1, target: str = "",
                status: str = "error", **extra) -> dict:
    r = {"ok": False, "platform": platform, "status": status,
         "detail_zh": detail, "category_zh": category,
         "retryable": retryable, "platform_code": platform_code,
         "attempts": attempts, "target": target, "platform_ref": ""}
    r.update(extra)
    return r


def classify_http(status_code: Optional[int], error: str = "",
                  body_text: str = "") -> tuple:
    """HTTP 层失败 → (中文分类, 是否可重试, 中文恢复动作)。"""
    text = f"{error} {body_text}".lower()
    if status_code is None:
        return CAT_NETWORK, True, "检查网络与平台地址后重试"
    if status_code in (401, 403) or "invalid_auth" in text or "unauthorized" in text:
        return CAT_AUTH, False, "检查密钥/令牌是否正确且未过期"
    if status_code == 429 or "rate" in text and "limit" in text:
        return CAT_RATE_LIMIT, True, "平台限流，稍后自动重试"
    if status_code == 404:
        return CAT_BAD_REQUEST, False, "目标地址或频道不存在，请核对配置"
    if 400 <= status_code < 500:
        return CAT_BAD_REQUEST, False, "请求被平台拒绝，请核对配置与内容格式"
    if status_code >= 500:
        return CAT_PLATFORM_ERROR, True, "平台暂时不可用，稍后自动重试"
    return CAT_UNKNOWN, True, "稍后自动重试"


def missing_required(fields: list, cfg: dict) -> list:
    return [f.key for f in fields
            if f.required and not str((cfg or {}).get(f.key) or "").strip()]


def not_configured(platform: str, missing: list) -> dict:
    return result_fail(
        platform, f"未配置，缺少：{'、'.join(missing)}",
        category=CAT_NOT_CONFIGURED, retryable=False, status="needs_config",
        attempts=0, missing=missing)


def hmac_sha256_hex(secret: str, msg: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_hmac_sha256(secret: str, msg: bytes, signature_hex: str) -> bool:
    return hmac.compare_digest(hmac_sha256_hex(secret, msg),
                               (signature_hex or "").strip().lower())


def now_s() -> int:
    return int(time.time())


class PlatformConnector:
    """平台适配器基类。子类实现平台细节，接口签名见模块 docstring。"""

    platform_id: str = ""
    label: str = ""
    group: str = "国际"          # 国内 | 国际 | 通用
    borrow: dict = {}            # 借用决策（adopted/license/integration/notes）

    def __init__(self, http_client=None):
        # http_client 可注入（测试用 httpx MockTransport）；SDK 型适配器
        # 优先把注入 client 传给 SDK（如 pywa session），无注入时 SDK 自建。
        self._http_client = http_client
        self.last_result: Optional[dict] = None

    # ---- 元信息 ----
    def config_fields(self) -> list:
        return []

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": False,
                "approval_mode": "link", "approval_callback": False,
                "create_task": True, "rate_limit_note": ""}

    def callback_path(self) -> str:
        return f"/api/notify/callback/{self.platform_id}"

    def missing(self, cfg: dict) -> list:
        return missing_required(self.config_fields(), cfg)

    def is_configured(self, cfg: dict) -> bool:
        return not self.missing(cfg)

    # ---- 统一接口（子类实现） ----
    def connect_test(self, cfg: dict) -> dict:
        msg = OutboundMessage(
            title="CommercePilot 连接器测试",
            body="这是一条连接器连通性测试消息。收到说明该平台配置正确。",
            kind="test")
        return self.send_message(cfg, msg)

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        raise NotImplementedError

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        raise NotImplementedError

    def sync_status(self, cfg: dict) -> dict:
        missing = self.missing(cfg)
        if missing:
            status = "needs_config"
        elif self.last_result is not None:
            status = "connected" if self.last_result.get("ok") else "error"
        else:
            status = "configured"
        return {"platform": self.platform_id, "label": self.label,
                "status": status, "configured": not missing,
                "missing": missing,
                "last_result": self.last_result}

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        return InboundEvent(event_type="ignored", platform=self.platform_id,
                            detail="该平台不支持入站回调")

    # ---- 共用 ----
    def _record(self, result: dict) -> dict:
        self.last_result = result
        return result

    def _guard(self, cfg: dict) -> Optional[dict]:
        missing = self.missing(cfg)
        if missing:
            return self._record(not_configured(self.platform_id, missing))
        return None

    def _target(self, url: str) -> str:
        return target_kind(url)


__all__ = [
    "EVENT_KINDS", "EVENT_LABELS", "ConfigField", "OutboundMessage",
    "TaskRequest", "InboundEvent", "PlatformConnector", "result_ok",
    "result_fail", "classify_http", "missing_required", "not_configured",
    "hmac_sha256_hex", "verify_hmac_sha256", "now_s", "ConnectorError",
    "CAT_NOT_CONFIGURED", "CAT_DISABLED", "CAT_AUTH", "CAT_NETWORK",
    "CAT_RATE_LIMIT", "CAT_PLATFORM_ERROR", "CAT_BAD_REQUEST",
    "CAT_TEMPLATE", "CAT_UNKNOWN",
]
