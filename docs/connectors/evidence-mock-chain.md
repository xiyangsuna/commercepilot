# Mock 全链路证据：报告→卡片→回调→状态变更

运行结果：全部通过；mock 共接收 12 条消息；审批单 APR-f2ce2cd576；工单 TKT-98291eb8。

| 时间(UTC) | 步骤 | 结果 |
|---|---|---|
| 2026-12-13T10:36:09.580010+00:00 | 连接器状态枚举 | 通过：已配置 ['dingtalk', 'feishu', 'wecom', 'generic_webhook']（目标为本地 mock，非真实租户） |
| 2026-12-13T10:36:09.619474+00:00 | 分析报告推送 | 通过：sent_to=['dingtalk', 'feishu', 'wecom', 'generic_webhook']（四平台卡片已发） |
| 2026-12-13T10:36:09.626571+00:00 | 客服工单创建 | 通过：TKT-98291eb8 status=pending_approval category=order_status |
| 2026-12-13T10:36:09.652919+00:00 | 审批卡片发送 | 通过：APR-f2ce2cd576 sent_to=['dingtalk', 'feishu', 'wecom', 'generic_webhook'] errors={} |
| 2026-12-13T10:36:09.652945+00:00 | mock 接收核查 | 通过：共收到 8 条，平台 ['dingtalk', 'feishu', 'generic_webhook', 'wecom'] |
| 2026-12-13T10:36:09.657376+00:00 | 飞书回调批准 | 通过：handled=True outcome={'ticket_id': 'TKT-98291eb8', 'status': 'approved'} |
| 2026-12-13T10:36:09.658266+00:00 | 工单状态变更 | 通过：TKT-98291eb8 status=approved approved_by=ou_demo_approver |
| 2026-12-13T10:36:09.658535+00:00 | 重复决策拦截 | 通过：已拦截：conflict: 审批单已决策（approved），不可重复决策 |
| 2026-12-13T10:36:09.673981+00:00 | 热点日报推送 | 通过：sent_to=['dingtalk', 'feishu', 'wecom', 'generic_webhook'] |

说明：本证据由本地 mock 接收端产生（目标标注为 mock），证明卡片构造、签名、回调解析与状态机全链路可运行；真实租户连通需用户自己的群机器人 webhook，见接入文档。
