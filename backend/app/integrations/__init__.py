# 存量系统集成层（FDE 交付）：ERP/CRM webhook 对接示例。
# 路由由协调者在 app.main 中 include_router 接线（本模块不改 main.py）。
from .erp_webhook import router, push_conclusion
from .support_loop import router as support_loop_router
from .channel_adapter import (
    ChannelAdapter, ManualCopyChannelAdapter, SendResult,
    get_channel_adapter, list_channel_adapters, register_channel_adapter,
)

__all__ = ["router", "push_conclusion", "support_loop_router",
           "ChannelAdapter", "ManualCopyChannelAdapter", "SendResult",
           "get_channel_adapter", "list_channel_adapters",
           "register_channel_adapter"]
