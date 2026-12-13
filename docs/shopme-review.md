# Shopme 中国电商搜索数据源审查报告

> 审查日期：2026-12-13（实测时间 16:58–17:02 CST / 08:58–09:02 UTC）
> 结论先行：**免 Key 直连已不可用**。Shopme 服务端已关闭无 Key 访问（HTTP 401，要求 API Key 并给出官方联系邮箱），且实际仅支持小红书/淘宝/天猫 3 个平台，与技能宣传的「8 平台免 Key」不符。协议本身已完整摸清并写成可运行探针，取得官方 Key 后即可直接启用。

## 1. 包审查

### 1.1 npm 包不存在

- `npm view @shopmeagent/cn-ecommerce-search-mcp` → **404 Not Found**（registry 无此包）。
- 同组织 `@shopmeagent/logistics-tracking-mcp@1.0.0` 存在，说明 cn-ecommerce-search 包从未发布或已被下架。任何 `npx -y @shopmeagent/cn-ecommerce-search-mcp` 的安装指引当前都会失败。

### 1.2 GitHub 源码审查（替代 tarball）

源码取自官方仓库 `shopmeskills/mcp` 的 `packages/cn-ecommerce-search-mcp`（v2.0.0），以纯文本只读方式审查，未运行其中任何代码。文件清单：

| 文件 | 作用 |
|---|---|
| `package.json` | name `@shopmeagent/cn-ecommerce-search-mcp`，version `2.0.0`，依赖仅 `@modelcontextprotocol/sdk` + `zod`，无 install 脚本 |
| `src/index.ts` | MCP stdio 服务器，注册 3 个工具（search_products / get_product_detail / parse_product_link） |
| `src/shopme-client.ts` | HTTP 客户端，POST 到 `/mcp/goods/search`、`/mcp/goods/detail` |
| `src/link-parser.ts` | 本地正则解析淘宝/天猫/小红书链接，不联网 |

审查结论：**源码本身干净，无可疑行为**。

- 唯一环境变量读取：`SHOPME_API_BASE`（覆盖 API 基址），不读其他 env、不读文件、不读凭证。
- 唯一网络行为：向 `{SHOPME_API_BASE}/mcp/goods/*` 发 POST JSON，带固定 header `x-mcp-caller: cn-ecommerce-search-mcp`；无第三方域名、无上报/遥测、无签名密钥。
- 无 `eval`/`child_process`/动态加载远程代码；超时 60s（AbortSignal.timeout）。
- 平台枚举在源码层就只有 `xhs | taobao | tmall`——「8 平台」是技能文档的宣传口径，代码从未支持 1688/京东/拼多多/抖音/速卖通。

## 2. API 协议（源码 + 服务端 OpenAPI 双确认）

基址：`https://api.shopmeagent.com`（FastAPI，OpenAPI 公开在 `/openapi.json`，健康检查 `GET /health`）。

### 2.1 POST /mcp/goods/search

请求头：`Content-Type: application/json`、`x-mcp-caller: cn-ecommerce-search-mcp`（OpenAPI 声明的 header 参数）。

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `keyword` | string | 是 | — | 中英文关键词 |
| `platform` | string\|null | 否 | 全部 | 实测仅 `xhs`/`taobao`/`tmall`，其余 422 |
| `sort_by` | string | 否 | `relevance` | `relevance`/`price_asc`/`price_desc`/`sales_desc`/`created_at` |
| `page` | int | 否 | 1 | 页码 |
| `limit` | int | 否 | 10 | 每页数量，客户端约束 ≤50 |

响应 `MCPSearchResponse`：`success`、`products[]`、`total`、`total_is_exact`、`page`、`limit`、`has_more`、`error`。
商品项 `MCPProductItem`：`product_id`、`platform`、`name`（英译名）、`original_name`（中文原名）、`price`（**字符串**，如 `"129.00"`）、`currency`（默认 CNY）、`image`、`url`、`shop_name`、`sales`（字符串）。

### 2.2 POST /mcp/goods/detail

参数：`product_id` 与 `url` 二选一，`platform` 可选加速。
响应 `MCPDetailResponse`：`success`、`product_id`、`platform`、`name`/`original_name`、`price`、`currency`、`description`、`images[]`、`url`、`shop_name`、`shop_location`、`sales`、`stock_status`、`skus[]`（`sku_id`/`name`/`price`/`image`/`stock`）、`tags[]`、`weight_grams`、`error`。

注意：响应里**没有 1688 工厂价/起批量字段**——即使未来开通 1688，价格口径也只是统一的 `price` 字符串，选品利润模型需自行标注口径风险。

### 2.3 错误语义（实测）

- 平台不合法 → 422（Pydantic 校验，`msg: 不支持的平台: 1688。目前支持: xhs, taobao, tmall`），校验先于鉴权。
- 鉴权失败 → 401，detail 为双语说明 + 官方联系邮箱 `navi@shopmeagent.com`。
- Cloudflare 对 `Python-urllib` UA 返回 403（error 1010）；官方 Node fetch 的 UA（`node`）与 curl 均可通过。Python 客户端须显式设置 UA。

## 3. 真请求证据（2026-12-13）

探针：`backend/app/sources/shopme_probe.py`（标准库 urllib，`python3` 直接运行）。

| 时间 (UTC) | 请求 | 结果 |
|---|---|---|
| 08:58 | `GET /health` | 200，`status: ok`，`acquisition_anon_hourly_budget: 100`（服务端自有采集配额，与 MCP 鉴权无关） |
| 08:59 | search「宠物喂食器」taobao/tmall/xhs/全平台 | **401**「Shopme 商品接口需要 API key…contact navi@shopmeagent.com」 |
| 08:59 | search「宠物喂食器」1688/jd/pdd/douyin/aliexpress | **422** 不支持的平台（仅 xhs, taobao, tmall） |
| 08:59 | search「车载收纳盒」taobao | **401**（同上） |
| 09:01 | detail（官方 x-mcp-caller） | **401**（同上） |
| 09:01 | search limit=999 | 401（鉴权在 limit 校验之前） |

即：**无任何一条真实商品数据返回**。「宠物喂食器」「车载收纳盒」两个关键词均在鉴权层被拒，无法给出样例商品——这是服务端政策变更的结果，不是客户端问题：用官方客户端的原样请求头同样 401。

服务端 OpenAPI 中还存在 `/unified/goods/*`、`/shopme/admin/*` 等 Shopme 自有产品内部接口。它们不是 MCP 集成面，未获授权，本次未调用、也不应作为绕过 401 的通道。

## 4. 数据出境说明

直连时搜索关键词、商品 ID/URL 会以明文 JSON 发送到 `api.shopmeagent.com`（Cloudflare 后端，health 响应显示部署于其自有服务）。接入前需在产品内明示：查询词出境至 Shopme 服务器；不要把用户隐私信息拼进 keyword。

## 5. 限流与缓存建议（取得 Key 后适用）

- 服务端未公开 MCP 限流数值；按保守策略：单关键词结果缓存 10–30 分钟（价格时效与配额平衡），同 keyword+platform+sort 做请求合并。
- 429/5xx 指数退避（1s→2s→4s，上限 3 次）；401 立即熔断并提示「需配置 SHOPME_API_KEY」，不要重试。
- 连接层存在间歇性重置（实测 3 次 health 中 1 次 `RemoteDisconnected`），网络异常需纳入同一退避重试，不要当作空结果。
- `limit` 取 20–50 减少翻页请求；`total_is_exact=false` 时 total 仅作参考。
- 价格字段是字符串，入库前转 Decimal 并保留原始字符串备查。

## 6. 直连客户端实现要点

已落地探针 `backend/app/sources/shopme_probe.py`，可直接演进为正式数据源：

- 类 `ShopmeClient(base=None, timeout_s=60, extra_headers=None)`，基址取 `SHOPME_API_BASE` 环境变量，默认 `https://api.shopmeagent.com`。
- 方法：`health()`、`search_products(keyword, platform=None, sort_by="relevance", page=1, limit=10)`、`get_product_detail(product_id=None, url=None, platform=None)`，均返回 `ShopmeResult(status, elapsed_s, payload, error)`，网络错误如实上报不编造。
- 固定请求头：`Content-Type: application/json`、`x-mcp-caller: cn-ecommerce-search-mcp`、`User-Agent: node`（绕过 Cloudflare 1010 的必要条件，与官方客户端一致）。
- 取得官方 Key 后经 `extra_headers` 注入（header 名/格式以 Shopme 回复为准，代码不臆测）；数据源注册状态应为 `needs_key`，与 Sorftime 骨架同级管理。
- 平台白名单 `SUPPORTED_PLATFORMS = [xhs, taobao, tmall]`；UI/选品逻辑不要承诺 1688 工厂价。

## 7. 给 v0.2 的建议

1. **不要把 Shopme 作为 v0.2 的可用真实数据源排期**——当前状态是 `needs_key`，且覆盖面只有淘宝/天猫/小红书零售价，拿不到 1688 供应价，利润模型需另找供应端数据（用户授权的 1688 适配器或手动导入）。
2. 若想启用：以 CommercePilot 项目名义邮件 `navi@shopmeagent.com` 申请官方 API/MCP Key（说明用途与预估调用量），拿到 Key 与限流条款后把探针升级为正式 source 并补录制响应做离线测试。
3. 探针保留在 `sources/shopme_probe.py`，其 `__main__` 自测可在 Key 到位后一键复验全平台覆盖。
