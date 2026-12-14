# deep-review Specification

## MODIFIED Requirements

### Requirement: 复盘结论沉淀 playbook

系统 SHALL 由归因与类目复盘规则生成带证据数字的结论
草稿；结论经批准（approved=true）后 SHALL 调用现有
knowledge 写入接口写入 playbook 并记录沉淀状态与
playbook id；未批准 SHALL 拒绝写入。沉淀记录 SHALL
可查询，选品侧引用通路 SHALL 能按关键词检索到已沉淀
playbook（数据通路与记录，不改选品实现）。沉淀审批是知识
治理动作：批准/驳回入口 SHALL 位于管理后台知识库管理，
批准接口 admin-only；运营端经营复盘 SHALL 只读展示结论
草稿并提示审批位置，MUST NOT 提供批准按钮。

#### Scenario: 未批准拒绝写入
- **WHEN** 以 approved=false 提交结论沉淀
- **THEN** 返回拒绝且 playbook 库无新增

#### Scenario: 批准后写入并可引用
- **WHEN** 以 approved=true 提交结论
- **THEN** playbook 落库、沉淀记录含 playbook id，且按关键词引用检索可命中

#### Scenario: 审批入口在管理后台
- **WHEN** operator 在经营复盘查看结论草稿
- **THEN** 只看到草稿预览与「沉淀审批在管理后台」提示，批准动作只能在管理后台知识库管理完成
