# Tasks

- [x] 1.1 Qoder SDK runner：温会话池、流式事件消费、取消/超时、credits 入账
- [x] 1.2 MCP 工具桥：工具注册表→SDK MCP 工具；读工具证据硬门；写工具 propose+审批桥
- [x] 1.3 模型驱动主循环接入 supervisor：事件映射、update_plan、终局 Critic 与充分性判定
- [x] 1.4 意图快速通道：闲聊/能力问答模型直答
- [x] 1.5 旧路径下线：/api/team/run 移除，TeamCenter 改走 /api/agent/tasks
- [x] 1.6 回退路径：SDK 不可用时诚实标注走规划路径
- [x] 1.7 统一模型路由层：角色选择（全局默认+四角色覆盖）、能力矩阵三档、网关适配器（function calling/JSON 协议/staged）、选择 API（2026-12-18 追加）
- [x] 1.8 三段流程契约：意图识别（模型采样+规则回退）→问题拆解（update_plan）→逐歩取证，事件顺序测试覆盖（2026-12-18 追加）
- [x] 2.1 前端思考折叠区与 message.delta 流式渲染
- [x] 2.2 工具卡参数进度与计划清单实时更新
- [x] 3.1 验收：3 类问题真跑、故障注入、全量测试、v25 截图、部署验证
