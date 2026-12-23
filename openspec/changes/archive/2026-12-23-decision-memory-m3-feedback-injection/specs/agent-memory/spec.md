# agent-memory

## ADDED Requirements

### Requirement: M3 已验证经验反哺注入

系统 SHALL 在任务开始时召回与本轮目标相关的 decision_records
经验并注入上下文：仅 status=已验证、未过有效期、未删除、未被
superseded 的经验可注入；已证伪/已过期/待观察经验 SHALL NOT
注入（零注入，测试断言）。注入段 SHALL 明示「历史决策参考、
非证据」，不进证据硬门；每条注入 SHALL 带实际结果、状态、
归因置信度、有效期与出处（decision/run/artifact/approval/
决策时间）。相关性排序 SHALL 综合场景匹配、关键词重叠、
置信度与新近度；单轮注入条数 SHALL 有上限（默认 5、硬上限
8）。auto 审批产生的经验与经人工纠正的经验 SHALL 降权排序并
在注入文本中标注；auto 批准 SHALL NOT 沉淀偏好（沿用 M1）。
注入 SHALL 落注入记录与审计（run/被注入决策 ids/时间），
注入失败 SHALL 隔离降级不阻断任务并诚实标注。

#### Scenario: 已验证经验注入新任务

- **WHEN** 商家有一条已验证且未过期的选品决策经验，新任务目标
  与该经验场景/商品相关
- **THEN** 任务上下文含「历史决策参考（非证据）」段，该经验带
  实际结果、置信度、有效期与出处，注入记录落库可查

#### Scenario: 证伪与过期经验零注入

- **WHEN** 商家同时有已验证、已证伪、已过期、待观察四类决策
- **THEN** 注入只含已验证且未过期者，其余三类零注入

#### Scenario: auto 经验降权标注

- **WHEN** 已验证经验中一条来自 auto 审批、一条来自人工审批且
  相关性相同
- **THEN** 人工经验排前，auto 经验注入文本标注 auto 批准降权

### Requirement: 经验验证与失效流转

结果回填 SHALL 按预期指标判定已验证/已证伪并更新归因置信度，
判定后 SHALL 自动生成经验教训（预期 vs 实际与判定依据，人工
已写教训不覆盖）。观察窗口/有效期到期处理 SHALL 复用 M2
automation decision_sweep 定时（默认 6h）：到期回填、过期失效
为已过期且不删除。无真实店铺数据（数据未连接/无销售记录）时
回填 SHALL 标注数据未连接诚实空状态并保持待观察，SHALL NOT
编造实际结果。

#### Scenario: 回填验证并生成教训

- **WHEN** 决策预期销量已登记、实际结果回填达到预期口径
- **THEN** status 流转已验证、经验教训含预期与实际数字、该经验
  成为可注入经验

#### Scenario: 数据未连接不编造

- **WHEN** 决策商品无销售数据时触发回填/sweep
- **THEN** 实际结果标注数据未连接、status 保持待观察、不注入

### Requirement: owner 键统一与迁移防串户

记忆/决策域 owner 键 SHALL 统一为 users.id（文本形式）：
username 文本 SHALL 映射为对应 users.id，"operator"/空 SHALL
映射为默认商家（role=owner 优先，其次超管/admin/最小 id）；
无对应用户行的未知文本 SHALL 保留原值并在迁移报告列为未映射，
SHALL NOT 猜测合并到默认商家（防串户）。读写 SHALL 经
canonical 化，读侧 SHALL 双读（canonical+username+"operator"
变体）兼容迁移前存量。迁移 SHALL 支持 dry-run 预览、执行与按
batch 回滚：merchant_cost_configs/playbooks/cases 补 owner_id
列且存量归默认商家，文本 owner 行改写前逐行快照备份，回滚按
快照恢复原值；迁移报告 SHALL 含双读校验（迁移前后每 canonical
owner 计数一致）与各表扫描/改写/未映射数，重复执行幂等。

#### Scenario: username 存量记忆迁移后可召回

- **WHEN** 存量记忆 owner_id 为 username 文本，执行 owner 迁移
- **THEN** 该行 owner_id 改写为 users.id，按 users.id 与按
  username 双读均可召回，另一商家的记忆不串入

#### Scenario: 迁移回滚恢复原值

- **WHEN** 管理员按 batch 回滚一次 owner 迁移
- **THEN** 被改写行 owner_id 恢复迁移前原值，新增列存量恢复为空

### Requirement: 管理后台注入记录与状态视图

管理后台决策/记忆页 SHALL 提供注入记录视图（注入时间/run/
目标摘录/被注入决策及出处）、决策状态分布概览与 owner 迁移
面板（dry-run 预览/执行/报告友好中文呈现，零裸 JSON），
admin-only。页面 SHALL 默认白色背景呈现，深色仅作可选主题
不得为默认。

#### Scenario: 查看注入记录

- **WHEN** 管理员打开决策与记忆页注入记录页签
- **THEN** 可见每轮注入的时间、run、被注入决策标题与状态，
  页面为白底默认态
