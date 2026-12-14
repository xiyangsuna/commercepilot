# observability-eval Specification

## ADDED Requirements

### Requirement: 九域契约测试覆盖

系统 SHALL 为九域（商品中心、交易中心、库存履约、客户中心、营销中心、
市场洞察/评价告警、数据分析、Agent 团队中心、售后）提供契约测试，覆盖：
每域列表端点的空状态口径（空集合计数为 0、诚实提示字段存在、MUST NOT
编造演示数据冒充真实数据）、详情端点不存在时的 404、校验失败时的 422、
未登录访问九域端点的 401、operator 角色对运营端点放行而对管理端门禁
端点（评估运行/发布检查、结论沉淀审批、Agent 平台管理）返回 403、
平台适配器未配置时明示 needs_config。错误体形状 SHALL 按域钉住现状
（域路由 `{"detail": str}` 与统一信封 `{"error": {code, message}}` 两种
形状并存须在测试与证据中明示，形状变更时测试 MUST 失败以触发复核）。

#### Scenario: 空库九域空状态

- **WHEN** 在全新空数据库上请求九域各列表端点
- **THEN** 每域返回空集合与 0 计数，带口径/提示字段，不编造数据

#### Scenario: 角色门控

- **WHEN** operator 调用九域运营端点与管理端门禁端点
- **THEN** 运营端点返回 200，评估门禁与平台管理端点返回 403 且错误码
  为 forbidden

#### Scenario: 未登录拦截

- **WHEN** 未登录客户端请求任一九域端点
- **THEN** 返回 401 且错误码为 unauthorized

### Requirement: 精准回归映射按九域划分

精准回归映射 SHALL 覆盖九域全部源模块（路由与服务文件）：变更任一九域
模块时，映射 SHALL 选出与该域相关的评估子集（非全量回退，除非模块确实
影响全域）；映射 SHALL 同时给出该域对应的 pytest 测试文件清单，清单中
每个文件 MUST 真实存在。未映射的后端新模块仍回退全量（宁可多跑不静默
跳过）；前端路径不触发评估子集。映射以机器可读文件
`backend/eval/regression_map.json` 落盘，`MODULE_MAP` 与之一致。

#### Scenario: 九域模块选集

- **WHEN** 以九域任一源模块路径调用选集逻辑
- **THEN** 返回该域映射的评估子集而非全量回退，且映射的测试文件均存在

#### Scenario: 选集真跑

- **WHEN** 按映射选出的子集运行评估
- **THEN** 仅运行所选子集且用例数与子集样本数一致

### Requirement: 发布门禁真跑与 needs_key 一键接入

发布门禁 SHALL 可一键真跑并输出通过/拦截数字（逐项指标当前值、基线、
差值、pass/fail/skipped 计数与总判定）。依赖外部 key 的门禁项
（LLM Judge 需 OPENAI_API_KEY 或 DEEPSEEK_API_KEY；数据源类 key 同理）
在无 key 时 SHALL 明示 needs_key/缺席且以弃权处理，MUST NOT 静默跳过或
伪造通过；配置对应 env 后同一命令 SHALL 直接启用该项（接入点以验证
脚本 `--check-keys` 与假传输冒烟证明接线可通，真实 key 由用户配置）。
门禁样本（报告 JSON/Markdown）SHALL 落盘 `backend/evidence/deep2-gates/`
并注明实测时间与运行口径。

#### Scenario: 门禁真跑给出数字

- **WHEN** 运行一键门禁脚本
- **THEN** 输出逐项指标对比与通过/拦截计数，总判定与基线对比一致

#### Scenario: 无 key 时明示

- **WHEN** 未配置 LLM key 运行门禁
- **THEN** LLM Judge 明示缺席并弃权，门禁其余项照常给出数字

#### Scenario: 配置 key 后一键可通

- **WHEN** 配置 LLM key（或注入假传输冒烟）后运行验证
- **THEN** LLM Judge 状态为 enabled 且结构化判定路径可通，调用失败时
  弃权并注明原因
