"""连接器注册表：env 门控实例化 + 状态枚举。

实例按进程缓存（保留 last_result 健康状态）；测试可 reset_registry()
并注入 http_client（MockTransport/ASGITransport）做离线验证。
"""
from typing import Optional

from .base import Connector
from .dingtalk import DingTalkConnector
from .feishu import FeishuConnector
from .generic_webhook import GenericWebhookConnector
from .wecom import WeComConnector

_CONNECTOR_CLASSES = (DingTalkConnector, FeishuConnector, WeComConnector,
                      GenericWebhookConnector)
_instances: dict = {}
_http_client_override = None


def set_http_client(client) -> None:
    """测试注入：之后新建的连接器实例共用此 httpx client。"""
    global _http_client_override
    _http_client_override = client


def reset_registry() -> None:
    _instances.clear()


def get_connector(connector_id: str, config: dict = None) -> Connector:
    if connector_id not in _instances:
        for cls in _CONNECTOR_CLASSES:
            if cls.id == connector_id:
                _instances[connector_id] = cls(http_client=_http_client_override)
                break
        else:
            raise KeyError(f"未知连接器: {connector_id}")
    if config is not None:
        # deep2-notify：连接器配置中心注入（键为 env 名，优先于环境变量）
        _instances[connector_id].apply_config(config)
    return _instances[connector_id]


def all_connectors() -> list:
    return [get_connector(cls.id) for cls in _CONNECTOR_CLASSES]


def configured_connectors() -> list:
    return [c for c in all_connectors() if c.is_configured()]


def list_connector_status() -> dict:
    items = [c.status() for c in all_connectors()]
    return {
        "connectors": items,
        "configured_count": sum(1 for i in items if i["configured"]),
        "total": len(items),
    }
