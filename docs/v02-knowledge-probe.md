# v0.2 技巧经验知识库 — 来源实测报告

> 实测日期：2026-12-13（本机真实 HTTP 请求，免登录、免 Key，除非另行标注）。
> 目的：为 CommercePilot v0.2「技巧经验知识库」找到真实可达的国内外帖子与课程
> 来源，逐个验证可达性、结构可用性与样例，并沉淀第一批带引用的 playbook
> 种子数据（`backend/app/seed_playbooks.json`）。
> 纪律：只标真请求验证过的结论；被墙/需登录/需签名如实标注；不编造链接。

## 结论速览

| # | 来源 | 可达 | 结构可用 | 需登录 | 接入建议 |
|---|---|---|---|---|---|
| 1 | V2EX 公开 API | ✅ 200 | ✅ JSON（帖子含正文） | 否 | A 层直连，节点白名单过滤 |
| 2a | 少数派 RSS | ✅ 200 | ✅ RSS XML（仅最新 10 条） | 否（搜索需登录） | A 层订阅 + 关键词过滤，电商命中率低 |
| 2b | 掘金公开接口 | ✅ 200 | ✅ JSON（搜索+详情正文 Markdown） | 否 | A 层直连，关键词搜索 + 详情拉取；注意软文甄别 |
| 3 | GitHub awesome-ecommerce-retail-tools | ✅ 200（API） | ✅ README Markdown，配方 1–10 结构清晰 | 否 | A 层直连（Contents API），配方转 playbook |
| 4a | B站搜索接口（all/v2） | ✅ 200 | ✅ JSON（视频元数据+简介） | 否 | A 层直连；详情/分类接口 412，避开 |
| 4b | Coursera 公开目录 API | ⚠️ 部分 | ✅ 按 slug 取课可用；关键词搜索 finder 未实现（405） | 否（目录） | A 层按 slug 白名单拉取，不做全站搜索 |
| 4c | 网易云课堂 study.163.com | ✅ 首页 200 | ⚠️ 旧搜索路径 404，无公开结构化接口 | 课程内容多需登录/付费 | C 层人工策展链接，不直连抓取 |
| 4d | 腾讯课堂 ke.qq.com | ⚠️ 200 但为公告页 | ❌ 无课程结构 | — | 不接入（平台公告状态，仅记录） |
| 4e | 中国大学 MOOC icourse163.org | ✅ 200 | ⚠️ 页面可达，无公开搜索 API 验证 | 部分需登录 | C 层人工策展 |
| 5 | Hacker News Algolia | ✅ 200 | ✅ JSON（搜索+帖子详情+评论树） | 否 | A 层直连，国外来源主力 |

---

## 1. V2EX 公开 API

### 验证记录

| 请求 | 结果 |
|---|---|
| `GET https://www.v2ex.com/api/topics/hot.json` | 200，86 KB，10 条热门帖，含 `title/url/content/node/member/replies` |
| `GET https://www.v2ex.com/api/nodes/all.json` | 200，1385 个节点 |
| `GET https://www.v2ex.com/api/nodes/show.json?name=sidehustle` | 200，节点「副业」146 帖 |
| `GET https://www.v2ex.com/api/topics/show.json?node_name=sidehustle` | 200，最新 10 帖 |
| `GET https://www.v2ex.com/api/topics/show.json?id=1252065` | 200，单帖详情含完整正文 `content` |
| `GET.../nodes/show.json?name=program`（不存在） | 404，响应含 `rate_limit: {used:1, quota:600}`——公开 API 有配额（约 600 次/窗口），接入需做缓存与退避 |

### 与电商/创业/副业相关的节点（实测命中）

| 节点 name | 标题 | 帖数 | 用途 |
|---|---|---|---|
| `sidehustle` | 副业 | 146 | 副业复盘、真实营收分享，节点说明强调 MVP 验证与真实数据 |
| `business` | 商业模式 | 481 | 转行/项目可行性讨论 |
| `meet` | 创业组队 | 697 | 创业组队、股权分配等 |
| `money` | 提钱退休计划 | 4 | 副业点子（量小） |
| `create` / `share` / `qna` | 分享创造/分享发现/问与答 | 4万+/4.8万+/24万+ | 通用池，需关键词过滤 |

未发现名为电商/ecommerce 的专用节点（1385 个节点全量过滤后无命中）；
电商相关内容散落在 `sidehustle`、`business`、`qna`，必须靠关键词过滤，
不能只靠节点。

### 样例帖子（实抓）

- 《距离上次在这个板块发帖总结副业已经过去 310 天，照例回顾下今年的那些副业们》
https://www.v2ex.com/t/1258560 （sidehustle，正文含逐项副业复盘与收益估算）
- 《抖音账号搞了半年才 1000 粉，至今为止 0 变现》
https://www.v2ex.com/t/1252065 （business，正文完整：180 条日更、播放 100–500、
三个自诊断问题——典型的运营诊断素材）
- 《上个站 56 天零收入，这个站 5 天收到第一笔钱》
https://www.v2ex.com/t/1249181 （sidehustle，正文含上线前支付闭环自测细节）
- 《程序员转行拼豆店有搞头没？》https://www.v2ex.com/t/1259034 （business，127 回复）

### 接入建议

- A 层直连：`topics/show.json?node_name=` 拉白名单节点（sidehustle/business/meet），
再用电商关键词（选品/抖店/跨境/1688/亚马逊/独立站/客服/退货…）过滤标题+正文。
- 正文在 `content` 字段，可直接做 playbook 提炼的语料；注意帖子质量参差，
证据等级默认 `weak–medium`，有具体数据与复盘结构的升 `medium`。
- 配额约 600 次/窗口：做本地缓存 + 每节点每轮只拉增量，避免高频轮询。

---

## 2a. 少数派 RSS（sspai.com/feed）

### 验证记录

| 请求 | 结果 |
|---|---|
| `GET https://sspai.com/feed` | 200，`application/xml`，RSS 2.0，10 条最新文章，含 `title/link/description/author/pubDate` |
| `GET https://sspai.com/api/v1/article/search?key=电商` | 200 但 `{"error":3004,"msg":"请登录"}`——站内搜索 API 需登录 |

### 样例（实抓，2026-12-13 当日 feed）

- 《我们购买的设备，真的属于我们吗？一份来自普通消费者的观察报告》https://sspai.com/post/118271
- 《2026 全球主流 AI 大模型实测盘点》https://sspai.com/post/120297
- 《派早报：小米推出多款新品等》https://sspai.com/post/120372

### 结论与接入建议

- RSS 本身结构干净、无需登录，但内容以数码/效率/AI 为主，当日 10 条中
电商实操命中 0 条；适合做「工具/效率」类补充源，不适合做电商技巧主力源。
- 接入方式：A 层 RSS 订阅 + 关键词过滤（电商/开店/选品/运营），命中才入库；
预期命中率低，证据等级默认 `weak`。会员文章（prime）只有摘要，全文需订阅。

---

## 2b. 掘金公开接口（api.juejin.cn）

### 验证记录

| 请求 | 结果 |
|---|---|
| `POST /recommend_api/v1/article/recommend_all_feed`（limit=5） | 200，`err_no:0`，推荐流含 `article_info.title/view_count/digg_count` |
| `POST /search_api/v1/search` 关键词「电商选品」 | 200，19 条结果 |
| `POST /search_api/v1/search` 关键词「跨境电商」 | 200，20 条结果 |
| `POST /search_api/v1/search` 关键词「抖音小店/亚马逊选品/电商客服/独立站」 | 200，均有电商相关命中 |
| `POST /content_api/v1/article/detail`（带 `client_type:2608`） | 200，返回 `article_info.mark_content` 全文 Markdown |
| 同上不带 `client_type` | `err_no:2 参数错误`——详情接口必须带 `client_type` |
| 文章页 `GET https://juejin.cn/post/{id}` | 200，HTML 可达（结构化提取优先走 detail 接口） |

搜索接口请求体（实测可用）：
`{"key_word":"电商选品","id_type":0,"cursor":"0","limit":5,"search_type":0,"sort_type":0,"version":1}`；
文章链接规则：`https://juejin.cn/post/{article_id}`。

### 样例（实抓，含详情正文验证）

| 文章 | 链接 | 阅读 | 正文 |
|---|---|---|---|
| 电商选品避坑指南！Open Claw 1688 店铺搜索 API… | https://juejin.cn/post/7628070767432106024 | 293 | ✅ 6450 字 |
| 电商选品新逻辑：基于淘宝评论 API 的用户需求挖掘… | https://juejin.cn/post/7559481579464146986 | 432 | ✅ 5940 字 |
| 小红书笔记爆了 17 万后，我用 Obsidian + Skill 实现了「一句话选品」 | https://juejin.cn/post/7651862169430065171 | 1023 | ✅ 5373 字 |
| 90%的亚马逊选品还不如算命，AI选品系统发布！！ | https://juejin.cn/post/7616297099106058278 | 299 | ✅ 7036 字（含可复用筛选阈值表） |
| 从 0 到 1 拆解！2025 视频号带货实操攻略… | https://juejin.cn/post/7506060950316318746 | 5225 | ✅ 2297 字 |
| 抖音小店怎么开通？六步教你开通抖音小店… | https://juejin.cn/post/7337115760408805428 | 564 | ✅ 2225 字 |
| 抖音小店开通后怎么做？新手一定要做的八个设置… | https://juejin.cn/post/7233965294837481532 | 474 | ✅ 2183 字 |
| 跨境电商 API 技术指南：1688 工厂货盘智能对接… | https://juejin.cn/post/7537613451268882466 | 559 | ✅ 6654 字 |
| 电商智能客服Agent开发实战… | https://juejin.cn/post/7502258740831436827 | 2602 | ✅ 8983 字 |
| 用Prompt构建AI电商客服… | https://juejin.cn/post/7449360555393990683 | 2133 | ✅ 5681 字 |
| 跨境电商独立站入门教学 | https://juejin.cn/post/7486039613284171803 | 349 | ✅ 1727 字 |
| 独立站提高转化：从这几个技巧开始 | https://juejin.cn/post/7459438947112468495 | 357 | ✅ 1708 字 |

### 结论与接入建议

- 本次实测中**国内帖子类最可用的源**：搜索、推荐、详情三接口全通且免登录，
详情直接给 Markdown 正文，天然适合提炼 playbook。
- 质量风险（必须写进接入规则）：电商类目下软文/引流文占比高（如带
「扫码入群」「领取资料」的话术、夸大倍数宣传）。接入时做三件事：
① 证据分级——有可复用阈值/步骤/代码的 `medium`，纯宣传口号 `weak`；
② 正文里的营销话术不进入 playbook steps；③ 保留原文链接供回溯。
- 接入方式：A 层直连，关键词矩阵（电商选品/跨境电商/抖音小店/亚马逊选品/
电商客服/独立站/1688）定期搜索 → detail 拉正文 → 提炼。

---

## 3. GitHub MeRay-dev/awesome-ecommerce-retail-tools

### 验证记录

| 请求 | 结果 |
|---|---|
| `GET https://api.github.com/repos/MeRay-dev/awesome-ecommerce-retail-tools` | 200，仓库存在，描述为国内电商/零售小工具与 workflow 配方合集 |
| `GET.../contents/` | 200，4 个文件（README.md 28458 字节） |
| `GET.../contents/README.md`（Accept: raw） | 200，全文拉取成功 |
| `raw.githubusercontent.com/.../README.md` 直连 | 本次请求超时（HTTP 000）；走 GitHub Contents API 稳定 |

### Workflow 配方部分结构（实抓，§14，共 10 个配方）

每个配方统一结构：ASCII 流程图（输入→工具链→输出）+ 「栈」一行
（工具组合 + glue 代码量估计）。条目清单：

1. 小红书/抖音选品监控（MediaCrawler + 情感打分 + 主题聚类 + 飞书周报）
2. 1688 找货 + 算利润（1688-cli 过滤 → 利润公式 → Top20 货源 → Shopify 草稿）
3. 拼多多多店铺选品（pdd-caiji GUI → Excel → 价格直方图/爆款识别）
4. 京东竞品价格监控（GitHub Actions 每 6h → 降价 >5% 推送 → 月报）
5. 视频号小店订单 → 自动打单（wx-channels-sdk → 快递100 电子面单 → 回写单号）
6. 抖音直播弹幕互动 + 自动回复（douyinLive → 关键词路由 → 人工转接）
7. 小红书自动发布（Spider_XHS skills + LLM 改写 + 数据回流）
8. 私域客服：微信群 + AI 知识库（mochat SCRM → RAG 客服 → 人工兜底）
9. 评论情感监控（MediaCrawler → SnowNLP/VADER → BERTopic → 负向 >30% 报警）
10. 跨境联动：Amazon 选品 + 1688 找货（amazon_sp_mcp → 1688-cli → 算利润 → 询盘）

另有「选型决策表」（你要做的 → 直接用 → 备注）与 §1–§13 工具清单，
可作为知识库「工具选型」类条目的出处。

### 接入建议

- A 层直连 GitHub Contents API（免登录有速率限制，带 token 更稳），
按 `### 配方 N` 切分转 playbook，`source_type=配方`。
- 配方是策展型经验（无效果数据），证据等级 `medium`；工具链接逐条保留，
并标注「选工具先看最近 commit 是否在 30 天内」这类原文提醒的等价要点。

---

## 4. 课程资源

### 4a. B站公开搜索接口

| 请求 | 结果 |
|---|---|
| `GET https://api.bilibili.com/x/web-interface/search/all/v2?keyword=跨境电商选品` | ✅ 200，`code:0`，video 结果 1000 条，含 `bvid/title/author/play/favorites/duration/description` |
| 同接口关键词「抖音小店开店/亚马逊listing/电商选品1688/电商客服话术」 | ✅ 200，均有命中 |
| `GET /x/web-interface/search/type?search_type=video&...` | ❌ 412（风控页 HTML） |
| `GET /x/web-interface/view?bvid=BV1QVxve3EzM` | ❌ 412（连续 3 次重试均 412） |
| `GET /x/web-interface/popular?ps=3` | ✅ 200（热门接口可用，与既有 A 层一致） |
| `GET /x/web-interface/nav` | 200，`code:-101 账号未登录`，但返回 `wbi_img` 密钥图地址 |

结论：**搜索走 `search/all/v2` 可用且免登录、免签名**（带常规 UA + Referer 即可）；
`search/type` 与 `view` 详情接口在当前出口 IP 下稳定 412，不要依赖；
需要视频详情时用搜索结果里的 `description` 字段兜底，或走 B 层用户授权工具。
WBI 签名密钥可从 `nav` 免登录拿到（`wbi_img.img_url/sub_url`），
若后续要打需签名的接口可走 WBI 流程，但本次 412 与签名无关（风控拦截）。

样例（实抓）：

| 视频 | 链接 | 播放 | 简介要点 |
|---|---|---|---|
| 四种跨境电商选品方法,如何寻找Trending Products | https://www.bilibili.com/video/BV1QVxve3EzM | 48788 | 简介列明 4 法：广告选品/主流平台选品/第三方工具/英文频道 + 关键词趋势核查 |
| 第二节：独立站选品思路… | https://www.bilibili.com/video/BV1kD4y187Yr | 19141 | 独立站选品方法与工具 |
| 完美listing如何编写？亚马逊listing文案撰写和埋词技巧详解！ | https://www.bilibili.com/video/BV14K4y1q7bU | 45428 | Listing 文案与埋词 |
| 亚马逊Listing上架全流程实操 | https://www.bilibili.com/video/BV1w4421S7Gp | 143309 | 上架全流程 |
| AI 自动化选品全流程：搜词、以图搜同款、1688 找货、算利润、问厂… | https://www.bilibili.com/video/BV1Gkxv6QETP | 5084 | 选品流水线 |
| 最常用的电商客服话术都在这 | https://www.bilibili.com/video/BV1Gu411X7YL | 54781 | 客服话术 |
| 抖店新手无货源七天起店1500单的玩法… | https://www.bilibili.com/video/BV1Zrxr61EBY | 31851 | 起店玩法（标题含效果宣称，证据 weak） |

接入建议：A 层直连 `search/all/v2`，按关键词矩阵拉视频元数据；
playbook 提炼只用标题+简介可支撑的要点，无简介的条目标 `evidence=weak`
并注明「需看视频正文复核」；不要把标题里的效果宣称（日销千单等）当证据。

### 4b. Coursera 公开目录接口

| 请求 | 结果 |
|---|---|
| `GET https://api.coursera.org/api/courses.v1?fields=name,slug,description&limit=3` | ✅ 200，返回课程元素数组 |
| `GET.../courses.v1?q=search&query=ecommerce` | ❌ 405 `Routing error: finder 'search' not implemented` |
| `GET.../onDemandCourses.v1?q=search&query=ecommerce` | ❌ 405 同上 |
| `GET.../courses.v1?q=slug&slug=marketing-analytics` | ✅ 200，课程名「Digital Marketing: Customer Engagement Strategy」 |
| `GET.../courses.v1?q=slug&slug=social-media-marketing` | ✅ 200，「Social Media Marketing」 |
| `GET.../courses.v1?q=slug&slug=seo-fundamentals` | ✅ 200，「Google SEO Fundamentals」 |
| `GET.../courses.v1?q=slug&slug=ecommerce` / `digital-marketing` | 404（slug 不存在） |
| 课程页 `https://www.coursera.org/learn/marketing-analytics` 等 | ✅ 200 |

结论：目录 API **只能按 slug 精确取课，不能关键词搜索**（search finder 未实现）。
接入方式：维护电商相关 slug 白名单（人工策展 + API 拉描述校验），
课程页链接用 `https://www.coursera.org/learn/{slug}`。
课程内容本身需登录/付费（Plus 订阅），知识库只引用公开目录描述做
「学习路径」类 playbook，证据 `medium`，并标注需登录学习。

### 4c. 网易云课堂 / 腾讯课堂 / 中国大学 MOOC

| 请求 | 结果 |
|---|---|
| `GET https://study.163.com/` | 200，首页可达（139 KB） |
| `GET https://study.163.com/course/courseSearch.htm?catId=0&search=电商` | 404（旧搜索路径已失效） |
| `GET https://ke.qq.com/` | 200，但返回「腾讯课堂公告」页（4.9 KB），无课程结构 |
| `GET https://www.icourse163.org/` | 200，首页可达 |

结论：三者均无可验证的公开结构化搜索接口；网易云课堂课程多为付费/需登录，
腾讯课堂当前为公告状态。接入建议：**C 层人工策展**——只收录人工确认过的
课程页链接，不做自动抓取；腾讯课堂暂不收录。

### 4d. 官方商家学习中心（补充实测）

| 请求 | 结果 |
|---|---|
| `GET https://school.jinritemai.com/`（抖音电商学习中心） | 200，跳转至 `/doudian/web/home`，可达 |
| `GET https://sellercentral.amazon.com/help/hub/reference/external/G200390640` | 200 但为 JS 应用壳（需启用 JS/登录后渲染），文本抓取拿不到正文 |
| `GET https://help.shopify.com/en/manual/products/details` | 403（机器人拦截） |

结论：抖音电商学习中心可作「开店/类目/保证金」类官方策展出处；
Amazon Seller Central 帮助页与 Shopify Help 在无浏览器环境下拿不到正文，
如需引用走浏览器任务或人工策展，不标「已抓取」。

---

## 5. Hacker News Algolia（国外来源）

### 验证记录

| 请求 | 结果 |
|---|---|
| `GET https://hn.algolia.com/api/v1/search?query=ecommerce&tags=story&hitsPerPage=10` | 200，`nbHits=5944` |
| `GET.../search?query=shopify dropshipping` / `amazon seller listing` | 200，有命中 |
| `GET https://hn.algolia.com/api/v1/items/32976978` | 200，帖子详情 + 119 条评论树 |

### 样例（实抓）

| 帖子 | HN 链接 | 分数/评论 |
|---|---|---|
| Mcmaster.com is the best e-commerce site I've ever used | https://news.ycombinator.com/item?id=32976978 | 1402 分 / 491 评论 |
| What works in e-commerce – A meta-analysis of online experiments | https://news.ycombinator.com/item?id=14602595 | 424 / 84 |
| Best ecommerce UX practices from mcmaster.com | https://news.ycombinator.com/item?id=34000502 | 322 / 167 |
| Ask HN: What do you think of dropshipping? | https://news.ycombinator.com/item?id=30447646 | 2 / 3（讨论帖，含消费者信任视角） |
| Show HN: Pricing calculator for marketplace sellers (Amazon, Etsy, eBay) | https://news.ycombinator.com/item?id=47180338 | 3 / 1（作者自述：多数计算器忽略广告/退货/税费） |

### 接入建议

- A 层直连（与既有热点源共用同一 API），关键词矩阵：
ecommerce / shopify / dropshipping / amazon seller / pricing / conversion。
- 高分帖（>200 分）作 `strong–medium` 证据；Ask HN 讨论帖作视角补充，
证据 `weak–medium`；外链原文（如 Medusa 博客、Qubit 报告 PDF）保留双链接。

---

## 接入分层建议（与 docs/data-sources.md 对齐）

| 层 | 来源 | 方式 | 频率/注意 |
|---|---|---|---|
| A 直连 | 掘金搜索+详情、V2EX 节点、GitHub awesome、B站 search/all/v2、HN Algolia、少数派 RSS、Coursera slug 白名单 | 公开 HTTP，免登录 | V2EX 配额缓存；掘金做软文甄别；B站避开 412 接口 |
| B 授权 | 小红书/抖音深度内容、1688 实时货盘、淘宝评论原始数据 | 用户本地工具导出导入（既有 B 层） | 知识库只收提炼后的 playbook，不存原始抓取 |
| C 策展 | 网易云课堂/MOOC 课程页、抖音电商学习中心、Amazon/Shopify 官方文档 | 人工确认链接后入库 | 标 `origin=curated`，注明需登录/付费 |

## 种子数据说明

`backend/app/seed_playbooks.json` 共 27 条 playbook（选品 5 / 定价 4 /
Listing 4 / 客服 4 / 开店 5 / 运营 5），其中 `origin=fetched` 24 条
（标题与链接均来自本次真请求：掘金详情正文、V2EX 帖子正文、GitHub README、
B站搜索结果、HN 帖子、Coursera 目录描述），`origin=curated` 3 条
（真实出处链接：Coursera 课程页、抖音电商学习中心）。
steps 均为概括改写，未整段抄录原文；证据等级按来源可信度与可复用性分级，
B站仅有标题/简介支撑的条目标 `weak` 并在标题中保留原视频名以便回溯复核。
