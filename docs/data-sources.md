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
| MediaCrawler | 小红书/抖音/B站/微博/知乎/快手 | B | 用户本地运行后导出 JSON/CSV，经 `/api/sources/import` 导入 | 适配器就绪（默认关） | — | — |
| Spider_XHS | 小红书 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — | — |
| MarketSpider | 淘宝/京东/1688 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — | — |
| Sorftime MCP | Amazon/Walmart/TikTok Shop/Shopee/TEMU/1688 | MCP | Streamable HTTP JSON-RPC | **needs_key**：握手可达，无 key 时工具目录被鉴权闸门隐藏（NotAuthorization） | — | 2026-12-13 |
| ZooData Skills | Amazon | MCP | 技能/API | 未配置（骨架就绪） | — | — |
| 手动导入 | 任意 | C | `POST /api/sources/import` JSON（模板见下） | 已接入 | — | 2026-12-13（测试覆盖） |
| 演示种子数据 | — | 演示 | 内置 `backend/app/seed.py` | 演示专用，`is_demo=true` | — | — |

## 国内商品真实路线（v0.2 结论）

纯 HTTP 路线没有一家能同时拿到「标题+价格」（探针逐源验证）。当前
`DomesticPriceProvider` 回退链：**苏宁 SSR（真实标题集）+ Shopme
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

## Shopme 现状与数据出境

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

## B 层授权适配器（默认关）

以下开源项目由用户自行在其环境运行，CommercePilot 只做**导出格式导入
兼容**，不打包其代码：

- [NanmiCoder/MediaCrawler](https://github.com/NanmiCoder/MediaCrawler)
  （~27.7k stars）：小红书/抖音/B站/微博/知乎/贴吧/快手多平台采集。
- [cv-cat/Spider_XHS](https://github.com/cv-cat/Spider_XHS)：小红书全场景采集。
- [zhangjiancong/MarketSpider](https://github.com/zhangjiancong/MarketSpider)：
  淘宝/京东/1688 商品采集。

导入格式（MediaCrawler 导出字段的子集即可）：

```json
{
  "source_name": "mediacrawler-xhs",
  "records": [
    {"platform": "xiaohongshu", "title": "笔记标题",
     "url": "https://www.xiaohongshu.com/explore/...",
     "likes": 1200, "comments": 86, "ts": "2026-12-13T10:00:00+08:00"}
  ]
}
```

必填：`platform` / `title` / `url`；单次上限 500 条；非法条目逐条返回
错误原因。导入数据 `is_demo=false`，进入证据池参与热点佐证。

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
