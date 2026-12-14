# 客服深化证据（模块 C）

生成时间：2026-12-13T13:30:02.051599+00:00（临时库，种子工单 + 导入样本；连接器未配置，升级推送如实 needs_config）

## 1. 种子 + 导入
- 种子工单：10 张（demo 10）
- 批量导入：成功 6 / 失败 0，类别 ['order_status', 'order_status', 'return', 'address_change', 'pre_sale', 'order_status']

## 2. 批量审批
- 批量批准 3 个 id（含 1 个不存在）：成功 2，失败 1（逐个结果见 evidence.json）

## 3. 相似复用
- 候选历史回复 2 条，阈值 0.35
- 推荐：[('TKT-f0bebda0', 0.4408)]
- 采用结果：工单 TKT-deda6a2d 复用 TKT-f0bebda0（相似度 0.4408），draft_source=reuse

## 4. 政策版本
- POL-RETURN-01 更新到 v2（admin）
- 新退货工单 policy_version=2，草稿：您好，符合退货条件（政策 POL-RETURN-01 v2：签收后 15 天内可申请无理由退货，退款原路返回）。请在订单页提交退货申请，寄回后我们将及时处理退款。
- 版本历史：[(2, 'admin'), (1, 'system_seed')]

## 5. 分类回填统计
- 改类：pre_sale → order_status；确认：return
- 准确率 0.5（1/2），混淆对 [{'original': 'pre_sale', 'corrected': 'order_status', 'count': 1}]

## 6. SLA 升级
- 回填工单 TKT-3185591d（3 小时前）；扫描超时 6 张，新升级 6 张
- 该工单事件：[(2, 180.0)]
- 连接器推送：any_sent=False，summary_status=needs_config
- 重复扫描新事件：0（去重生效）
