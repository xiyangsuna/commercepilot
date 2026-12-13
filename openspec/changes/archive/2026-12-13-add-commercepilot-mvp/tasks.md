# Tasks: CommercePilot MVP

## 1. OpenSpec 与骨架
- [x] 1.1 OpenSpec 变更（proposal/design/tasks + 7 份规格）validate --strict 通过
- [x] 1.2 仓库骨架：.gitignore、LICENSE MIT、目录结构、CI workflow

## 2. 后端核心
- [x] 2.1 FastAPI 应用骨架：统一错误格式、健康检查、引擎模式标识
- [x] 2.2 演示种子数据集（宠物/汽车/家居品类，双市场，is_demo 标记）
- [x] 2.3 数据层：A 层公开源真请求适配器 + B 层导入兼容 + MCP 骨架 + C 层导入校验
- [x] 2.4 热点分析：聚类、速度（vs 7 日基线）、佐证评分
- [x] 2.5 品牌分析：SOV、情感、竞品矩阵
- [x] 2.6 选品分析：五维评分 + 利润测算 + Go/No-Go
- [x] 2.7 客服：五类分流、政策引用、草稿、审批状态机、SLA
- [x] 2.8 Agent Team 双层运行时：LangGraph StateGraph + SQLite checkpointer + interrupt 审批；OpenAI Agents SDK 节点内执行（Runner/handoffs/guardrails）；AgentExecutor 双实现（Rule/OpenAISDK）；共享工具注册表；tracing 关联与无 key 禁用
- [x] 2.9 报告：每日简报 Markdown、运行报告
- [x] 2.10 全部 API 端点实现（见规格）

## 3. 前端
- [x] 3.1 Vite+React+TS+Tailwind 骨架，深色主题，API/演示双模式
- [x] 3.2 Agent Team 节点图动画 + 运行回放
- [x] 3.3 总览：KPI 滚动、热点排行、趋势图、SOV 环图、选品雷达
- [x] 3.4 热点中心 / 品牌雷达 页签
- [x] 3.5 选品实验室：五维雷达 + 利润滑杆实时算
- [x] 3.6 客服台：工单列表、分流、审批
- [x] 3.7 数据源页：覆盖矩阵、健康状态、导入
- [x] 3.8 运行记录页；响应式与空/错误状态

## 4. 验证
- [x] 4.1 后端 pytest 全绿（利润边界、评分排序、热点速度、SOV、分流五类、team 全链路、导入校验、演示标记）
- [x] 4.1b 融合运行时测试：mock Runner 节点执行、客服 handoff 路由、guardrail tripwire 降级、checkpoint 中断-恢复（interrupt 后 resume）、双 Executor 同接口契约、无 key 全量绿
- [x] 4.2 前端 build + typecheck 干净
- [x] 4.3 本地全栈 curl 实测关键 API
- [x] 4.4 A 层数据源真请求 1-2 个并记录证据

## 5. 文档与发布
- [x] 5.1 README 中英双语、docs/data-sources.md、docs/interview.md、docs/demo-script.md
- [x] 5.2 OpenSpec 归档并 validate --all --strict
- [x] 5.3 GitHub 建仓 + 推送 + 回读确认 + CI 状态（CI#1 Success backend 20s/frontend 14s runs/49088892473；CI#3 对 7106c24 亦 Success，2026-12-13）
- [x] 5.4 GitHub Pages 尝试启用并验证（workflow 已推时）（Deploy Pages #2 Success runs/49089041080，站点实测可打开，2026-12-13）
