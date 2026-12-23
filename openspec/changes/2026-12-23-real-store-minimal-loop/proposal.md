# Change: 真实店铺最小闭环 — 系统侧最小增量（链路 A）

## Why
方案 docs/plan-real-store-minimal-loop-2026-12-23.md（sang 2026-12-23
「去做吧」批准排序：真实闭环第一）。工程证据强但无真实业务样本；
本批只补闭环必需薄层：真实店铺任务锁定逐项审批、草稿/使用登记、
修改率/耗时/成本量测、发布前快照、D+7/D+14 回填入口。阈值用方案
默认值标注默认·待确认（草稿≥20、使用≥10、14天、直接+小改≥70%、
中位≤12 credits/任务、批次上限300、严重逃逸=0停批）。

## What Changes
- approval_mode：真实店铺 run 系统层锁定 per_item，session/off 不生效，
  auto_approve 对锁定 run 恒 False（审计照常）。
- 新增 real_store_loop：草稿任务登记（面/类型/基线快照/草稿/敏感词
  词检/脱敏）、逐项审批（final 文本、diff 字符占比分级+人工标记
  双口径、审阅耗时、自写基线预登记、credits）、使用登记（时间+落点）、
  结果回填（D+7/D+14 outcome）、看板聚合（样本/使用/修改率分面/
  节省时间中位/成本中位P90批次总量/阈值对照默认·待确认）。
- 安全：只写内部表；不写链动小铺外部状态、不代操作、不索取店铺
  密码/cookie；调价退款只建议（草稿类型标注）；买家信息脱敏函数
  （订单号/账号/邮箱截断哈希）入系统前处理；敏感词（ChatGPT/GPT）
  词检未过不得批准。
- 前端：admin 真实闭环看板（白底默认），登记/审批/使用/回填入口，
  零裸 JSON。
- 不做：自动发布/回复、自动调价退款、nightly 真跑（就绪后单独报批
  ≤80 credits）、真实样本造假（sang 配合点清单回报）。

## Impact
后端新增 real_store_loop.py + real_store_router.py，main.py 注册一行，
approval_mode 最小增量；前端新增 RealStoreLoopAdmin.tsx 并挂 admin。
测试增量：新测试文件 + approval 相关回归；全量只收官门禁。
