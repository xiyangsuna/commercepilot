# Tasks

- [x] 1.1 OpenSpec 变更 enterprise-support-loop 校验通过（--strict）
- [x] 1.2 工单状态机：pending_approval → pending_send → sent → resolved，
      状态历史与真实时间戳落库
- [x] 1.3 ChannelAdapter 抽象 + 复制工作流默认实现（复制文本/发送确认）
- [x] 1.4 真实 SLA 统计（首响/超时/解决时长，demo 单独口径）
- [x] 1.5 批量导入（多行文本/CSV，成功/失败行报告）
- [x] 1.6 草稿生成：LLM 执行器接口对接 + 护栏，模板兜底标注来源
- [ ] 1.7 测试：状态全链路/SLA 真实计算/批量导入/复制发送确认，全量全绿
      （本模块 18 项 + 客服相关 37 项全绿；全量 314 通过/14 失败，失败在
      pipeline/runtime/skills/team，为并行模块在改文件所致，集成时复跑）
- [x] 1.8 证据样本：导入 3 条 → 草稿 → 批准 → 待发送 → 确认发送 → SLA
