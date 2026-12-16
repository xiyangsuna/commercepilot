# agent-book-alignment Specification

## Purpose

对照 ai-agent-book 十章的能力对齐：上下文工程、案例记忆、SSE 事件流、RAG 质量与 Harness 文档。

## Requirements

### Requirement: 上下文工程显式化
每条 LLM 路径的上下文组装 SHALL 经统一上下文层显式分层（稳定前缀利于
KV Cache、证据压缩策略、上下文预算与截断、注入防御），组装产物 SHALL
真实进入模型请求；工具结果与证据文本进入模型前 SHALL 过注入净化；
状态栏 SHALL 一处定义、多路复用且文本落 trace 供审计；引用覆盖率
低于阈值 SHALL 触发补查或结论降级；缓存命中 token SHALL 记账入 trace。

#### Scenario: 组装文本进入模型请求
- **WHEN** 任一 LLM 路径（执行器/自主循环/深度链专家）发起模型调用
- **THEN** 请求上下文来自统一上下文层组装（含稳定前缀、状态栏、净化后证据），且 trace 记录组装层信息

#### Scenario: 毒化证据被隔离
- **WHEN** 工具返回的证据文本含指令性注入内容
- **THEN** 该文本被净化隔离后才进入模型上下文，隔离事件落 trace

#### Scenario: 长证据池用例
- **WHEN** 证据池超过预算
- **THEN** 压缩后结论引用覆盖率不低于基线，低于阈值时触发补查或降级

### Requirement: 案例记忆检索
分析历史 SHALL 沉淀案例记忆，快速分析、深度分析链与自主循环三条路径
后续分析 SHALL 检索引用先例，并留有真实命中证据（非空 precedents 的
运行记录）。

#### Scenario: 先例引用
- **WHEN** 新分析与历史案例相似
- **THEN** 报告引用先例案例 id，且运行证据可查

### Requirement: SSE 事件流
分析进度 SHALL 经 SSE 推送前端（轨迹事件实时），前端 SHALL 消费单分析
事件流并处理完成事件避免重连循环；断线可重连续看；轮询兼容保留。

#### Scenario: 实时进度
- **WHEN** 分析运行中
- **THEN** 前端经 SSE 逐条收到轨迹事件，收到完成事件后正常收尾不再重连

### Requirement: Harness 与工具规范文档
系统 SHALL 提供 harness 设计文档（状态管理/工具注册/执行器边界/运行
生命周期）与工具设计规范（感知/执行/协作分类、描述质量、按需加载），
docs/agent-book-mapping.md 逐章回填实现位置与验证证据。

#### Scenario: 映射回填
- **WHEN** v0.3 完成
- **THEN** 映射文档每章含实现文件与测试/报告证据链接

### Requirement: RAG 检索质量
知识检索 SHALL 多路检索+重排序+Query Rewrite，实测 Recall@k 与引用
精确率并进评估报告。

#### Scenario: 检索指标
- **WHEN** 运行检索评估
- **THEN** 报告给出 Recall@5 与引用精确率数字

### Requirement: 持续进化提案生效
进化提案经评估与人工双门禁批准后 SHALL 按路由真实生效：知识路由写入
知识库、指令路由更新 Skill、程序路由更新护栏/工具规范、参数路由进入
训练数据管线；每次生效 SHALL 可回滚并留审计记录。失败候选 SHALL 被
消费进入评估集；过期经验 SHALL 可标记与归档（遗忘语义）。长周期调度
任务 SHALL NOT 因服务重注册被饿死。

#### Scenario: 提案批准后生效
- **WHEN** 一条知识路由提案通过双门禁被批准
- **THEN** 对应经验写入知识库且后续检索可命中，审计记录含回滚信息

#### Scenario: 长周期任务不饿死
- **WHEN** 服务重启重注册调度任务
- **THEN** 夜间评估等长周期任务的下次运行时间不被重置到周期末端之外，任务按周期真实执行

### Requirement: 双执行器对比选型
评估 SHALL 支持指定执行器跑同一黄金集，产出质量/成本/时延三联对比
数字支撑选型结论；无密钥执行器臂 SHALL 诚实标注未跑。

#### Scenario: 同集对比
- **WHEN** 以规则执行器与 LLM 执行器（Qoder）分别跑同一黄金集
- **THEN** 报告含两臂质量指标、成本与时延对比及选型结论

### Requirement: 统计显著性标注
评估门禁报告 SHALL 标注样本量与置信区间，小样本结论 SHALL 明示
统计强度边界，不以点估计冒充确定性结论。

#### Scenario: 门禁报告
- **WHEN** 评估门禁产出通过/拦截结论
- **THEN** 报告含每项指标的样本量与置信区间，拦截判定口径明示
