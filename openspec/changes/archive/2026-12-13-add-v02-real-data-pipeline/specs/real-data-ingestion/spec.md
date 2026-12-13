# real-data-ingestion Specification

## Purpose

真实数据接入：Shopme 国内电商直连（审查后）、Sorftime MCP 骨架、
公开热点源扩容。所有真实数据带 provenance，不可达时回退演示并明示。

## ADDED Requirements

### Requirement: Shopme 审查后直连
Shopme 接入 SHALL 先审查其客户端源码并记录结论
（docs/shopme-review.md），再以直连 HTTPS 客户端调用其 API；MUST NOT
未经审查直接运行第三方包。2026-12-13 实测：Shopme 商品接口需官方
API Key（401），仅支持淘宝/天猫/小红书。客户端 SHALL 以
SHOPME_API_KEY 环境变量注入密钥；无 key 时状态为 needs_key，选品
SHALL 回退并明示，MUST NOT 把回退数据标为真实。有 key 时搜索与
详情结果 SHALL 标准化为商品条目（标题/价格/平台/链接等可得字段）。

#### Scenario: 无 key 时 needs_key 回退
- **WHEN** 未配置 SHOPME_API_KEY 以「宠物喂食器」查询
- **THEN** 数据状态为 needs_key_fallback，结果标 fallback_demo=true

#### Scenario: 有 key 时真实搜索
- **WHEN** 已配置有效 SHOPME_API_KEY 查询淘宝
- **THEN** 返回真实商品条目且 is_demo=false、带 fetched_at

### Requirement: 国内商品替代公开路线
系统 SHALL 以 DomesticPriceProvider 接口抽象商品数据源（Shopme 为
其一实现），并接入经真验证的免登录公开路线（如什么值得买、京东、
1688、B站搜索等，以 docs/v02-domestic-price-probe.md 结论为准）；
需登录或被墙的路线 SHALL 如实标注，MUST NOT 绕过访问控制。取证
链顺序为真实源→缓存→演示回退，每步 provenance 明示。

#### Scenario: 替代路线不可达时回退
- **WHEN** 全部真实商品路线不可达
- **THEN** 选品使用演示数据且响应注明回退原因

### Requirement: 缓存限流与回退
Shopme 客户端 SHALL 带缓存（关键词+平台键，TTL）与限流退避；
API 不可达或异常时 SHALL 回退演示数据并标记 fallback_demo=true，
MUST NOT 把回退数据标为真实。

#### Scenario: Shopme 不可达
- **WHEN** Shopme API 超时
- **THEN** 选品结果使用演示数据且响应注明 fallback_demo

### Requirement: 数据出境明示
搜索词会发往 Shopme 服务（api.shopmeagent.com）。系统 SHALL 在
docs/data-sources.md 与数据源 UI 明示这一事实与所用端点。

#### Scenario: 数据源页展示出境说明
- **WHEN** 打开数据源页
- **THEN** Shopme 条目注明搜索词发往 api.shopmeagent.com

### Requirement: Sorftime 骨架与 needs_key
Sorftime 客户端 SHALL 完成 MCP 握手（initialize/tools/list）并在
健康检查中报告状态：无 SORFTIME_KEY 时为 needs_key、不可达时
unreachable。无 key 时 MUST NOT 产出跨境商品数据；跨境结论 SHALL
明示覆盖有限（速卖通+公开源）。

#### Scenario: 无 key 健康状态
- **WHEN** 未配置 SORFTIME_KEY 请求 GET /api/sources
- **THEN** Sorftime 状态为 needs_key 且工具清单已验证

### Requirement: 公开源 TTL 分层刷新
公开热点源 SHALL 逐个真验证后接入（200 且结构可用才 connected）；
每源 SHALL 记录 TTL、最近成功时间与条数；refresh SHALL 按 TTL
决定是否真请求，失败如实标 failed 并保留旧结论。

#### Scenario: TTL 内刷新不重复请求
- **WHEN** 某源距上次成功抓取未超 TTL 时调用 refresh
- **THEN** 该源跳过真请求并返回缓存条数与最近成功时间
