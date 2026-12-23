# agent-memory

## ADDED Requirements

### Requirement: decision_records 决策本体与审批落账

系统 SHALL 提供 `decision_records` 表承载决策记忆闭环本体，字段含
owner_id/run_id/artifact_id/approval_id、场景（选品/上架/客服/定价/
营销/其他）、上下文快照与证据引用 ids、假设、动作、审批记录
（批准/驳回/编辑/auto 模式标注与决定人/时间）、预期指标、观察
窗口、实际结果、归因置信度、经验教训、有效期
valid_from/valid_until、superseded_by、status（待观察/已验证/
已证伪/已过期）。审批通过的写决策 SHALL 100% 登记：审批桥
elicitation accept（含 auto_approval_mode 自动批准）与草稿审批
approve_and_execute 两落库点均登记，approval_id 唯一幂等防重放；
登记失败 SHALL 隔离计数且不阻塞审批/执行主链路。登记率 SHALL
可查（已批准审批数 vs 已登记决策数 vs 失败计数）。

#### Scenario: 人工批准上架草稿登记决策

- **WHEN** 商家人工批准一条上架草稿审批并执行
- **THEN** decision_records 新增一条场景=上架、status=待观察的
  记录，带 run/artifact/approval 出处、证据引用、审批记录
  （批准/决定人）与观察窗口

#### Scenario: auto 模式批准标注

- **WHEN** 免审批档自动批准写工具 elicitation
- **THEN** 决策照常登记且审批记录标注 auto 模式，不得冒充人工批准

#### Scenario: 登记失败不阻塞主链路

- **WHEN** 决策登记落库异常
- **THEN** 审批/执行结果不受影响，失败被计数且可在登记率统计中看到

### Requirement: 存量链接回填与置信度标注

`cases/hypotheses/review_predictions` SHALL 补
run_id/artifact_id/link_confidence/link_basis 列。存量回填 SHALL
尽力而为：case-run 前缀与 analysis_id 命中 run 为高置信，假设/
预测经关联 case 继承，商品名唯一匹配决策为低置信；歧义（多候选）
SHALL NOT 猜测填充。回填 SHALL 产出报告（各表总数/已链 run/
已链 artifact/未链/歧义数），每条已链记录带置信度与依据。

#### Scenario: 存量 case 回填 run 链接

- **WHEN** 存量 case id 为 case-run-{run_id} 且该 run 存在
- **THEN** 回填后该 case run_id 填充、link_confidence 为高置信并
  标注依据；无任何线索的存量行保持未链并计入报告

### Requirement: 结果回填与经验验证流转

系统 SHALL 提供结果回填接口：观察窗口到期后按商品从经营销售
数据回填实际结果，或接受人工录入实际值；与预期指标对账后
status 流转已验证/已证伪并标注归因置信度。经营数据未连接或
无该商品销售记录时 SHALL 诚实标注数据未连接/无数据空状态，
status 保持待观察，SHALL NOT 编造实际结果。有效期到期经验
SHALL 自动失效为已过期且不删除。到期批量 sweep SHALL 处理
观察窗口到期回填与有效期到期失效。

#### Scenario: 实际销量达预期验证通过

- **WHEN** 决策预期销量已登记、观察窗口到期且销售数据实际销量
  达到预期口径
- **THEN** 实际结果回填、status 流转为已验证、归因置信度落库

#### Scenario: 数据未连接诚实空状态

- **WHEN** 决策无关联商品或销售数据无该商品记录时触发回填
- **THEN** 实际结果标注数据未连接/无数据与检查时间，status 保持
  待观察，不出现编造数字

### Requirement: 已验证经验查询接点（M3 预留）

系统 SHALL 提供已验证经验查询接点，仅返回 status=已验证、未过
有效期、未删除、未被 superseded 的决策经验，每条带出处与置信
度；已证伪/已过期/待观察经验 SHALL NOT 出现在结果中（证伪零
注入，测试断言）。本批不做 prompt 反哺注入本体（M3）。

#### Scenario: 证伪经验零注入

- **WHEN** 商家同时有已验证、已证伪、已过期三类决策经验
- **THEN** 接点查询只返回已验证且未过期者

### Requirement: 管理后台决策与记忆可查可删可纠正

管理后台 SHALL 提供决策/记忆页（admin-only）：决策与商家记忆
可查（出处/置信度/有效期/预期 vs 实际友好中文呈现，零裸 JSON）、
可删（软删）、可纠正（假设/经验教训/预期指标/状态与记忆内容），
全部操作 SHALL 审计留痕（操作者/动作/前后值摘要/时间）且审计
可查。非管理员 SHALL 被拒绝（403）。

#### Scenario: 纠正决策并审计

- **WHEN** 管理员纠正一条决策的经验教训
- **THEN** 决策更新且审计表新增纠正记录含操作者与前后摘要，
  页面刷新可见新教训
