# Change: 模型驱动 Harness 重构（Qoder Agent SDK 真流式循环）

## Why

用户 2026-12-18 实测反馈「问个问题他没有思考就给我结果了」，要求
对标 Codex 前后端 / Qoder Agent SDK / better harness 重构。审计
（docs/harness-audit.md）定位：Qoder 被归类非流式且整包等待，思考
增量结构性为零；主循环是「一次规划 JSON→确定性执行」，模型只在
出计划/出结论两点在场，工具由启发式选择、结果不回喂模型；生成类
步骤（客服草稿）无人执行；闲聊被套全流程 38s 不答题；旧入口
POST /api/team/run 同步阻塞 160-213s 且 run 不可见。

Spike 实测（2026-12-18，qoder-agent-sdk + 本机 qodercli 1.1.111）：
SDK include_partial_messages 给出 token 级 text_delta 与工具参数
input_json_delta；thinking 为加密 redacted_thinking（无
thinking_delta），思考可见性由模型 commentary 摘要文本承担（实测
模型在调工具前自然产出意图说明）；进程内 MCP 工具桥可用
（create_sdk_mcp_server）；can_use_tool 对 allowed_tools 不触发、
对未放行工具触发，可作写审批第二道门；会话复用后首字 2.08s
（冷连接 21.4s 需温会话池）；ResultMessage.total_credits 可入
预算账本。CLI -o stream-json 仅消息级事件，不足以承担思考流。

## What Changes

- model-driven-harness（新能力）：Qoder Agent SDK 会话成为模型驱动
  主循环执行器——模型逐歩采样决定工具与参数、observation 回喂、
  反思由模型产出；CommercePilot 工具注册表经进程内 MCP 桥暴露
  （读工具直通并过证据硬门，写工具走 propose→人工审批→执行，
  can_use_tool 为第二道门）；流式事件映射既有 SSE 契约
  （text_delta→message.delta、工具前 commentary→reasoning.delta
  摘要通道、input_json_delta→tool.progress、ToolUse→tool 事件、
  update_plan 工具→plan.updated）；温会话池消除冷连接；max_turns
  与 credits 预算缰绳；终局 Critic + 证据充分性判定决定
  verified/partial（终态语义不变）。
- 计划 JSON 路径降级为回退：SDK/模型不可用时走既有规划路径并诚实
  标注 execution_mode；启发式 decider 仅回退路径使用。
- 意图快速通道：闲聊/能力问答类意图走模型直答（同会话流式呈现
  思考与文本），不套闭环全流程。
- 旧路径下线：POST /api/team/run 与 LangGraph 同步图下线，
  TeamCenter 重跑改走 POST /api/agent/tasks。
- 前端呈现：思考折叠区（推理摘要流）、工具卡参数流式进度、计划
  清单实时更新，复用既有事件契约与 assistant-ui 组件。

## Impact

- 后端：新增 qoder SDK runner 与 MCP 工具桥；supervisor 执行模式
  新增 model_loop 并设为 Qoder 可用时默认；旧 graph 路径移除。
- 依赖：qoder-agent-sdk（官方 Python SDK，驱动本机 qodercli）。
- 验收：3 类问题真跑事件统计、故障注入 24 项、真实 PG 全量。
