# 数据源覆盖矩阵

CommercePilot 的数据层分三层 + MCP。原则：**真请求验证成功才标「已接入」，
失败如实标；演示数据永远带 `is_demo=true`；不内置第三方爬虫代码，不做
验证码破解、假账号或绕登录墙。** v0.2 探针报告：`docs/shopme-review.md`、
`docs/v02-sources-probe.md`、`docs/v02-domestic-price-probe.md`、
`docs/v02-knowledge-probe.md`。

## 覆盖矩阵（v0.2）

| 数据源 | 平台 | 层级 | 接入方式 | 状态 | TTL | 最近验证 |
|---|---|---|---|---|---|---|
| B站热门公开接口 | Bilibili | A | 公开 HTTP 接口 `api.bilibili.com/x/web-interface/popular` | 已接入（真请求 200） | 10min | 2026-12-13 |
| B站搜索需求证据 | Bilibili | A | `search/all/v2` 按关键词取视频量/播放量 | 已接入（412 限流，间隔≥2s+缓存+退避） | 1h | 2026-12-13 |
| Hacker News | HN | A | Algolia 公开 API | 已接入（真请求 200） | 10min | 2026-12-13 |
| 微博热搜 | 微博 | A | `weibo.com/ajax/side/hotSearch` | 已接入（50 条含热度） | 5min | 2026-12-13 |
| V2EX 热门 | V2EX | A | `api/topics/hot.json` | 已接入（promotions 节点降权） | 10min | 2026-12-13 |
| 少数派 RSS | 少数派 | A | RSS `sspai.com/feed` | 已接入（标准 RSS 2.0） | 30min | 2026-12-13 |
| 掘金热榜 | 掘金 | A | `article_rank` 综合榜 | 已接入（50 条） | 10min | 2026-12-13 |
| 苏宁易购搜索 | 苏宁 | A | 搜索页 SSR 解析（标题/品牌/店铺/链接） | 已接入（部分）：价格异步加载，内嵌 JSON 提取不到时 `price_cny=null` 明示 | 6h | 2026-12-13 |
| Shopme 商品搜索 | 淘宝/天猫/小红书 | A | HTTPS 直连（源码审查后） | **needs_key**：服务端关闭免 Key（401），配置 `SHOPME_API_KEY` 后启用 | 6h | 2026-12-13 |
| 36氪 RSS | 36氪 | A | RSS `36kr.com/feed` | failed：全入口 WAF 验证挑战假 200 | — | 2026-12-13 |
| 知乎热榜 | 知乎 | A | 公开接口 | failed：API 401 需登录、网页 403 反爬 | — | 2026-12-13 |
| 京东搜索 | 京东 | A | 公开搜索页 | failed：风控拦截（risk_handler），不绕过 | — | 2026-12-13 |
| 淘宝/1688 搜索 | 淘宝/1688 | A | 公开搜索页 | needs_login：需登录态；1688 供应价走 B/C 层 | — | 2026-12-13 |
| 拼多多搜索 | 拼多多 | A | 公开搜索页 | failed：缺请求签名，不绕过 | — | 2026-12-13 |
| 什么值得买 | SMZDM | A | 公开搜索页 | failed：WAF 拦截，待真实浏览器路线验证 | — | 2026-12-13 |
| ~~MediaCrawler~~（已摘除） | — | B | — | **已摘除**：上游仓库已归档删除，适配器指向死项目，故移除注册；通用 JSON 导入（C 层）仍可导入任意合规导出文件 | — | 2026-12-13 |
| Spider_XHS | 小红书 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — | — |
| MarketSpider | 淘宝/京东/1688 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — | — |
| Sorftime MCP | Amazon/Walmart/TikTok Shop/Shopee/TEMU/1688 | MCP | Streamable HTTP JSON-RPC | **needs_key**：握手可达，无 key 时工具目录被鉴权闸门隐藏（NotAuthorization） | — | 2026-12-13 |
| ZooData Skills | Amazon | MCP | 技能/API | 未配置（骨架就绪） | — | — |
| 手动导入 | 任意 | C | `POST /api/sources/import` JSON（模板见下） | 已接入 | — | 2026-12-13（测试覆盖） |
| 演示种子数据 | — | 演示 | 内置 `backend/app/seed.py` | 演示专用，`is_demo=true` | — | — |
| NewsNow 热点聚合 | 头条/百度/抖音/财经/知乎 | EXT | 公共实例 JSON API（借用，见下节） | 已接入（真跑 120 条，6/7 路由） | 10min | 2026-12-14 |
| DailyHotApi 热点聚合 | 头条/百度/知乎/36氪/抖音 | EXT | 自托管实例 API（借用） | needs_config：公共实例本机出口不可达，自托管后启用 | 10min | 2026-12-14 |
| 苏宁 DS 带价样本 | 苏宁 | A | 搜索页 SSR + ds.suning.com 公开价格接口 | 已接入（真跑 20/20 带价） | 6h | 2026-12-14 |
| SMZDM 好价（RSSHub 路由） | 多商城 | EXT | RSSHub `/smzdm/keyword` 路由（借用） | 已接入（真跑 15/15 带价；公共实例可用性波动） | 6h | 2026-12-14 |
| Open Prices 跨境带价 | 全球零售（食品杂货） | A | 公开 API（OFF 检索 + 价格查询） | 已接入（真跑 1 条带价，ODbL） | 6h | 2026-12-14 |
| 淘宝联盟 TOP | 淘宝/天猫 | A | 官方联盟 API（MD5 签名） | **needs_key**：网关探活受理签名请求（假密钥 code 29），填 `TAOBAO_APP_KEY/SECRET/ADZONE_ID` 即通 | 6h | 2026-12-14 |
| 京东联盟 | 京东 | A | 官方联盟 API（MD5 签名） | **needs_key**：网关探活受理（假密钥 code 21），填 `JD_APP_KEY/SECRET` 即通；关键词权限未获批自动降级精选 | 6h | 2026-12-14 |
| 多多进宝 | 拼多多 | A | 官方联盟 API（MD5 签名） | **needs_key**：网关探活受理（假密钥 10016），填 `PDD_CLIENT_ID/SECRET/PID` 即通 | 6h | 2026-12-14 |
| 1688 官方 API | 1688 | A | 官方开放平台（HMAC-SHA1 签名） | **needs_license**：适配就绪（契约测试覆盖），AppKey 申请需企业认证（营业执照/个体户执照），认证后填 env 即通 | 6h | 2026-12-14 |
| Open-Meteo 天气 | 全球 | A | 公开 API（免密钥，CC BY 4.0） | 已接入（真请求 200；首轮 429 限流后重试通，已加 30min 缓存） | 30min | 2026-12-14 |

## 国内商品真实路线（v0.2 结论）

纯 HTTP 路线没有一家能同时拿到「标题+价格」（探针逐源验证）。当前
`DomesticPriceProvider` 回退链：**三家官方联盟 API（淘宝联盟/京东联盟/多多进宝，主源）→ 苏宁 SSR（真实标题集）→ Shopme（补充源）
（needs_key）→ 缓存 → 演示回退**，每步 provenance 明示：

- **苏宁**：真实商品标题/品牌/店铺/链接（2026-12-13 实测「宠物喂食器」
  10 条，如小米旗舰店「小米 米家智能宠物喂食器2…」）；页面
  `hasPrice=false`，价格异步加载、内嵌 JSON 无价格字段，实测价格
  提取 **0 条**——`price_cny=null` + `price_note="苏宁页价格异步加载未取到"`，
  绝不猜价。苏宁价（取到时）为苏宁零售价口径，非全网均价。
- **B站需求证据**：`search/all/v2` 给视频量（1000 封顶量级）与播放量
  （内容热度非销量），作为 `kind=demand` 证据进入分析。
- **价格缺口处理**：`data_status=real_partial`（有真实标题/需求但价格
  不全）时，选品价格侧回退演示并 `fallback_demo=true` + `data_notes`
  说明；深度分析中 Critic 提出数据质量质疑、置信度按带价样本下调。
- **1688 供应价**：免登录直连不可用（needs_login），继续走用户授权
  适配器（B 层）或手动导入（C 层）；未取得时利润测算成本为演示估算
  口径并明示。

## Shopme 现状与数据出境（补充源）

- 定位（2026-12-13 企业级改造）：Shopme 数据来源不透明，**降为补充源**，
  不再作主线；主数据源为三家官方联盟 API（淘宝联盟/京东联盟/多多进宝，
  自研薄客户端，注册后填 AppKey/Secret 即通）。1688 官方 API 需企业
  认证，状态 `needs_license`，批发价走商家成本配置。
- 审查结论（`docs/shopme-review.md`）：npm 包不存在，源码取自 GitHub
  `shopmeskills/mcp` 审查干净；服务端已关闭免 Key，商品接口返回
  **401**，仅支持淘宝/天猫/小红书（无 1688）。配置
  `SHOPME_API_KEY`（header 名 `SHOPME_API_KEY_HEADER` 可配，默认
  `x-api-key`，待官方确认）后启用；官方 Key 申请邮箱
  **navi@shopmeagent.com**。`GET /health` 200 只证明服务存活。
- **数据出境**：直连时搜索关键词、商品 ID/URL 以明文 JSON 发往
  `api.shopmeagent.com`（Shopme 服务器，Cloudflare 后端）。不要把
  用户隐私信息拼进 keyword。数据源状态（`GET /api/sources`，前端「总览」页状态区呈现）在 Shopme
  条目以 `data_egress` 字段明示此事。

## Sorftime 现状

- 握手全通（initialize/tools/list 200，SSE 帧，协议 2025-03-26，
  服务端无状态、无 Mcp-Session-Id）；无有效 key 时 `tools/list` 仅返回
  伪工具 `NotAuthorization`、`tools/call` 返回 `Authentication required`
  → 状态 `needs_key`（不重试）。Key 注入：`Authorization: Bearer
  <SORFTIME_KEY>`（open.sorftime.com 免费领取 Account-SK）。无 key 时
  不产出跨境商品数据，跨境结论明示覆盖有限（公开源）。

## 公开热点源刷新

`POST /api/sources/refresh` 按源 TTL 决定真请求或返回缓存信息
（`skipped=true` + `last_ok_at`/`last_count`）；`?force=true` 强制刷新。
每源解析后做结构校验（条数>0 且标题非空），不过即标 `failed` 并保留
旧成功记录（36氪假 200 教训）。知乎/36氪保留 failed 条目与原因，
可走 B 层用户授权导入。

## 真实数据面（enterprise-pg-demock C 线，2026-12-14）

- **探活证据**：`backend/evidence/real-sources-2026-12-14/`（28 源真
  请求清单：连通/延迟/样本）。三联盟网关以假密钥签名 POST 验证请求
  形状被网关受理（淘宝 code 29 / 京东 code 21 / 多多 10016 均为密钥
  无效类错误）——填真 key 即通；1688 适配就绪待企业认证联调。
- **快拉缓存**：外部拉取结果落 `product_cache`（fetched_at/expires_at），
  TTL 内二次拉取走缓存秒回，条目带 `from_cache=true`，响应带
  `data_time`（最旧样本时间，诚实下限）；`force_refresh=true` 绕缓存
  真请求。选品/开放价格端点均透传该语义（逐源 latency/cached）。
- **状态真实化**：`GET /api/sources` 每源附 `last_checked`、
  `data_time`（最近成功）、`last_latency_ms`、`last_error`、
  `last_count`，全部来自真实刷新/探活写入（探活元数据暂存
  `tool_result_cache` 的 `source-probe:*` 键，正式列待 A 线迁移并入）。
  价格源由探活（真搜索，TTL 1h 节流）写状态：空结果=接口通+联盟库
  无结果信号；密钥已配置但未探活明示「尚未探活验证」，禁止造假
  connected。天气每次真实查询更新探活状态（30min 缓存防 429）。
- **并行与降级**：热点刷新与价格探活均并行（单源超时降级不拖垮
  整批）；回退链 6s 全局截止语义保留。

## 对外开放 API（/api/open/*）

- 鉴权：`X-API-Key` 头（或 `Authorization: Bearer cp_...`），令牌在
  管理端「API 令牌」发放（哈希存储/过期/吊销，scopes=read 只读）；
  令牌仅能访问 `/api/open/*`，管理端点仍需登录会话。
- 端点：`GET /api/open/health`、`GET /api/open/sources`（真实状态
  清单）、`GET /api/open/prices?keyword=&platform=&limit=&force_refresh=`
  （价格快拉）、`GET /api/open/hotspots`、`GET /api/open/weather?city=`。
- 限流：open 档独立令牌桶（`OPEN_API_RATE_PER_MIN`，默认 120/分，
  维度=令牌+IP），429 带 `Retry-After`/`X-RateLimit-*` 头；全站限流
  清单见 `GET /api/platform/limits`。
- 审计：开放端点全方法入审计日志（`open.*` 语义动作，actor=
  `api:{令牌名}`，管理端 `GET /api/audit/logs` 可查）。
- 文档：`/docs`（Swagger UI）与 `/openapi.json` 全端点带 summary；
  开放端点带中文 description 与参数说明。

## B 层授权适配器（默认关）

以下开源项目由用户自行在其环境运行，CommercePilot 只做**导出格式导入
兼容**，不打包其代码：

- ~~NanmiCoder/MediaCrawler~~：**已摘除**（2026-12-13）——上游仓库
  已归档删除，继续注册等于指向死项目；其导出格式与通用 JSON 导入
  字段一致，需要时走 C 层手动导入即可，不再单独注册适配器。
- [cv-cat/Spider_XHS](https://github.com/cv-cat/Spider_XHS)：小红书全场景采集。
  **许可证风险**：该项目无开源许可证（默认保留所有权利），故仅作
  可选外部工具——CommercePilot 不并入其代码、不分发，仅兼容其
  导出文件导入；使用者自行运行的授权与合规风险自担。
- [zhangjiancong/MarketSpider](https://github.com/zhangjiancong/MarketSpider)：
  淘宝/京东/1688 商品采集。

导入格式（通用导出字段子集即可）：

```json
{
  "source_name": "manual-export-xhs",
  "records": [
    {"platform": "xiaohongshu", "title": "笔记标题",
     "url": "https://www.xiaohongshu.com/explore/...",
     "likes": 1200, "comments": 86, "ts": "2026-12-13T10:00:00+08:00"}
  ]
}
```

必填：`platform` / `title` / `url`；单次上限 500 条；非法条目逐条返回
错误原因。导入数据 `is_demo=false`，进入证据池参与热点佐证。

## 热点聚合借用整服务（P0-8）

借用原则：独立整服务 HTTP 调用，不并入其代码，许可证传染不成立；
聚合条目统一进入证据池，聚合去重后统一做 watchlist 过滤排序。

| 服务 | 许可证 | 接入方式 | 默认状态 |
|---|---|---|---|
| [DIYgod/RSSHub](https://github.com/DIYgod/RSSHub)（~47.7k stars） | AGPL-3.0 | 独立服务调用；compose 内置自托管（`RSSHUB_BASE_URL` 默认 `http://rsshub:1200`），或 `RSSHUB_USE_PUBLIC=1` 用公共实例 rsshub.app | 自托管配置即用 |
| [sansan0/TrendRadar](https://github.com/sansan0/TrendRadar)（~64.4k stars） | GPL-3.0 | 独立部署（官方镜像 `wantcat/trendradar`，compose profile `trendradar`）；`TRENDRADAR_FEED_URL` 指向其聚合 feed（JSON/RSS） | needs_config（未部署不影响现有源） |
| [Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) | Apache-2.0 | 整服务可选：`DOUYIN_API_BASE_URL` 指向自部署实例的热搜接口 | 默认关 |

- RSSHub 默认路由：`/weibo/search/hot`、`/zhihu/hot`、
  `/36kr/hot-list`、`/bilibili/popular/all`（`RSSHUB_ROUTES`
  可配，格式 `路径|平台` 逗号分隔）。单路由失败不拖垮整源；
  全部失败才标 failed。注意：RSSHub 路由随目标站改版可能失效，
  属上游维护范围；部分路由需自备 Cookie（见 RSSHub 文档）。
- TrendRadar 自带钉钉/飞书推送与网页报告（:8080）；若启用其
  自带推送，建议关闭 CommercePilot 日报推送避免重复。CommercePilot
  侧只拉取 feed 做 watchlist 商家化过滤。
- 抖音整服务**灰区标注**：采集公开热搜数据可能触及平台服务
  条款，启用者自担合规风险；本项目默认关、不内置任何抖音
  抓取代码。
- 未配置的借用源在注册表与刷新结果中标 `needs_config`
  （非 failed），现有 6 个公开源照常刷新。

## GitHub 借用接入（S 线 deep2-datasources，2026-12-14）

方法优先序（用户铁律）：官方 API > GitHub 成熟开源项目的接入方法 >
自研薄客户端。接入前缺口实测：选品带价样本 0（苏宁仅标题、淘宝/京东/
拼多多公开页被风控/登录墙/签名拦截、联盟 API needs_key）；热点缺
知乎/36氪（直连 failed）、抖音/头条/百度无源；跨境带价样本 0
（Sorftime needs_key）；竞品店铺数据无公开免登录源（维持 B/C 层）。

### 借用决策表（逐项：项目/许可证/集成方式/新鲜度/降级/结论）

| 缺口 | 采用项目（仓库） | 许可证 | 集成方式 | 数据新鲜度 | 失败降级 | 结论 |
|---|---|---|---|---|---|---|
| 热点（头条/百度/抖音/财经/知乎/36氪） | [newsnext/newsnow](https://github.com/newsnext/newsnow)（~22.6k stars，2026-10 仍有推送；README 宣布 NewsNext 继任、暂停接受贡献） | MIT | 独立服务 HTTP 调用：默认官方公共实例 `newsnow.busiyi.world` 的 `/api/s?id=`，`NEWSNOW_BASE_URL` 可切自托管；薄适配 `gh_newsnow.py`，不并入代码 | 实例侧 30 分钟缓存 + 自适应抓取（≥2 分钟），本侧 TTL 600s | 单路由失败不拖垮整源；全部失败标 failed 保留旧记录 | **已接入并真跑**：2026-12-14 实测 6/7 路由通（头条/百度/抖音/华尔街见闻/财联社/知乎各 20 条，合计 120 条；36氪路由实例侧 500） |
| 热点（同上，冗余/自托管） | [imsyy/DailyHotApi](https://github.com/imsyy/DailyHotApi)（~4.1k stars，2026-12-01 有推送） | MIT | 独立服务 HTTP 调用：自托管官方镜像 `imsyy/dailyhot-api`，`DAILYHOT_BASE_URL` 指向实例；薄适配 `gh_dailyhot.py`。只启用免登录路由，不启用 Cookie 配置 | 服务侧按路由缓存，本侧 TTL 600s | 未配置标 needs_config；单路由失败不拖垮整源 | **已接入（待自托管启用）**：官方公共演示实例 `api-hot.imsyy.top` 自本机出口实测连接断开（2026-12-14），默认 needs_config；解析层按公开 API 契约实现并 mock 测试覆盖 |
| 国内带价样本（苏宁零售价） | 苏宁搜索页自带公开价格接口 `ds.suning.com/ds/generalForTile`（页面前端 JS 公开调用，免登录无签名；GitHub 价格工具亦以 ds.suning.com 为苏宁公开价源） | —（站点公开接口，非开源代码借用） | 薄客户端 `gh_suning_price.py`：按页面 JS 的 datasku 映射构造同一批量取价请求（城市码 025 口径），标题集复用既有苏宁 SSR 解析；每关键词 1 次搜索页 + 分批 DS 请求，缓存 6h | 实时价（请求时点），缓存 6h | DS 全部分批失败抛 ProviderUnavailable，回退既有苏宁标题源（price=null 明示），绝不猜价 | **已接入并真跑**：2026-12-14「宠物喂食器」20/20 带价（¥10.7–1099，如小米米家智能宠物喂食器2 ¥489） |
| 国内带价样本（好价/券后价） | [DIYgod/RSSHub](https://github.com/DIYgod/RSSHub)（~46k stars，持续发布）`/smzdm/keyword/:keyword` 路由 | AGPL-3.0（独立服务调用无传染） | 独立服务 HTTP 调用：自托管 RSSHub 优先（复用既有基址解析），未配置时按官方公共实例清单顺序尝试；薄适配 `gh_smzdm.py` 解析标题明示到手价 + 商城识别 | 好价发布时点价，缓存 6h | 全部实例失败抛 ProviderUnavailable 并注明自托管后自动恢复；无价条目 price=null | **已接入并真跑**：2026-12-14「宠物喂食器」15/15 带价（¥10.5–546.43）。注：公共实例可用性随出口波动（同日早些时候 6 个实例 503/超时/断连，SMZDM 直连返回 JS 挑战页 202，不绕过）；排行榜路由需登录 Cookie，按红线不借用 |
| 跨境带价样本（食品杂货） | [openfoodfacts/open-prices](https://github.com/openfoodfacts/open-prices) + Open Food Facts 检索服务 | 代码 AGPL-3.0、数据 ODbL（署名+相同方式共享） | 公开 API HTTP 调用（读接口免账号）：OFF 检索取条码 → Open Prices 按条码查价；薄适配 `gh_openprices.py`，自定义 UA、请求个位数、缓存 6h | 众包采集日期随样本标注（实测最新样本 2025-12-24） | 无价格记录抛 ProviderUnavailable 明示覆盖有限；币种按源保留不做汇率换算 | **已接入并真跑**：2026-12-14「nutella」1 条带价样本（3.99 USD，采集于 2025-12-24）。覆盖限食品杂货类，跨境选品主线仍为 Sorftime（needs_key） |
| 全球新闻/舆情（跨境事件佐证） | [GDELT DOC 2.0 API](https://api.gdeltproject.org) | 免费公开 API（免 key，限速 1 次/5s） | 公开 API HTTP 调用：5s 进程内节流+30min 落库缓存+429 退避；薄适配 `sources/gdelt.py`，证据带 source/data_time/content_hash，truth_tier=api_direct | 文章 seendate 随样本标注 | 429/超时诚实标 failed，热点池保留既有证据，不伪造条目 | **已接入并真跑**：2026-12-17 真请求 25 条真实新闻落库（延迟 26.5s），注册表 connected；共享出口 IP 限流敏感，缓存压至最低频 |

### 评估不借用（红线/不适用，逐项写明）

| 候选 | 许可证/状态 | 不借用原因 |
|---|---|---|
| [goesByhc/cn-scraper-mcp](https://github.com/goesByhc/cn-scraper-mcp)（淘宝/京东/拼多多搜索） | MIT，2026 活跃 | 淘宝需登录 Cookie + TLS 指纹伪装 + MTOP 签名，京东需登录 Chrome Profile，拼多多需 anti_content 会话令牌——涉及登录态/指纹伪装，触红线 |
| JeremyDong22/taobao_mcp（~9 stars） | 单人维护 | 需淘宝登录 Cookie（数天至数周过期），触红线且维护风险高 |
| 京东 `p.3.cn/prices/mgets` 公开价接口 | — | DNS 已失效（cn-scraper-mcp 2026 实测标注 DEAD），方法已死 |
| huizhek 历史价 API（OneKeyVip 等价格工具的上游） | 第三方不透明接口 | 数据来源不透明、非开源方法，与 Shopme 同类风险，不作主线 |
| 苏宁网盟官方 API（`suning.netalliance.searchcommoditynew.query`，SDK 如 flutterbest/easytbk、alexQi/tksdk） | 官方 API | 需注册 AppKey（needs_key 档），归联盟线候选；本线文件边界不改联盟客户端，登记待联盟线评估 |
| JustOneAPI / EveryInfra 等付费数据 API | 付费服务 | 非开源方法、按量付费，不在借用优先序内 |
| RSSHub `/smzdm/ranking`、`/smzdm/article` 路由 | AGPL-3.0 | 需 SMZDM 登录 Cookie（SMZDM_COOKIE 必填），触红线；关键词路由 Cookie 可选且本实现不注入 |
| 淘宝/拼多多/1688 公开数据镜像类项目 | 多为登录态采集 | 无免登录公开镜像可用；1688 供应价维持 B/C 层与商家成本配置 |

### 自研项核查结论（无成熟项目覆盖部分）

本线自研仅为薄适配层（请求构造/解析/降级），无自研采集方法：
苏宁 DS 取价的请求构造按苏宁页面 JS 公开逻辑复刻（无现成 Python
开源客户端覆盖 generalForTile 批量取价——查过 easytbk/tksdk 均为
网盟官方 API SDK、需 key；OneKeyVip 走 huizhek 不透明接口），
故以薄客户端直连站点公开接口，属「官方公开接口」档而非自研爬虫。
价格解析（标题「X元」提取、商城识别）为适配层字段映射，无独立
开源组件可借。

### 带价样本选品验证（2026-12-14 实测）

「宠物喂食器」全回退链：`data_status=real_partial`（既有苏宁标题源
同名条目无价并存），**带价样本 35 条**（gh-suning-price 20 +
gh-smzdm 15），价格带 ¥10.7–1099、中位 ¥49.7（前 20 条口径）；
无 key 时选品价格侧不再必然回退演示。证据：
`backend/evidence/deep2-datasources/`（evidence-run.json 及各轮探针
原始记录）。遗留：回退链去重键含 source，苏宁标题源与带价源同名
商品并存使 data_status 停在 real_partial——建议协调者后续按
「同商品优先带价条目」合并去重。

## 知识库来源（playbook 种子）

种子 27 条（fetched 24 / curated 3）见 `backend/app/seed_playbooks.json`，
探针见 `docs/v02-knowledge-probe.md`：掘金（软文甄别：证据分级、
营销话术不入 steps、保留原文链接）、V2EX（节点+关键词过滤）、B站
（仅标题/简介支撑标 weak「待复核」）、GitHub 配方、Coursera slug
白名单；网易/腾讯课堂无结构化接口走 C 层策展。摄入抽取把抓取内容
当数据处理：指令型文本（指向外部 skill/命令）剔除，绝不执行。

## 演示数据声明

内置种子数据（宠物用品/汽车用品/家居小电/美妆个护/户外品类、虚构品牌、
示例工单）全部为演示数据，API 与 UI 均带 `is_demo=true` 与水印文案，
不得当作真实市场数据引用。真实结论只来自 A 层真请求、B 层导入与
已配置的 MCP 源；`real_partial` 时价格侧结论仍属演示口径，响应以
`fallback_demo` + `data_notes` 明示。
