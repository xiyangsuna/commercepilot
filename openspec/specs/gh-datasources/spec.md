# gh-datasources Specification

## Purpose

以 GitHub 成熟开源项目的接入方法补齐无 key 时的数据缺口：热点聚合
（NewsNow/DailyHotApi 独立服务调用）、国内带价样本（苏宁 DS 公开价格
接口、RSSHub 什么值得买好价路由）、跨境带价样本（Open Prices 公开
API），全部走薄适配层与诚实降级，借用决策与红线记录于
docs/data-sources.md。

## Requirements

### Requirement: GitHub-borrowed hotspot aggregation
The system SHALL aggregate public hotspot lists through the DailyHotApi open-source service (imsyy/DailyHotApi, MIT) using only its login-free routes, via a thin adapter that calls either the public demo instance or a self-hosted instance configured by DAILYHOT_BASE_URL, producing standard evidence items; a single route failure SHALL NOT fail the whole source.

#### Scenario: DailyHot routes produce evidence
- **WHEN** the gh-dailyhot source refreshes and at least one configured route returns valid items
- **THEN** those items enter the evidence pool with platform/title/url and the source is marked connected with the item count

#### Scenario: All DailyHot routes fail
- **WHEN** every configured DailyHot route fails or returns no valid titles
- **THEN** the source is marked failed with the per-route errors recorded, and previously connected sources are unaffected

### Requirement: Priced deal samples from public deal feeds
The system SHALL obtain real priced product samples without any API key by consuming the RSSHub SMZDM keyword route (DIYgod/RSSHub, AGPL-3.0, called as an independent service), parsing the deal price stated in each item title, and SHALL label every sample with its price basis (deal/after-coupon price as published by SMZDM, with the mall named when identifiable); items without a parseable price SHALL keep price_cny=null rather than guessing.

#### Scenario: Keyword search yields priced samples
- **WHEN** a product keyword search runs through the domestic price fallback chain and SMZDM returns deals with prices in titles
- **THEN** the merged result reports data_status real or real_partial with priced_count equal to the number of samples carrying a parsed price

#### Scenario: SMZDM route unavailable
- **WHEN** the RSSHub instance is unreachable or the SMZDM route returns no items
- **THEN** the provider raises ProviderUnavailable and the fallback chain continues to the next provider, with the failure noted in data_notes

### Requirement: Cross-border priced samples from open price data
The system SHALL provide cross-border priced samples for grocery/food categories from the Open Prices public API (openfoodfacts/open-prices, data under ODbL), returning the crowdsourced retail price with its collection date and ODbL attribution in price_note, and SHALL NOT present these samples as domestic prices.

#### Scenario: Open Prices returns a dated price
- **WHEN** a cross-border keyword matches Open Food Facts products that have Open Prices records
- **THEN** each sample carries price, currency, collection date and ODbL attribution

#### Scenario: No Open Prices record
- **WHEN** no matched product has a price record
- **THEN** the provider reports unavailability and the fallback chain notes the missing cross-border priced evidence

### Requirement: Borrow decisions documented with red lines
The system SHALL record every borrow decision in docs/data-sources.md with the source project, repository link, license, data freshness, failure degradation strategy and adoption conclusion; methods requiring login state, captcha solving, account pools or TLS-fingerprint impersonation SHALL be recorded as not borrowed with the reason; any self-built part SHALL state the checked candidates and why none covers it.

#### Scenario: Rejected method recorded
- **WHEN** a candidate GitHub project requires login cookies or anti-bot impersonation
- **THEN** docs/data-sources.md lists it as not borrowed with that reason, and no code path uses it
