# Tasks: agent-ux-smoothness

## 1. 后端丝滑流（线 1）
- [x] 1.1 自动推进：计划自动确认、澄清即时自动填充（input.required 带 options/recommended/allow_other/auto_filled）
- [x] 1.2 看门狗：60s 停滞心跳→恢复（重派发）或明示报错终结，watchdog.triggered/recovered 事件
- [x] 1.3 证据不足处置：gap_diagnosed→repair_attempted→repaired/action_required 五场景
- [x] 1.4 human_summary 工具人话摘要 + touchpoint 人工触点标注进事件契约
- [x] 1.5 test_agent_stall_fix 24 测试全绿

## 2. 前端问题卡与体验（前端线）
- [x] 2.1 问题卡：选项+推荐标记+Other 自由输入，自动填充假设横幅可改
- [x] 2.2 证据缺口卡：修复中/行动卡两态，工具卡人话摘要
- [x] 2.3 v20 截图（docs/screenshots/v20-agent-ux/）

## 3. 记忆（线 6）
- [x] 3.1 线程记忆 + 商家长期记忆（引用出处/纠正 supersede/删除停用）
- [x] 3.2 10 场景召回评测 10/10（backend/evidence/agent-ux/memory-eval.json）

## 4. Freefall 连接器（线 A）
- [x] 4.1 MCP 接口集成 + 网关治理 + 管理端配置，needs_config 诚实态

## 5. 自我更新（线 B）
- [x] 5.1 侦察→沙箱→提案→批准→集成→回归一轮闭环（backend/evidence/agent-ux/self-update/）

## 6. 全情况矩阵验收（线 4）
- [x] 6.1 10 个多样化问题真跑（ten-questions.json）：0 卡死、0 无声等待
- [x] 6.2 17 项矩阵逐项真跑（scenario-matrix.json）
- [x] 6.3 用户负担指标（burden-metrics.json）
- [x] 6.4 全量测试分片全绿 + OpenSpec validate --strict 归档

## 7. 管理端/文档同步（线 5）
- [x] 7.1 丝滑度治理指标：后端聚合（agent_admin.smoothness_metrics）+ 管理端卡片 + 测试
- [x] 7.2 README 换 v20 截图 + 指标表更新本轮数字
- [x] 7.3 docs/agent-ux-research.md 与 borrow-list 一致性核对
