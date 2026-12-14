# inventory-fulfillment Specification

## ADDED Requirements

### Requirement: 库存列表分页与数量口径分层
系统 SHALL 使 `GET /api/inventory` 支持 `page`/`page_size`、`q` 搜索、`low_only` 低库存筛选、`channel` 渠道筛选与 `sort`（sku/quantity/shortage/updated/sellable_days），每行 SHALL 含数量口径分层：在手（台账库存）、已占用（待发货订单匹配数量）、在途（已下单未到货采购数量）、可用（在手−已占用），并标注推导口径；含可售天数（在手÷近 30 日日均销量，无销量时为 null 并标注无销量数据）；响应含分页字段与筛选全集汇总。

#### Scenario: 数量分层推导
- **WHEN** 某 SKU 在手 10 件、待发货订单占用 3 件、在途采购 5 件
- **THEN** 该行显示可用 7、在手 10、已占用 3、在途 5，并标注口径来源

#### Scenario: 无销量时可售天数明示
- **WHEN** 近 30 日无该 SKU 订单销量
- **THEN** 可售天数为 null 且 sellable_note 标注无销量数据，不得显示 0 或编造天数

### Requirement: SKU 详情与流水时间线
系统 SHALL 提供 `GET /api/inventory/{id}/detail` 返回 SKU 档案、数量分层、变动流水时间线（时间/类型/前后数量/备注）、周转分析与补货建议（以可售天数为核心）；无销量数据时明示缺口；不存在返回 404。

#### Scenario: 详情含流水时间线
- **WHEN** SKU 有建档与一次手工调整记录
- **THEN** 详情流水含两条事件按时间倒序，含调整前后数量

### Requirement: 盘点单
系统 SHALL 提供盘点单流程：创建盘点单（快照全部或指定 SKU 的账面数量）、录入实盘数量、完成盘点时按差异调整库存并逐条写变动日志（类型盘点调整），返回差异汇总（盘盈/盘亏件数与 SKU 数）；已完成盘点单不可重复完成。

#### Scenario: 盘点差异落流水
- **WHEN** 账面 10 件的 SKU 实盘录入 8 件并完成盘点
- **THEN** 库存变为 8，变动日志含盘点调整记录（10→8），差异汇总盘亏 2 件

### Requirement: 调拨单
系统 SHALL 提供渠道间调拨：指定 SKU、数量、源渠道与目标渠道，源渠道库存扣减、目标渠道同编码 SKU 增加（不存在则建档），双方各写变动日志并生成调拨记录；源库存不足返回 422 明示可用量。

#### Scenario: 调拨增减双方库存
- **WHEN** 淘宝渠道 SKU 有 10 件，向抖音渠道调拨 4 件
- **THEN** 淘宝行变 6、抖音行变 4（或新建 4），调拨记录可查

### Requirement: 批量调整预警阈值与库存导出
系统 SHALL 提供 `POST /api/inventory/bulk-threshold` 批量设阈值（逐条写日志，返回成功数与失败明细）与库存 CSV 导出+导出历史（口径同客户导出）。

#### Scenario: 批量调整部分失败明示
- **WHEN** 对 2 个存在 SKU 与 1 个不存在 id 批量设阈值 5
- **THEN** updated=2，failed 含不存在 id 及原因
