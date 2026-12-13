"""全链路演示：分析报告→卡片→mock 接收→审批回调→工单状态变更。

以 httpx ASGITransport 把连接器指向本地 mock 接收端（不出网），
逐步记录证据日志（每步时间/动作/结果），供 docs/connectors/
evidence-mock-chain.md 回填与测试断言。真实租户接入后同一链路
只需把 env webhook 换成真实群机器人地址。
"""
import os

import httpx

from . import approvals, service
from .base import now_iso
from .mock_receiver import create_mock_app, received, reset_received
from .registry import reset_registry, set_http_client

_MOCK_ENVS = {
    "DINGTALK_WEBHOOK_URL": "http://mock.local/mock/dingtalk?access_token=MOCKTOKEN",
    "DINGTALK_SECRET": "MOCK_DINGTALK_SECRET",
    "FEISHU_WEBHOOK_URL": "http://mock.local/mock/feishu",
    "FEISHU_SECRET": "MOCK_FEISHU_SECRET",
    "FEISHU_VERIFICATION_TOKEN": "MOCK_VERIFY_TOKEN",
    "WECOM_WEBHOOK_URL": "http://mock.local/mock/wecom?key=MOCKKEY",
    "GENERIC_WEBHOOK_URL": "http://mock.local/mock/webhook",
    "GENERIC_WEBHOOK_SECRET": "MOCK_GENERIC_SECRET",
    "CONNECTOR_APPROVAL_SECRET": "MOCK_APPROVAL_SECRET",
    "CONNECTORS_NOTIFY_DIRECT": "1",
}


def run_full_chain_demo(ticket_text: str = "包裹到哪了，物流三天没更新") -> dict:
    """跑通全链路并返回证据日志（调用方需已 init_db；env 会被临时覆盖后恢复）。"""
    steps = []

    def log(action: str, detail: str, ok: bool = True):
        steps.append({"at": now_iso(), "action": action, "detail": detail, "ok": ok})

    saved_env = {k: os.environ.get(k) for k in _MOCK_ENVS}
    os.environ.update(_MOCK_ENVS)
    reset_received()
    reset_registry()
    approvals.reset_approvals()
    # 同步桥接：Starlette TestClient 以路径路由 ASGI 应用（host 不敏感）
    from fastapi.testclient import TestClient
    client = TestClient(create_mock_app(), raise_server_exceptions=False)
    set_http_client(client)
    try:
        # 1) 连接器状态
        status = service.connector_status()
        configured = [c["id"] for c in status["connectors"] if c["configured"]]
        log("连接器状态枚举", f"已配置 {configured}（目标为本地 mock，非真实租户）")

        # 2) 深度分析报告推送
        report = {"question": "宠物智能喂食器现在入场晚不晚",
                  "conclusion": "结论：有条件入场（Go）。价格带 199-299 元竞争密度中等，"
                                "自动喂食器五维评分第一；建议以差异化静音款切入。",
                  "confidence": 0.719, "evidence": ["ev-1", "ev-2", "ev-3"],
                  "run_id": "demo-analysis-1"}
        push = service.push_analysis_report(report)
        log("分析报告推送", f"sent_to={push['sent_to']}（四平台卡片已发）",
            ok=push["any_sent"])

        # 3) 客服工单 + 审批卡片
        from ..services.support import make_ticket
        ticket = make_ticket(ticket_text)
        log("客服工单创建", f"{ticket['id']} status={ticket['status']} "
                            f"category={ticket['category']}")
        approval = service.request_support_approval(
            ticket, callback_base_url="http://localhost:8000")
        apr = approval["approval"]
        log("审批卡片发送", f"{apr['id']} sent_to={apr['sent_to']} "
                            f"errors={apr['send_errors']}",
            ok=bool(apr["sent_to"]))

        # 4) mock 接收核查
        got = received()
        platforms = sorted({g["platform"] for g in got})
        log("mock 接收核查", f"共收到 {len(got)} 条，平台 {platforms}",
            ok=len(got) >= 8)

        # 5) 飞书卡片回调批准
        feishu_callback = {
            "header": {"event_type": "card.action.trigger",
                       "token": "MOCK_VERIFY_TOKEN"},
            "event": {"operator": {"open_id": "ou_demo_approver"},
                      "action": {"value": {"approval_id": apr["id"],
                                           "action": "approve"}}},
        }
        cb = service.handle_callback("feishu", {}, feishu_callback)
        log("飞书回调批准", f"handled={cb['handled']} outcome={cb.get('outcome')}",
            ok=cb["handled"])

        # 6) 工单状态变更核查
        from .. import db
        after = db.get_ticket(ticket["id"])
        log("工单状态变更", f"{ticket['id']} status={after['status']} "
                            f"approved_by={after['approved_by']}",
            ok=after["status"] == "pending_send")

        # 7) 重复决策冲突
        try:
            service.handle_callback("feishu", {}, feishu_callback)
            log("重复决策拦截", "未拦截（异常）", ok=False)
        except Exception as e:
            log("重复决策拦截", f"已拦截：{e}", ok=True)

        # 8) 热点日报推送
        daily = service.push_hotspot_daily({
            "date": "2026-12-13",
            "hotspots": [{"title": "宠物智能喂食器", "heat": 92},
                         {"title": "车载香氛", "heat": 85},
                         {"title": "露营收纳箱", "heat": 78}]})
        log("热点日报推送", f"sent_to={daily['sent_to']}", ok=daily["any_sent"])

        ok_all = all(s["ok"] for s in steps)
        return {"ok": ok_all, "steps": steps,
                "approval_id": apr["id"], "ticket_id": ticket["id"],
                "received_count": len(received())}
    finally:
        set_http_client(None)
        reset_registry()
        client.close()
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def render_evidence_markdown(result: dict) -> str:
    lines = ["# Mock 全链路证据：报告→卡片→回调→状态变更", "",
             f"运行结果：{'全部通过' if result['ok'] else '存在失败步'}；"
             f"mock 共接收 {result['received_count']} 条消息；"
             f"审批单 {result['approval_id']}；工单 {result['ticket_id']}。",
             "", "| 时间(UTC) | 步骤 | 结果 |", "|---|---|---|"]
    for s in result["steps"]:
        mark = "通过" if s["ok"] else "失败"
        detail = s["detail"].replace("|", "\\|")
        lines.append(f"| {s['at']} | {s['action']} | {mark}：{detail} |")
    lines += ["", "说明：本证据由本地 mock 接收端产生（目标标注为 mock），"
              "证明卡片构造、签名、回调解析与状态机全链路可运行；"
              "真实租户连通需用户自己的群机器人 webhook，见接入文档。"]
    return "\n".join(lines) + "\n"
