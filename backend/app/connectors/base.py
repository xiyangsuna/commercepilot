"""国内平台连接器抽象（模块 E）。

统一接口：notify（通知）/ approve（审批卡片）/ query（查询）。
平台差异（签名、卡片格式、回调形状）收敛在各适配器内，上层只面对
NotifyMessage / ApprovalRequest / ApprovalDecision / QueryResult。

状态语义（诚实标注）：
- needs_config：env 未填 webhook/密钥，未连接；
- configured：env 已填，尚未实测连通；
- connected：最近一次发送成功（目标可能是 mock 或真实租户，结果里标注）；
- error：最近一次发送失败，记录原因。

密钥只从 env 读取，绝不出现在返回值、日志与文档中。
"""
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

STATUS_NEEDS_CONFIG = "needs_config"
STATUS_CONFIGURED = "configured"
STATUS_CONNECTED = "connected"
STATUS_ERROR = "error"
STATUS_NEEDS_KEY = "needs_key"
STATUS_CONFIGURED_UNVERIFIED = "configured_unverified"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConnectorError(Exception):
    """连接器发送/回调处理失败（平台错误、契约错误、验签失败等）。"""


class ConnectorNotConfigured(ConnectorError):
    def __init__(self, connector_id: str, missing_env: list):
        super().__init__(f"连接器 {connector_id} 未配置，缺失 env: {', '.join(missing_env)}")
        self.connector_id = connector_id
        self.missing_env = missing_env


@dataclass
class NotifyMessage:
    title: str
    body: str = ""                      # Markdown 正文
    link_url: str = ""                  # 可选详情链接
    fields: list = field(default_factory=list)  # [(label, value)] 键值行
    kind: str = "notice"                # notice | analysis_report | hotspot_daily | test


@dataclass
class ApprovalRequest:
    id: str
    kind: str                           # support_ticket | pipeline_gate | custom
    ref_id: str                         # 工单 id / pipeline id
    title: str
    summary: str
    detail: str = ""
    gate: str = ""                      # pipeline 审批门名（kind=pipeline_gate 时）
    status: str = "pending"             # pending | approved | rejected | expired
    created_at: str = ""
    decided_by: Optional[str] = None
    decided_at: Optional[str] = None
    via: Optional[str] = None           # 决策通道：feishu_card / dingtalk_url / ...
    platform: Optional[str] = None
    reason: Optional[str] = None
    sent_to: list = field(default_factory=list)  # 已成功发出卡片的平台
    send_errors: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "ref_id": self.ref_id,
            "title": self.title, "summary": self.summary, "detail": self.detail,
            "gate": self.gate, "status": self.status,
            "created_at": self.created_at, "decided_by": self.decided_by,
            "decided_at": self.decided_at, "via": self.via,
            "platform": self.platform, "reason": self.reason,
            "sent_to": list(self.sent_to), "send_errors": dict(self.send_errors),
        }


@dataclass
class ApprovalDecision:
    approval_id: str
    decision: str                       # approve | reject
    approver: str = "unknown"
    via: str = ""
    reason: str = ""
    raw: Any = None


@dataclass
class SendResult:
    ok: bool
    connector: str
    status: str                         # connected | error | needs_config
    detail: str = ""
    platform_code: Any = None           # 平台 errcode/状态码
    attempts: int = 0
    target: str = ""                    # mock | tenant（目标性质，诚实标注）

    def to_dict(self) -> dict:
        return {"ok": self.ok, "connector": self.connector, "status": self.status,
                "detail": self.detail, "platform_code": self.platform_code,
                "attempts": self.attempts, "target": self.target}


@dataclass
class QueryResult:
    ok: bool
    connector: str
    status: str
    data: Any = None
    detail: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "connector": self.connector, "status": self.status,
                "data": self.data, "detail": self.detail}


def env(name: str) -> str:
    return os.environ.get(name, "").strip()


def target_kind(url: str) -> str:
    """标注发送目标性质：本地/mock 接收端 vs 真实租户 webhook。"""
    u = (url or "").lower()
    if any(h in u for h in ("localhost", "127.0.0.1", "mock", "testserver")):
        return "mock"
    return "tenant"


class Connector:
    """连接器基类：子类实现 build/send/parse 平台细节。"""

    id: str = ""
    platform_label: str = ""
    required_env: tuple = ()            # 必填 env（webhook）
    optional_env: tuple = ()            # 可选 env（签名密钥等）
    supports_approval_card: bool = False
    supports_callback: bool = False

    def __init__(self, http_client=None, config: dict = None):
        # http_client 可注入（测试用 MockTransport/ASGITransport）
        # config：连接器配置中心注入的配置（键为 env 名，优先于环境变量；
        # deep2-notify 最小扩展，默认 None 时行为与纯 env 完全一致）
        self._http_client = http_client
        self._config = dict(config or {})
        self.last_result: Optional[SendResult] = None

    def apply_config(self, config: dict = None) -> None:
        """注入配置中心配置（键为 env 名）；None/空表示回退纯 env。"""
        self._config = dict(config or {})

    def cfg(self, name: str) -> str:
        """配置读取：配置中心注入值优先，其次环境变量。"""
        v = self._config.get(name)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
        return env(name)

    # ---- 配置与状态 ----
    def missing_env(self) -> list:
        return [e for e in self.required_env if not self.cfg(e)]

    def is_configured(self) -> bool:
        return not self.missing_env()

    def status(self) -> dict:
        missing = self.missing_env()
        if missing:
            st = STATUS_NEEDS_CONFIG
        elif self.last_result is not None:
            st = STATUS_CONNECTED if self.last_result.ok else STATUS_ERROR
        else:
            st = STATUS_CONFIGURED
        return {
            "id": self.id,
            "platform": self.platform_label,
            "status": st,
            "configured": not missing,
            "missing_env": missing,
            "optional_env_set": {e: bool(self.cfg(e)) for e in self.optional_env},
            "supports_approval_card": self.supports_approval_card,
            "supports_callback": self.supports_callback,
            "last_result": self.last_result.to_dict() if self.last_result else None,
        }

    def require_configured(self) -> None:
        missing = self.missing_env()
        if missing:
            raise ConnectorNotConfigured(self.id, missing)

    # ---- 子类实现 ----
    def notify(self, msg: NotifyMessage) -> SendResult:
        raise NotImplementedError

    def send_approval_card(self, req: ApprovalRequest, approve_url: str = "",
                           reject_url: str = "") -> SendResult:
        raise NotImplementedError

    def parse_callback(self, headers: dict, body: Any) -> Optional[ApprovalDecision]:
        """解析平台回调为审批决策；非决策类回调（挑战/心跳）返回 None。"""
        raise NotImplementedError

    def query(self, **kwargs) -> QueryResult:
        return QueryResult(ok=False, connector=self.id, status=self.status()["status"],
                           detail=f"{self.platform_label} 连接器不支持 query（仅通知/审批）")

    # ---- 共用 ----
    def _record(self, result: SendResult) -> SendResult:
        self.last_result = result
        return result

    def _not_configured_result(self) -> SendResult:
        return self._record(SendResult(
            ok=False, connector=self.id, status=STATUS_NEEDS_CONFIG,
            detail=f"未配置，缺失 env: {', '.join(self.missing_env())}"))
