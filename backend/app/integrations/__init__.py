# 存量系统集成层（FDE 交付）：ERP/CRM webhook 对接示例。
# 路由由协调者在 app.main 中 include_router 接线（本模块不改 main.py）。
from .erp_webhook import router, push_conclusion

__all__ = ["router", "push_conclusion"]
