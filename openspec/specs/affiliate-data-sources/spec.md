# affiliate-data-sources Specification

## Purpose

以三家官方联盟 API（淘宝联盟、京东联盟、多多进宝）作为真实价格与销量主数据源，为选品决策提供合规可持续的数据地基：自研签名薄客户端、未配置时 needs_key 明示、空结果作为信号而非报错；1688 批发价接口留骨架（needs_license），Shopme 降为补充源。

## Requirements

### Requirement: 官方联盟 API 主数据源
国内真实价格/销量主数据源 SHALL 为三家官方联盟 API 的自研薄客户端：
淘宝联盟 TOP（`tbk.dg.material.optional` 物料搜索含券后价/佣金/
近30天销量、`tbk.item.info.get` 详情）、京东联盟
（`jd.union.open.goods.query`，关键词权限未获批时降级
`jd.union.open.goods.jingfen.query` 精选并明示）、多多进宝
（`pdd.ddk.goods.search`）。客户端 MUST 自研签名逻辑（MD5 签名），
只调官方 API；未配置 AppKey/Secret 时状态 MUST 为 `needs_key`
并给出注册路径，不得伪造数据。

#### Scenario: 无 key 状态明示
- **WHEN** 未配置淘宝联盟 AppKey 查询数据源状态
- **THEN** 该源状态为 `needs_key`，选品真实路径不因该源报错中断

#### Scenario: 京东关键词权限降级
- **WHEN** 京东联盟 goods.query 返回权限未获批错误
- **THEN** 自动降级 jingfen 精选查询，结果标注降级来源

### Requirement: 联盟无结果作信号
联盟库搜索返回 0 条 MUST 作为选品信号呈现（长尾货未参加推广），
在数据说明中明示，不得作为接口报错处理；选品结论的缺失项清单
SHALL 包含该信号。

#### Scenario: 联盟空结果
- **WHEN** 淘宝联盟物料搜索返回空列表
- **THEN** 回退链继续尝试其他源，data_notes 含「联盟库无结果」信号说明

### Requirement: 1688 批发价路径
1688 官方 API 需企业认证；无执照时该源状态 MUST 为
`needs_license`，客户端仅留接口骨架；批发价/拿货价 SHALL 走商家
成本配置（手动录入或供应商报价 CSV 导入），选品结论标注成本口径。

#### Scenario: 1688 状态
- **WHEN** 查询 1688 源状态且未完成企业认证
- **THEN** 状态为 `needs_license` 并说明批发价走商家成本配置

### Requirement: 数据源注册表治理
数据源注册表 MUST 摘除指向已归档删除项目的适配器（MediaCrawler），
并在文档标注原因；Shopme SHALL 降为补充源并标注来源不透明，
不再作为主数据源。

#### Scenario: 注册表无死项目
- **WHEN** 列出数据源
- **THEN** 不含 MediaCrawler 条目，Shopme 条目标注为补充源
