# 数据源健康矩阵（2026-12-17 全量活体实测）

口径：以代码注册表 `backend/app/sources/registry.py` 为准（36 源），
逐源真实请求验证（热点 `refresh_all(force=True)`、价格源
`probe_price_sources(force=True)`、天气/汇率/节假日真实查询、
Crawl4AI 真实抽取），落库验证 `source_status` + 探活元数据 +
`product_cache`/`evidence`（source+data_time+content_hash）。
实测环境：试用栈 PG（15433），出口经 HTTPS_PROXY。

## 状态分布（36 源）

| 状态 | 数 | 源 |
|---|---|---|
| connected（真请求验证） | 14 | bilibili-popular、hackernews-algolia、weibo-hotsearch、v2ex-hot、sspai-rss、juejin-rank、gh-newsnow、suning、gh-suning-price、gh-smzdm、gh-openprices、frankfurter-fx、holiday-cn、crawl4ai-web |
| available（静态可用/按需探活） | 5 | spider-xhs、marketspider、bilibili-demand、manual-import、open-meteo-weather（真实查询实测通，见下） |
| needs_config | 4 | rsshub、trendradar、douyin-evil0ctal、gh-dailyhot |
| needs_key | 4 | taobao-affiliate、jd-union、pdd-ddk、shopme |
| needs_license | 1 | alibaba-1688-api |
| needs_login | 1 | taobao-1688 |
| not_configured | 2 | sorftime、zoodata |
| failed（反爬/登录墙，如实保留） | 5 | 36kr-rss、zhihu-hot、jd-search、pdd-search、smzdm（直连） |

## 逐源实测证据（2026-12-17）

### 热点源（refresh_all 真请求）

| 源 | 结果 | 条数 | 延迟 | 样本/根因 |
|---|---|---|---|---|
| bilibili-popular | connected | 10 | 3478ms | B站热门视频标题/播放 |
| hackernews-algolia | connected | 10 | 3606ms | HN front page |
| weibo-hotsearch | connected | 20 | 4180ms | 微博热搜含热度 |
| v2ex-hot | connected | 10 | 3291ms | V2EX 热门 |
| sspai-rss | connected | 10 | 4079ms | 少数派 RSS |
| juejin-rank | connected | 15 | 3895ms | 掘金综合榜 |
| gh-newsnow | connected | 120 | 3204ms | 头条/百度/抖音/财经/知乎聚合 6 路由 |
| 36kr-rss | failed | 0 | 4070ms | WAF 验证挑战假 200（结构校验拦截，不绕过） |
| zhihu-hot | failed | 0 | 3973ms | API 401 需登录（NewsNow 聚合已覆盖知乎榜） |
| rsshub | needs_config | — | — | 未自托管；SMZDM 好价已由 gh-smzdm 公共实例覆盖 |
| trendradar | needs_config | — | — | 未部署（与 NewsNow 功能重叠，优先级低） |
| douyin-evil0ctal | needs_config | — | — | 默认关（条款灰区；抖音榜已由 NewsNow 覆盖） |
| gh-dailyhot | needs_config | — | — | 公共演示实例本机出口不可达；自托管后启用 |

### 价格/需求源（probe 真探活，关键词「宠物用品」）

| 源 | 结果 | 条数 | 说明 |
|---|---|---|---|
| gh-suning-price | connected | 3（探活口径） | DS 公开价接口带价（直测「宠物喂食器」5/5 带价） |
| gh-smzdm | connected | 3 | **本轮修复**：原 4 个公共 RSSHub 实例全断连/503，新增实测可用实例 rsshub.ktachibana.party 置首位后复测通（霍曼喂食器 ¥402.3 等） |
| suning | connected | 3 | SSR 标题集（价格异步加载，price=null 明示） |
| gh-openprices | connected | 1 | **本轮修复**：①检索排序前列多为无价长尾条码，查价候选 5→10；②探活词改食品词 nutella（通用词「宠物用品」不在食品覆盖内会误判故障并污染负缓存），新增 provider.probe_keyword 机制 |
| bilibili-demand | available（直测通） | — | search/all/v2 需求证据真请求成功 |
| open-meteo-weather | available（直测通） | 1 | 杭州真实预报返回（地理编码+current+daily） |
| frankfurter-fx | connected | 5 币种 | **本轮新接**：USD→CNY 6.7118（ECB 2026-12-16），延迟 1784ms，带 content_hash 落库 |
| holiday-cn | connected | 39 天 | **本轮新接**：2026 年节假日 39 条（jsDelivr 双源），延迟 745ms |
| crawl4ai-web | connected | 3（探活缓存） | 见 Crawl4AI 节 |
| taobao-affiliate / jd-union / pdd-ddk | needs_key | — | 行动卡见下 |
| shopme | needs_key | — | 服务端关闭免 Key（401）；行动卡见下 |
| alibaba-1688-api | needs_license | — | 企业认证后填 env；行动卡见下 |
| sorftime / zoodata | not_configured | — | 行动卡见下 |
| jd-search / pdd-search / smzdm（直连）/ taobao-1688 | failed/needs_login | — | 风控/签名/登录墙，不绕过；替代路线：联盟 API + 苏宁 DS + SMZDM RSSHub + Crawl4AI 白名单抽取 |

### 落库验证

- `source_status` 逐源状态/条数/延迟均来自本轮真请求写入。
- 热点证据 `evidence.record_json`：**本轮修复**——旧记录缺
  `source`/`content_hash`（仅 platform+ts）；刷新路径现统一补齐
  source+data_time+fetched_at+content_hash（sha256），复测新记录
  三字段齐全。
- 价格样本落 `product_cache`（suning 75、gh-suning-price 74、
  gh-smzdm 22、gh-openprices 3、web/crawl4ai 4、frankfurter-fx 1、
  holiday-cn 1、weather 1 条缓存记录）。

## Crawl4AI 验证（本轮真装包）

- 装包：`.venv/bin/pip install "crawl4ai>=0.6.0,<1.0"` → crawl4ai
  0.9.6；`crawl4ai-setup` 下载 Chromium（chromium-1259，681MB
  缓存）；`--with-deps` 阶段在本机长时间无进展，浏览器本体已就绪
  且可启动，故终止 setup 后直接验证（系统依赖已满足）。
- 本轮修复三处（均为真实阻断）：
  1. **代理隧道**：Chromium 直连/带鉴权代理均
     `ERR_TUNNEL_CONNECTION_FAILED`（curl/httpx 同代理正常）。
     修复：BrowserConfig 显式传 proxy_config（env 解析凭据、
     IPv4 优先）；新增 `CRAWL4AI_PROXY_URL` 覆盖，指向本地链式
     代理 `tools/crawl4ai-chain-proxy.py`（无鉴权→上游鉴权
     CONNECT 转发，本机实测 200）。
  2. **SSRF DNS 误杀**：fake-IP 代理 DNS（198.18.0.0/15）使全部
     公开域名本地解析为假 IP 被拒。修复：配置代理且解析全为
     198.18/15 时跳过本地 DNS 复核（白名单+字面地址门不变，
     真实解析在代理侧）。
  3. **抽取选择器覆盖**：通用 schema 漏 `article.product_pod`
     类卡片。修复：baseSelector 增补 article/product_pod/
     goods-card 等形态。
- 白名单（trial.env 已配置）：`suning.com,smzdm.com,sspai.com,
  books.toscrape.com`；搜索模板苏宁搜索页；超时 60s。
- 三站抽取结果（真实抓取，证据带 source+fetched_at+content_hash，
  truth_tier=web_extracted 待核验）：
  - books.toscrape.com（公开电商沙盒）：20 条商品卡抽取成功
    （£ 价格非 CNY 口径，price_cny=null 如实明示），页哈希
    43e722ca…，置信度 0.4（结构化无价）。
  - sspai.com：抓取+刮取成功（12.9s），非商品页抽取 0 条
    （schema 无商品卡，诚实空结果，页哈希落库）。
  - search.suning.com：抓取成功（33s）但页面含验证码标记且
    商品卡未抽出 → captcha_wall 如实拒绝（不破解）；苏宁价格
    主线仍走 DS 公开价接口（connected），抽取层作补充路线。
  - smzdm.com 首页：60s 超时（页面重+代理慢）；好价主线走
    gh-smzdm RSSHub 路由（connected）。
- 探活：crawl4ai-web connected（搜索抽取真跑 5 条样本）。

## 需要用户注册的源（行动卡，不伪造）

| 源 | 注册地址 | 需填 env | 接通后补齐 |
|---|---|---|---|
| 淘宝联盟 | pub.alimama.com 注册应用+推广位 | TAOBAO_APP_KEY / TAOBAO_APP_SECRET / TAOBAO_ADZONE_ID | 淘宝/天猫券后价、近30天销量、佣金（选品价格主源） |
| 京东联盟 | union.jd.com 注册应用 | JD_APP_KEY / JD_APP_SECRET | 京东商品价/销量（关键词权限未批自动降级精选） |
| 多多进宝 | jinbao.pinduoduo.com 注册应用 | PDD_CLIENT_ID / PDD_CLIENT_SECRET / PDD_PID | 拼多多券后拼单价/销量/佣金率 |
| 1688 官方 API | open.1688.com 企业认证（营业执照/个体户） | ALIBABA_1688_APP_KEY 等（见 affiliate_1688.py） | 批发供应价（利润测算成本侧真实化） |
| Sorftime | open.sorftime.com 免费 Account-SK | SORFTIME_KEY | Amazon/Walmart/TikTok Shop/Shopee/TEMU 跨境商品数据 |
| Shopme | 邮件 navi@shopmeagent.com 申请 Key | SHOPME_API_KEY | 淘宝/天猫/小红书补充搜索（来源不透明，仅补充源） |
| RSSHub 自托管 | docker compose 自托管或本机部署 | RSSHUB_BASE_URL | 知乎/36氪/SMZDM 等路由稳定化（公共实例可用性波动） |
| DailyHotApi 自托管 | 官方镜像 imsyy/dailyhot-api | DAILYHOT_BASE_URL | 热点冗余源 |
| 连接器级（domestic_mcp 注册表） | 高德开放平台 / 快递100 / 和风天气 | 各 MCP key（见 connectors/domestic_mcp.py） | 地理编码、快递轨迹、天气冗余 |

## 新源候选清单（借用铁律调研，优先级排序）

| 优先级 | 候选 | 许可证/活跃度 | 契合度 | 接入成本 | 补齐缺口 | 本轮处置 |
|---|---|---|---|---|---|---|
| P0 | Frankfurter 汇率（lineofflight/frankfurter） | 开源，ECB 数据，免密钥无配额，2026 活跃 | 高：跨境价格换算刚需 | 低（公开 API） | Open Prices 等外币样本此前无法换算 | **已接通**（connectors/fx.py，备用 ExchangeRate-API open） |
| P0 | holiday-cn 节假日（NateScarlet/holiday-cn） | MIT，持续更新，jsDelivr 分发 | 高：大促排期/物流时效/排班 | 低（公开 JSON） | 经营日历此前无真实源 | **已接通**（connectors/holiday_cn.py） |
| P1 | GDELT 全球新闻 API | 免费公开 API（限速 1 次/5s，实测 429 需节流） | 中：跨境舆情/品牌事件佐证 | 低（公开 API+节流） | 评论舆情/跨境事件证据 | 登记待接（加 5s 节流+缓存） |
| P1 | RSSHub 自托管（DIYgod/RSSHub） | AGPL-3.0 独立服务，46k+ stars | 高：SMZDM/知乎/36氪路由稳定化 | 中（部署服务） | 公共实例波动（本轮 SMZDM 即因此断） | 行动卡（用户 Mac/服务器部署后填 RSSHUB_BASE_URL） |
| P2 | omkarcloud/amazon-scraper | MIT，2026 活跃，本地服务 | 中：Amazon 商品/评论（跨境竞品） | 中（自托管服务，抓取合规风险自担） | Sorftime 之外的跨境竞品路线 | 登记评估（优先 Sorftime 官方注册路线） |
| P2 | filtalgo/Filtmall-Shopping-Skill | Apache-2.0，2026-12 发布 | 中：免注册比价（单一平台自有商品） | 低（公开协议） | 国内比价补充 | 登记观察（平台中立性/覆盖面待验） |
| P3 | 苏宁网盟官方 API | 官方 API，需注册 | 中 | 中（注册） | 苏宁带价官方化 | 登记（DS 公开接口已覆盖，优先级低） |
| 拒绝 | cn-scraper-mcp / taobao_mcp 等登录态采集 | MIT 等 | — | — | — | 红线拒绝（登录 Cookie/指纹伪装），维持既有结论 |

## 文档与代码差异（以代码为准）

- docs/data-sources.md 覆盖矩阵 32 行（含已摘除 MediaCrawler
  记录行）；代码注册表本轮 36 源（新增 frankfurter-fx、
  holiday-cn；crawl4ai-web 此前已在代码、文档矩阵未单列）。
- 文档称 gh-smzdm「已接入真跑」：2026-12-17 实测时已因公共
  实例全断而 broken，本轮修复后恢复 connected。
- 文档称 gh-openprices「已接入真跑 1 条」：实测时因检索排序
  变化+探活词不匹配而 failed，本轮修复后恢复。
- 连接器级 domestic_mcp 注册表另有高德/快递100/和风等
  needs_key 条目，不在 sources 注册表内（已在行动卡登记）。
