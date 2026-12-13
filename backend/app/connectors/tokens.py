"""签名 URL 审批 token（钉钉行动卡片按钮 / 企业微信链接按钮共用）。

钉钉自定义机器人行动卡片与企业微信群机器人都没有服务端按钮回调，
审批动作走签名 URL：{approval_id}.{action}.{exp}.{hmac}。
HMAC-SHA256，密钥 env CONNECTOR_APPROVAL_SECRET；未配置时 URL 审批
禁用（明示），飞书卡片回调不受影响。
"""
import hashlib
import hmac
import time

from .base import ConnectorError, env

DEFAULT_TTL_S = 24 * 3600


def approval_secret() -> str:
    return env("CONNECTOR_APPROVAL_SECRET")


def url_approval_enabled() -> bool:
    return bool(approval_secret())


def make_approval_token(approval_id: str, action: str, ttl_s: int = DEFAULT_TTL_S,
                        secret: str = None, now: int = None) -> str:
    if action not in ("approve", "reject"):
        raise ConnectorError(f"action 必须是 approve/reject，got {action}")
    secret = secret if secret is not None else approval_secret()
    if not secret:
        raise ConnectorError("未配置 CONNECTOR_APPROVAL_SECRET，URL 审批禁用")
    exp = int(now if now is not None else time.time()) + ttl_s
    msg = f"{approval_id}.{action}.{exp}"
    sig = hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{msg}.{sig}"


def verify_approval_token(token: str, secret: str = None, now: int = None) -> dict:
    """校验 token，返回 {approval_id, action}；失败抛 ConnectorError。"""
    secret = secret if secret is not None else approval_secret()
    if not secret:
        raise ConnectorError("未配置 CONNECTOR_APPROVAL_SECRET，URL 审批禁用")
    parts = (token or "").split(".")
    if len(parts) != 4:
        raise ConnectorError("审批 token 格式错误")
    approval_id, action, exp_s, sig = parts
    if action not in ("approve", "reject"):
        raise ConnectorError("审批 token action 非法")
    try:
        exp = int(exp_s)
    except ValueError:
        raise ConnectorError("审批 token 过期字段非法")
    msg = f"{approval_id}.{action}.{exp}"
    expected = hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(expected, sig):
        raise ConnectorError("审批 token 签名校验失败")
    if int(now if now is not None else time.time()) > exp:
        raise ConnectorError("审批 token 已过期")
    return {"approval_id": approval_id, "action": action}


def approval_url(base_url: str, approval_id: str, action: str) -> str:
    token = make_approval_token(approval_id, action)
    return f"{base_url.rstrip('/')}/api/connectors/approve/{token}"
