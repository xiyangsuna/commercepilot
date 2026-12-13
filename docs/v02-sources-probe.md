# v0.2 数据源实测探针报告（Sorftime MCP + 公开热点源）

- 实测时间：2026-12-13 16:58–17:02 CST（UTC 08:58–09:02）
- 实测环境：本机 VM，`~/workspace/commercepilot/.venv/bin/python`（httpx），复用 `backend/app/sources/public_sources.py` 的 `make_client` 代理/CA 兼容方式（显式 `HTTPS_PROXY`、`trust_env=False`、系统 CA）
- 原则：逐个真请求；200 且结构可用才标 `connected`；403/需登录/结构不可用如实标 `failed` + 原因；不做绕登录、不带伪造 cookie、不编造数据
- 测试脚本：`/tmp/probe_sorftime.py`、`/tmp/probe_sorftime2.py`、`/tmp/probe_public.py`、`/tmp/probe_titles.py`（原始日志 `/tmp/sorftime_probe.log`、`/tmp/sorftime_probe2.log`、`/tmp/public_probe.log`、`/tmp/titles_probe.log`）

---

## 一、Sorftime 远程 MCP 握手验证

### 1.1 结论先行

**端点可达、MCP 握手成功；无 Account-SK 时工具目录被鉴权闸门隐藏——`tools/list` 只返回一个伪工具 `NotAuthorization`（授权失败），任何数据工具调用都返回 `isError: true, "Authentication required"`。这是服务端设计的 needs_key 形态，不是网络或协议故障。** 客户端骨架可以按本文要点先行实现，状态置 `needs_key`，待用户在 open.sorftime.com 免费注册领取 Account-SK 后注入即可真调用。

### 1.2 握手证据（三个端点行为一致）

实测端点：`https://mcp.sorftime.com/`（根，全平台）、`https://mcp.sorftime.com/amazon`、`https://mcp.sorftime.com/tiktok`。

| 步骤 | 请求 | HTTP | 结果 |
|---|---|---|---|
| initialize | POST，`protocolVersion: "2025-03-26"`，`clientInfo: CommercePilot-Probe/0.2.0` | 200 | SSE 帧返回 `result`：`protocolVersion: "2025-03-26"`（协商一致）、`serverInfo: {name: "Sorftime MCP", title: "Sorftime Model Context Protocol MCP Host", version: "1.1.8"}`、`capabilities: {logging: {}, tools: {listChanged: true}}` |
| notifications/initialized | POST 无 id | 202 | 空 body，正常 |
| tools/list | POST `params: {}` | 200 | SSE 帧返回 `result.tools`，**仅 1 个工具**：`{"name":"NotAuthorization","title":"授权失败","description":"授权失败","inputSchema":{"type":"object"}}` |
| tools/call NotAuthorization | `arguments: {}` | 200 | `result: {content:[{type:"text",text:"Authentication required"}], isError:true}` |
| tools/call 猜测数据工具 `amazon_search` | `arguments: {}` | 200 | 同上：`isError:true, "Authentication required"`（无 key 时不区分工具存在与否） |
| ping | POST | 200 | `result: {}` 正常 |
| tools/list + `?key=invalid-probe-key` | URL query 注入假 key | 200 | 仍只有 `NotAuthorization`（假 key 与无 key 同形态） |
| tools/list + `Authorization: Bearer <假key>` | header 注入假 key | 200 | 仍只有 `NotAuthorization` |

关键协议细节（实测）：

- 传输：Streamable HTTP。响应 `Content-Type: text/event-stream`，body 为 SSE 帧：`event: message\ndata: {JSON-RPC}\n\n`。客户端必须按 SSE 解析 `data:` 行，不能直接 `resp.json()`。
- 请求头必须带 `Accept: application/json, text/event-stream` 与 `Content-Type: application/json`。
- **无 `Mcp-Session-Id` 响应头**（三端点均未返回）：服务端为无状态模式，不需要会话保持；每次 POST 独立。但客户端仍应实现「若响应头带 Mcp-Session-Id 则回传」的兼容逻辑，以防服务端升级为有状态。
- `Server: nginx/1.25.3`，`X-Powered-By: ASP.NET`。
- 鉴权不是 HTTP 层 401/403，而是**应用层闸门**：initialize/ping 永远成功；无有效 key 时 tools/list 只暴露 `NotAuthorization` 伪工具，tools/call 统一返回 `isError:true + "Authentication required"`。官方接入文档亦确认此形态：工具列表只有 NotAuthorization 即 key 错误或 MCP 服务未开通。

### 1.3 Key 注入方式（文档线索，两种等价）

1. **Header（推荐）**：`Authorization: Bearer <Account-SK>`（Vibe Seller 官方接入文档给出的 mcpServers 配置即此形态）。
2. **URL query**：`https://mcp.sorftime.com?key=<Account-SK>`（Sorftime 自家 MCP 服务页生成的一键配置、n8n/MiniMax 接入文档均用此形态，Authentication 选 None）。

本机实测两种形态带假 key 均被服务端接受为「已尝试鉴权但无效」并回落 NotAuthorization，无报错差异。实现建议：优先 header 注入（key 不进 URL 日志）；query 形态作兼容兜底。Account-SK 获取：open.sorftime.com（国内，手机/微信）或 open-intl.sorftime.com 注册 → MCP 服务页订阅（有免费试用额度，文档称 200 credits/7 天）→ 复制 Account-SK；一把 key 通全部 8 个平台端点、共享额度、按调用计 credits。

### 1.4 工具清单（重要：真目录被闸门隐藏，以下为公开文档派生，未经本机 live 验证）

无 key 时 live `tools/list` 拿不到真目录（见 1.2）。以下工具表来自 Sorftime 官方生态公开仓库 DannylydST/sorftime-seller-agent 的 README/changelog（其 schema 由维护者从 live server 同步，最新条目 2026-12-04），**标注为 doc-derived，待用户 key 到位后以 live tools/list 为准复核**。规模：根端点 132 个工具、amazon 端点 55 个；平台端点共 8 个（amazon/walmart/shopee/tiktok/temu/1688/mercado/social）。

与商品搜索/选品最相关的工具（节选）：

| 工具 | 用途（一句话） | 必填参数（文档） | 平台 |
|---|---|---|---|
| `product_search` | 按关键词搜索亚马逊商品（选品主入口） | `keyword`（旧名 `search_name` 已退役，传错会被静默忽略返回默认畅销榜——已知坑） | Amazon |
| `product_search_from_history` | 历史商品搜索（回溯口径） | 关键词类参数（以 live schema 为准） | Amazon |
| `category_products` | 类目 Top 商品榜（类目选品） | `node_id` + `amz_site`（US/GB/DE/FR/IN/CA/JP/ES/IT/MX/AE/AU/BR/SA，缺站点服务端拒绝）；`query_start`/`query_date` 可选（拼历史 Top100） | Amazon |
| `category_products_extended` | 类目实时全量商品列表（长尾分析） | 类目节点类参数（文档注：数据回填中，可能返回 No data） | Amazon |
| `category_report` / `*_category_report` | 类目市场报告（规模、垄断度、评分均值等） | 类目 + 站点类参数 | Amazon/Walmart/Shopee/TEMU/TikTok |
| `keyword_list` | 趋势关键词榜 | `keyword_support_site`；`keyword_category` 过滤可选（1–9 逗号分隔） | Amazon |
| `keyword_search_from_name` | 自然语言描述 → 匹配趋势关键词（20/页，2 credits） | 自然语言描述类参数 | Amazon |
| `keyword_trend` / `product_trend` | 关键词/商品趋势（product_trend 支持 `period=Daily` 与日期窗，最早回溯 24 个月） | 关键词/ASIN + 周期类参数 | Amazon |
| `product_reviews` | 商品评论（VOC 原料） | ASIN 类参数 + `page`（必填） | Amazon |
| `category_voc` + `category_voc_basedata` | 类目 VOC 分析对（取分析指令 + 类目月销 Top200 原料） | 类目 + 站点 | Amazon |
| `product_financial_analysis` | 商品财务分析指令（配合商品数据工具跑） | 商品名 + 站点 | Amazon |
| `seller_search` / `seller_detail` | 卖家搜索（40+ 过滤）/ 卖家画像 | 卖家名或 ID 类参数 | Amazon |
| `patent_search_from_keyword` 等专利三件套 | 外观/发明专利检索与详情（选品避坑） | 关键词/公开号；`query_mode` 实际必填 | Amazon |
| `ali1688_product_search` | 1688 商品搜索（国内货源对照） | 关键词类参数 | 1688 |
| `temu_product_search` | TEMU 商品搜索 | `node_id` + `site`（`US`/`EU`） | TEMU |
| `mercado_product_search_from_keyword` | Mercado Libre 关键词实时搜索（20/页） | `site=401`（巴西站） | Mercado |
| `common_usage_query` | 查询剩余额度（零参，健康检查兼余额探针） | 无 | 全部端点 |
| TikTok 搜索族（`*_search_from_name` / `*_request`） | TikTok 商品（30+ 过滤）/店铺/达人/品牌/视频/话题搜索 | 各工具 schema 为准 | TikTok |

### 1.5 客户端实现要点

1. **会话管理**：无状态——每次调用独立 POST initialize → notifications/initialized → 业务方法即可；实现上仍缓存并回传可能出现的 `Mcp-Session-Id`，且每次进程启动先 ping 探活。
2. **SSE 解析**：响应按 `text/event-stream` 处理，逐行取 `data:` 载荷做 JSON-RPC 解码；`tools/call` 的结果在 `result.content[].text`（通常是 JSON 字符串，需二次解析），`result.isError` 为业务错误标志。
3. **Key 注入**：环境变量 `SORFTIME_ACCOUNT_SK`（沿用 registry 现有 `SORFTIME` 环境变量约定，建议统一为此名）→ 请求头 `Authorization: Bearer <SK>`；禁止把 key 写进代码/日志/URL 落盘。
4. **错误分类（三态）**：
   - `needs_key`：未配置 SK，或 tools/list 仅含 `NotAuthorization`，或 tools/call 返回 `isError:true + "Authentication required"`。前端展示「待配置 Account-SK」并给出 open.sorftime.com 免费领取指引；不重试。
   - `unreachable`：连接超时/DNS/TLS/HTTP 5xx/非 SSE 非 JSON 响应。指数退避重试 ≤3 次，之后标 failed 并保留上次成功缓存。
   - `ok`：tools/list 返回真目录（>1 个工具且无 NotAuthorization）；调用结果 `isError` 为 false。注意额度耗尽类错误（credits 不足）应单列 `quota_exhausted` 子态，提示充值/等试用重置，不要与 needs_key 混淆。
5. **成本护栏**：Sorftime 按 credits 计费（文档称 1 Request = 5 credits，部分工具如 keyword_search_from_name 为 2 credits）。客户端必须：调用前用 `common_usage_query` 查余额、单次分析设调用预算上限、结果按「工具+参数」缓存（建议 TTL 24h，趋势类 6h）、失败不自动连环重试扣费。
6. **端点选择**：默认根端点（全平台）；做单平台深分析时切对应平台端点（工具集更小、schema 更稳）。端点可由 `SORFTIME_MCP_URL` 环境变量覆盖。
7. **参数坑（文档已证）**：`product_search` 必须用 `keyword` 不能用退役的 `search_name`；Amazon 类工具普遍必填站点参数（`amz_site` 等），缺失会被服务端拒绝；部分新工具数据回填中会返回 "No data available"，须如实标注为「该维度暂无数据」而非当作零值。

### 1.6 关键脚本片段（/tmp/probe_sorftime.py 核心）

```python
headers = {"Content-Type": "application/json",
           "Accept": "application/json, text/event-stream"}
init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-03-26", "capabilities": {},
    "clientInfo": {"name": "CommercePilot-Probe", "version": "0.2.0"}}}
r = c.post(base, headers=headers, json=init)          # 200, SSE
session_id = r.headers.get("mcp-session-id")           # 实测为 None（无状态）
c.post(base, headers=headers,
       json={"jsonrpc": "2.0", "method": "notifications/initialized"})  # 202
r = c.post(base, headers=headers,
           json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
# SSE 解析：逐行取 "data:" 后 JSON；无 key 时 tools 仅 [NotAuthorization]
```

---

## 二、公开热点源扩容逐个真验证

### 2.1 结论总表

| 源 | 实测 URL | HTTP | 结构可用 | 结论 | 建议 TTL |
|---|---|---|---|---|---|
| 微博热搜 | `GET https://weibo.com/ajax/side/hotSearch`（Referer: weibo.com） | 200 | ✅ `data.realtime[50]`，含 `note/word/num/realpos` | **connected** | 5 分钟 |
| 微博热搜（移动端备选） | `GET https://m.weibo.cn/api/container/getIndex?containerid=106003type=25...` | 超时 | — | failed（ReadTimeout，主接口已通，不需要它） | — |
| 知乎热榜 API | `GET https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=10` | 401 | ❌ `{"error":{"code":101,"name":"AuthenticationError","message":"身份未经过验证"}}` | **failed（需登录鉴权）** | — |
| 知乎热榜页 | `GET https://www.zhihu.com/hot` | 403 | ❌ 返回 zse-ck 反爬挑战页（`__zse_ck` 脚本壳） | **failed（反爬挑战）** | — |
| V2EX 热门 | `GET https://www.v2ex.com/api/topics/hot.json` | 200 | ✅ 数组 10 条，含 `title/url/replies/node.title/member` | **connected** | 10 分钟 |
| 少数派 RSS | `GET https://sspai.com/feed` | 200 | ✅ 标准 RSS 2.0 XML，`item>title/link/description/pubDate` | **connected** | 30 分钟 |
| 掘金热榜 | `GET https://api.juejin.cn/content_api/v1/content/article_rank?category_id=1&type=hot` | 200 | ✅ `err_no:0`，`data[50]` 含 `content.title/content_counter.hot_rank/view/like` | **connected（首选此接口）** | 10 分钟 |
| 掘金推荐流（备选） | `POST https://api.juejin.cn/recommend_api/v1/article/recommend_all_feed` | 200 | ✅ `err_no:0`，`data[].item_info.article_info.title/view_count/digg_count/hot_index` | connected（备选，推荐流非纯热榜，语义弱于 article_rank） | 10 分钟 |
| 36氪 /feed | `GET https://36kr.com/feed` | 200（假 200） | ❌ 返回 WAF 验证挑战 HTML（`__waf_verification_challenge`），非 RSS，解析 0 条 | **failed（WAF 挑战页）** | — |
| 36氪 /rss | `GET https://36kr.com/rss` | 200（假 200） | ❌ 同上 WAF 挑战页 | **failed（WAF 挑战页）** | — |
| 36氪热榜 gateway | `POST https://gateway.36kr.com/api/mis/nav/hotrank/rank` | 404（首试超时，复试 404） | ❌ `text/html` 空响应 | **failed（接口不存在/已下线）** | — |
| 36氪热榜页 | `GET https://36kr.com/hot-list/catalog` | 200（假 200） | ❌ 同上 WAF 挑战页 | **failed（WAF 挑战页）** | — |

### 2.2 逐源样例（2026-12-13 17:00 CST 前后真抓取）

**微博热搜（connected）**：`data.realtime` 共 50 条，字段 `note`（标题）、`num`（热度值）、`realpos`（排名）、`word_scheme`（话题词）；另有 `data.hotgov`（置顶政务热搜，接入时建议单独标注或过滤）。样例：

1. 「雨果回应4比3王楚钦」— num 1,120,274，realpos 1
2. 「奥迪A4L跌到19.5万」— num 793,767，realpos 2（汽车消费类，与电商选品语义相关）

**V2EX 热门（connected）**：官方公开 API 返回 10 条，字段齐全（`title/url/replies/created/node/member`）。样例：

1. 「[AIask]GPT-6.3 Astra，真的猛，一天调用量好几个 B。还好，倍率只有 0.013x，压力不大。」— replies 53，节点「推广」
2. 「我开发了一个实时换脸播放器 App，内置浏览器换脸。送 20 个兑换码。先到先得。」— replies 37，节点「推广」
3. 「gpt 6.3 astra ultra 未能解决我的项目问题…换 gemini 不到 1 小时完美解决」— replies 30，节点「OpenAI」

注意：热门榜含「推广」节点帖（厂商推广），入库时建议按 `node.name == "promotions"` 降权或标注，避免污染热点信号。

**少数派 RSS（connected）**：标准 RSS 2.0，`application/xml`，含 `pubDate` 可做时效排序；更新节奏约日更数篇。样例：

1. 「我们购买的设备，真的属于我们吗？一份来自普通消费者的观察报告」— 2026-12-13 10:48 +0800
2. 「2026 全球主流 AI 大模型实测盘点」— 2026-12-12 14:40 +0800

**掘金热榜（connected）**：`article_rank?category_id=1&type=hot` 返回 50 条，`content_counter.hot_rank` 为热度分。样例：

1. 「Code Review？还Review个球啊！」— hot_rank 1593，view 2710
2. 「AI 做出来的页面，为什么一眼就能看出来」— hot_rank 486，view 812

`category_id` 可切换类目（1 为综合/后端系默认榜）；接入时固定一个综合榜即可，类目榜按需扩展。

**知乎（failed）**：API 401 `AuthenticationError`（身份未经过验证）——免登录不可用；网页版 403 + zse-ck JS 挑战。按「不做绕登录」原则标 failed。如需知乎信号，走 Tier B 用户授权导入或 RSSHub 类用户自备路由，不内置。

**36氪（failed，复核旧结论成立且原因更明确）**：旧结论「可达但内容非 RSS（返回 HTML，解析 0 条）」复核属实，本次进一步定位：`/feed`、`/rss`、`/hot-list/catalog` 三个入口返回的都是同一张 WAF JS 验证挑战页（`__waf_verification_challenge`，HTTP 200 假成功）；旧版 gateway 热榜接口 `gateway.36kr.com/api/mis/nav/hotrank/rank` 已 404。无公开免验证入口，标 failed。注意实现层教训：36氪的 200 不能当成功，必须校验 content-type 与正文结构（现有 `fetch_36kr` 的「解析 0 条判 failed」逻辑正确，应保留同类校验并推广到所有新源：结构校验不过即 failed，不以 HTTP 200 为准）。

### 2.3 接入建议（给 v0.2 实现）

1. **新增 4 个 connected 源**：weibo-hotsearch（TTL 5min）、v2ex-hot（10min）、sspai-rss（30min）、juejin-rank（10min）。全部 Tier A 公开真请求，与现有 bilibili/hackernews 同级。
2. **统一结构校验**：每源解析后断言「条数 >0 且标题非空」，不过即标 failed 并记录原因（36氪假 200 教训）。状态文案沿用现有 `db.set_source_status` 三态（connected/failed + detail 写明条数或原因）。
3. **字段映射**（对齐现有 evidence 结构）：微博 `note→title, num→likes(热度), word_scheme→excerpt 前缀`，URL 拼 `https://s.weibo.com/weibo?q=<urlencoded word_scheme>`；V2EX `title/url/replies→likes, node.title→category`；少数派 RSS 复用 36氪的正则/改用 XML 解析，`pubDate→ts`；掘金 `content.title→title, https://juejin.cn/post/<content_id>→url, hot_rank→likes`。
4. **信号清洗**：微博过滤/标注 `hotgov` 置顶项；V2EX 降权 promotions 节点；各源标题做去重与敏感词过滤后再进热点分析（沿用既有安全规则）。
5. **知乎/36氪**：registry 中保留条目但状态标 failed + 原因（需登录/WAF），detail 写明「免登录公开入口不可用，可走用户授权导入」，不要静默删除——覆盖矩阵的诚实标注本身是产品卖点。
6. **限频礼仪**：全部源走 TTL 缓存 + 条件请求（RSS 源带 If-Modified-Since），单源失败不阻塞其他源（沿用 `refresh_all` 逐源 try/except）。

### 2.4 关键脚本片段（/tmp/probe_public.py 核心）

```python
def show(name, url, method="GET", headers=None, json_body=None):
    with make_client() as c:  # 同 public_sources.make_client：代理+系统CA
        r = c.post(url, headers=headers or {}, json=json_body) if method == "POST" \
            else c.get(url, headers=headers or {})
        print(f"HTTP {r.status_code} ct={r.headers.get('content-type')} len={len(r.text)}")
        j = r.json()  # 失败则走 RSS <title> 正则分支，区分 JSON/XML/HTML 挑战页
```

---

## 三、汇总

| 项 | 结论 |
|---|---|
| Sorftime MCP | 握手全通（initialize 200 / initialized 202 / ping 200，server v1.1.8，协议 2025-03-26，无状态无 Session-Id）；无 key 时 tools/list 仅 `NotAuthorization`、tools/call 统一 `Authentication required`——标准 needs_key 形态。Key 注入：`Authorization: Bearer <Account-SK>`（首选）或 `?key=`。真工具目录（132 个，文档派生）待用户免费 Account-SK 后 live 复核。客户端可先行按三态（needs_key/unreachable/ok）+ 额度护栏实现骨架。 |
| 微博热搜 | connected（50 条，TTL 5min） |
| 知乎热榜 | failed（API 401 需登录；网页 403 反爬挑战） |
| V2EX 热门 | connected（10 条，TTL 10min；注意 promotions 降权） |
| 少数派 RSS | connected（标准 RSS，TTL 30min） |
| 掘金热榜 | connected（article_rank 50 条，TTL 10min） |
| 36氪 | failed（全入口 WAF 挑战假 200；旧 gateway 接口 404；旧结论复核成立） |

公开源扩容净增 4 个可用源（微博/V2EX/少数派/掘金），与既有 B站/HN 合计 6 个 Tier A 真源；知乎、36氪诚实标 failed 并给出 Tier B 替代路径。
