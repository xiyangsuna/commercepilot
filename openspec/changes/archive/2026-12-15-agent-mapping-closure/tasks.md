# Tasks: agent-mapping-closure

## 0. 核验（已完成）
- [x] 0.1 四组并行核验 23 项 🟡/❌，核验表 `backend/evidence/agent-mapping-2026-12-15/verification.md`

## 1. A 上下文工程接线
- [x] 1.1 context.py 接为三条 LLM 路径统一入口（组装文本真进请求）
- [x] 1.2 工具结果/证据入口注入净化 + 毒化证据对抗用例
- [x] 1.3 统一状态栏（一处定义三路复用，文本落 trace）
- [x] 1.4 compress_evidence 替代硬截断 + 覆盖率阈值接补查/降级
- [x] 1.5 缓存命中 token 记账（cached_tokens 入 trace）
- [x] 1.6 回归测试

## 2. B 案例记忆与持续进化
- [x] 2.1 案例记忆接深度链与 LoopEngine + 真实命中证据
- [x] 2.2 进化提案批准四路由生效 + 回滚 + 审计
- [x] 2.3 调度重注册饿死修复（长周期 next_run_time 保持）
- [x] 2.4 失败候选消费进评估集 + 经验遗忘/归档语义
- [x] 2.5 回归测试

## 3. C 交互与工具
- [x] 3.1 单分析 SSE 前端接线（done 处理、断线重连）
- [x] 3.2 工具发现计数口径定义 + 连接器工具可见性补齐/明示
- [x] 3.3 MCP 健康口径统一
- [x] 3.4 死代码清理（AutomationScheduler、PermissionDenied 未用分支）
- [x] 3.5 回归测试 + 前端构建验证

## 4. D 评估与后训练证据
- [x] 4.1 eval runner 执行器参数化 + Qoder 臂同集对比报告
- [x] 4.2 主门禁显著性标注（样本量+置信区间）
- [x] 4.3 finetune 元数据修正（eval_compare 命名、报告 v2、train_config、ollama 默认模型对齐）
- [x] 4.4 回归测试

## 5. E 文档与验证
- [x] 5.1 docs/agent-book-mapping.md 升 v0.4 全面刷新
- [x] 5.2 docs/harness-design.md、docs/tool-design-spec.md 同步修正
- [x] 5.3 全量验证：PG 全量 0 failed、SQLite 核心子集、前端构建无 localhost:8000、openspec validate --all --strict
- [x] 5.4 归档 change 并回填 spec Purpose
