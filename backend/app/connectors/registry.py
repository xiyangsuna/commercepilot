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
    """测试注入：之后新建的连接器实例共用此 httpx client。

    注入变更时清空实例缓存（与 notify_dispatch.set_http_client 一致），
    否则已缓存实例仍持有旧 client，注入不生效。
    """
    global _http_client_override
    _http_client_override = client
    _instances.clear()


def reset_registry() -> None:
    _instances.clear()


def _refresh_config(conn: Connector) -> None:
    """按当前生效配置（配置中心 > env）刷新实例配置。

    实例按进程缓存，若只在显式注入时 apply_config，配置中心删除/修改
    配置后 configured_connectors()/all_connectors() 仍会看到陈旧配置
    （周报推送、客服升级通知误判已配置）。每次取实例时重新解析，
    保证 needs_config 语义与当前配置一致。
    """
    try:
        from types import SimpleNamespace

        from . import notify_store

        fields = [SimpleNamespace(key=k)
                  for k in (*conn.required_env, *conn.optional_env)]
        cfg, _enabled, _sources = notify_store.resolve_config(conn.id, fields)
        conn.apply_config(cfg)
    except Exception:  # 配置解析失败时回退纯 env（apply_config 空即 env）
        conn.apply_config({})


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
    else:
        _refresh_config(_instances[connector_id])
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
