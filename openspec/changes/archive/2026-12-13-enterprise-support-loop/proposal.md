# Change: 企业级客服闭环（P0-5）

## Why

审计结论：当前客服 approve 只改状态、无发送动作；工单入口只有单条
POST 与 ERP webhook；first_response_minutes 写死 5，SLA 是假数；草稿
为模板。单商家真实运营需要可落地的闭环：批量把买家消息导入成工单、
AI 草稿经人工批准后能真正发出去（千牛/拼多多后台复制粘贴发送并回填
确认）、SLA 按真实时间戳统计，商家据此复盘响应质量。

## What Changes

- 发送闭环：批准后工单进入 pending_send（待发送）；提供一键复制回复
  文本接口与发送确认回填（记录 sent_at/发送人/渠道）；ChannelAdapter
  抽象预留平台开放接口，复制工作流为默认实现。
- 真实 SLA：工单记录 created_at/first_response_at/resolved_at 真实
  时间戳（状态流转时写入）；SLA 按真实时间计算平均首响、超时数、
  解决时长；种子工单 is_demo 单独口径，不计入真实统计。
- 批量导入：多行文本/CSV 批量粘贴导入（买家消息+订单号可选），逐条
  分类出草稿进待审批队列，返回成功/失败行报告。
- 草稿质量：模板+护栏为兜底；LLM 执行器可用时草稿走 LLM 生成+护栏，
  执行器不可用时降级模板并标注来源，不阻塞。
- 状态历史：每次状态流转写入 status_history（状态/时间/操作者）。

## Impact

- Affected specs: customer-service（审批后发送、工单列表与 SLA 修改；
  发送闭环、批量导入、草稿生成新增）。
- Affected code: backend/app/services/support.py（状态机/SLA/导入/
  草稿生成）、backend/app/integrations/（ChannelAdapter 与客服闭环
  路由）、backend/tests 新增测试。main.py 的 approve 端点改造与路由
  挂载由协调者合并（本模块不改 main.py）。
- 兼容：旧状态 approved 视为待发送等价态，复制/确认发送兼容处理。
