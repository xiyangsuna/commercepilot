# product-selection Specification

## MODIFIED Requirements

### Requirement: 成本口径标注
每候选结论 MUST 标注成本口径与来源：商家手动录入、供应商报价导入、
1688 工厂价或缺失；利润测算 MUST 使用商家成本配置（拿货价、运费、
平台扣点、广告占比、退货率），不得使用写死的演示参数。费率类字段
部分缺失时利润可测算但结论不得为 `go`，缺失字段列入缺失项。
选品页 SHALL 提供成本口径只读指示：基于候选
`provenance.cost_basis` 聚合展示当前候选集的成本来源分布
（默认参数·待确认 / 商家已确认 / 供应商 CSV / 1688 工厂价 /
供应商报价 / 缺失），选中候选 SHALL 展示成本口径徽章、成本
说明与该口径对结论可信度的影响。商家成本配置接口为
admin-only，选品页 MUST NOT 为指示而调用该接口；仅当会话角色
为 admin 时 SHALL 显示「去管理后台确认成本」跳转，operator
SHALL 只看到成本确认位置提示。

#### Scenario: 商家配置驱动利润
- **WHEN** 商家为该平台+类目配置了拿货价与费率
- **THEN** 利润按配置计算且 `provenance.cost_basis` 标注来源

#### Scenario: 费率部分缺失
- **WHEN** 拿货价已配置但广告占比未配置
- **THEN** 利润可测算、结论最高为 `watch`、缺失项含广告占比

#### Scenario: 默认参数待确认指示
- **WHEN** 候选成本口径为默认参数（merchant_default）
- **THEN** 选品页指示「默认参数·待确认」并说明结论仅供参考、确认成本后应重算

#### Scenario: 成本确认跳转按角色
- **WHEN** admin 在选品页查看成本口径指示
- **THEN** 显示去管理后台确认成本的跳转按钮；operator 查看时只显示提示文字
