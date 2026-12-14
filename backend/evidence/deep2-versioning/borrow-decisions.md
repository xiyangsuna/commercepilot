# 借用决策清单（deep2-versioning）

铁律：GitHub 有现成实现就直接集成，自研只写薄适配层。逐项核查如下。

| 能力 | 采用项目 | 许可证 | 集成方式 | 说明 |
|---|---|---|---|---|
| 前端文本 diff 渲染 | jsdiff（npm `diff` 9.0.0，kpdecker/jsdiff） | BSD-3-Clause | npm 依赖，VersionCenter 用 `diffLines` 渲染行级高亮 | diff-match-patch（Google）同为候选，jsdiff 为 React 生态主流、带 TS 类型、活跃维护，优先采用；package.json/package-lock 变更为集成项 |
| 后端文本 diff | Python 标准库 `difflib` | PSF（Python 许可证） | 服务层 unified diff 生成行级增删 | 标准库成熟实现，无需新增后端依赖 |
| 结构化字段 diff | 自研薄层（递归 JSON 字段对比） | — | versioning._diff_walk：dict 逐字段 added/removed/changed、字符串列表增删项 | 核查：DeepDiff（MIT）为成熟 JSON diff 库，但其输出面向调试报告、与本项目「字段路径+旧值新值+文本字段分流」的展示契约需再写一层转换；字段对比逻辑本身为薄递归，自研层与转换层成本相当，故不引入新后端依赖（requirements 不在改动边界内）。结论：无成熟项目可直接覆盖本展示契约，自研薄层 |
| 内容哈希 | Python 标准库 `hashlib` sha256 | PSF | 规范化 JSON（sort_keys）后哈希 | 成熟标准实现 |
| 版本存储模式 | 快照表 + 当前指针 + 审批表（自研薄层） | — | asset_versions / asset_current / version_approvals 三表，懒建于 db.conn() | 核查：django-reversion（BSD，绑定 Django ORM）、SQLAlchemy-Continuum（BSD，绑定 SQLAlchemy ORM）均与本项目原生 sqlite3 + 多异构资产存储（文件 manifest/JSONL/versions.json/多张业务表）不契合；Langfuse Prompt 版本管理为外部服务且仅覆盖 Prompt。结论：无成熟项目覆盖「统一多资产快照注册表+发布控制层」，自研薄层，模式借鉴成熟的快照+指针做法 |
| 评测门禁 | 复用项目内 eval 发布门禁（runner.release_check + GATE_TOLERANCES 基线对比） | 项目内 | 提交发布时按资产类型映射黄金子集回归；评测集候选在临时目录替换文件后跑真实门禁 | 既有成熟实现直接复用，不另建门禁 |
| 发布写回 | 复用各资产既有写路径 | 项目内 | 政策 update_policy（原生版本+历史）、Prompt 历史快照+原生版本递增、Agent 配置快照 _snapshot_agent_version、成本 upsert_config、playbooks 表更新、manifest/JSONL/versions.json 文件写回 | 版本中心只做快照与发布控制层，不推翻现有存储 |
| 审批队列 | 版本审批表 + 待批准集合合同口径条目 | 项目内 | version_approvals 落库；pending_version_approvals() 输出与 approvals_router 同口径条目（class=version_publish），协调者合并时并入 | approvals_router 不在本线文件边界内，给合并片段 |
| 前端组件/表格 | 复用项目设计系统（shadcn 风格 ui 组件 + shared PageShell/SectionCard/MetricCard） | 项目内 | VersionCenter 直接组合既有组件 | 与管理后台既有页面同风格 |

## 自研项「无成熟项目覆盖」核查结论汇总

- 统一多资产版本注册表（13 类异构资产快照+发布控制）：成熟版本化库均绑定单一 ORM/单一资产类型（Prompt 服务），无直接覆盖 → 自研薄层（表结构+适配器接口），借鉴快照+指针模式。
- 结构化字段 diff 展示契约：DeepDiff 可覆盖计算但不覆盖本项目展示契约，转换层成本与薄递归相当 → 自研薄层，后端零新依赖。
- 其余能力（文本 diff、哈希、门禁、写回、UI）全部借用/复用成熟实现。
