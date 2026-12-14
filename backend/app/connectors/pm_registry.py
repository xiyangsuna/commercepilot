"""PM 平台注册表（deep2-pm）：14 家适配器统一枚举。"""
from .pm_domestic import DOMESTIC_ADAPTERS
from .pm_global import GLOBAL_ADAPTERS

_ADAPTER_CLASSES = DOMESTIC_ADAPTERS + GLOBAL_ADAPTERS
_instances: dict = {}
_http_override = None


def set_pm_http_client(client) -> None:
    global _http_override
    _http_override = client
    _instances.clear()
    from .pm_base import set_pm_http_client as _set
    _set(client)


def reset_pm_registry() -> None:
    _instances.clear()


def get_pm_adapter(platform: str):
    if platform not in _instances:
        for cls in _ADAPTER_CLASSES:
            if cls.id == platform:
                _instances[platform] = cls(http_client=_http_override)
                break
        else:
            raise KeyError(f"未知 PM 平台: {platform}")
    return _instances[platform]


def all_pm_adapters() -> list:
    return [get_pm_adapter(cls.id) for cls in _ADAPTER_CLASSES]


def pm_platform_catalog() -> list:
    out = []
    for a in all_pm_adapters():
        out.append({
            "id": a.id, "label": a.label, "sync_mode": a.sync_mode,
            "default_base_url": a.default_base_url, "docs_url": a.docs_url,
            "borrow": a.borrow,
            "config_fields": [f.to_dict() for f in a.config_fields],
        })
    return out
