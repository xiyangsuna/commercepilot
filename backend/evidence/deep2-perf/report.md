# deep2-perf 性能优化报告（C 线）

## 测量条件（实测口径）

- 实例：独立端口 8001 + 临时库 `/tmp/cp-perf.db`（`COMMERCEPILOT_DB_PATH` 指向 /tmp），试用 8000 全程未重启、未压测（pid 2178 自 00:23 未动，健康检查正常）。
- 数据量级：合成单商家半年量级——products 300 / product_skus 600 / orders 1500 / inventory_skus 300 / tickets 310 / reviews 400 / marketing_campaigns 40 / runs 120 / sales_records 800 / cases 60（脚本 `seed_volume.py`）。另测过近空库基线（`latency-baseline.json`），空库无接口中位 >200ms，但量级下暴露秒级慢接口，故以量级数据为准。
- 方法：`bench.py`，冷=服务端点首请求，热=随后 7 次取中位/p95；压测=核心 10 接口轮询 50 请求，并发 5/10 两档。客户端 httpx 本机回环，含鉴权/审计/gzip 全链路。
- 环境：共享 VM 1.5 CPU，并行优化线同时运行，绝对值有争用噪声（同配置两轮优化后测量互证，见 v4a/v4b）；慢接口优化前后为数量级差异，不受噪声影响。

## 接口延迟表（热中位 ms，量级数据）

| 接口 | 基线 | 优化A | 优化B | 基线冷 | 优化冷 |
|---|---|---|---|---|---|
| /api/overview/bootstrap | 472.2 | 44.8 | 40.7 | 379.0 | 109.0 |
| /api/overview/status | 36.8 | 12.4 | 9.9 | 20.6 | 41.4 |
| /api/dashboard/summary | 98.1 | 16.4 | 14.9 | 27.2 | 17.9 |
| /api/reports/daily | 126.7 | 16.6 | 14.7 | 62.3 | 177.5 |
| /api/products | 92.5 | 31.5 | 31.8 | 77.2 | 35.5 |
| /api/products/adapters | 66.9 | 5.6 | 5.7 | 8.7 | 7.7 |
| /api/orders | 882.2 | 58.5 | 86.5 | 494.0 | 87.8 |
| /api/aftersale | 694.7 | 75.8 | 71.2 | 526.7 | 101.5 |
| /api/orders/reason-stats | 96.8 | 6.4 | 6.1 | 21.1 | 8.5 |
| /api/inventory | 1517.6 | 31.0 | 31.9 | 1043.6 | 70.7 |
| /api/inventory/alerts | 1415.0 | 30.0 | 33.6 | 1030.9 | 32.6 |
| /api/inventory/forecast | 287.1 | 37.3 | 41.5 | 208.8 | 38.3 |
| /api/customers | 211.9 | 33.4 | 34.7 | 99.3 | 35.6 |
| /api/support/tickets | 356.9 | 44.6 | 51.4 | 101.7 | 44.3 |
| /api/support/deep/overview | 1406.4 | 22.1 | 24.4 | 684.9 | 20.7 |
| /api/support/deep/category-stats | 176.9 | 5.6 | 8.5 | 13.2 | 6.3 |
| /api/marketing/campaigns | 20783.0 | 14.1 | 17.2 | 10608.4 | 16.8 |
| /api/marketing/reference-calendar | 18.6 | 5.9 | 6.7 | 68.8 | 6.5 |
| /api/marketing/ads/diagnosis | 86.7 | 7.7 | 11.4 | 106.8 | 8.0 |
| /api/hotspots | 68.3 | 7.0 | 9.6 | 186.0 | 7.6 |
| /api/brands | 16.7 | 6.8 | 8.0 | 55.0 | 7.0 |
| /api/hotspots/deep/explained | 84.1 | 9.7 | 10.6 | 73.8 | 10.7 |
| /api/sales/summary | 69.9 | 17.5 | 14.2 | 102.4 | 14.4 |
| /api/review/report | 226.6 | 55.2 | 54.4 | 269.7 | 30.8 |
| /api/review/hit-rate | 69.4 | 12.1 | 9.3 | 102.9 | 18.7 |
| /api/reviews | 117.2 | 31.6 | 39.4 | 199.3 | 31.9 |
| /api/alerts | 107.3 | 10.2 | 8.5 | 93.5 | 11.4 |
| /api/review/deep/weekly | 388.2 | 35.4 | 70.0 | 416.6 | 76.2 |
| /api/team/overview | 402.7 | 32.9 | 21.4 | 475.7 | 30.4 |
| /api/team/runs | 118.4 | 13.1 | 11.1 | 210.6 | 13.2 |
| /api/team/approvals | 226.9 | 35.5 | 24.2 | 258.8 | 39.0 |
| /api/team/running | 181.7 | 8.7 | 8.1 | 92.0 | 13.2 |
| /api/team/pipelines | 279.8 | 22.4 | 19.8 | 241.3 | 22.2 |
| /api/team/graph | 276.3 | 22.5 | 23.8 | 229.7 | 29.6 |
| /api/team/channels | 281.9 | 13.2 | 6.6 | 214.5 | 9.1 |

原始数据：`latency-baseline-volume.json` / `latency-optimized-v4a.json` / `latency-optimized-v4b.json`（含每接口 7 次热样本与 p95）。
进程内 handler 地板（min-of-15，无争用）：orders 27.9ms、aftersale 聚合 32.1ms、customers 25.4ms、inventory 21.6ms、forecast 16.0ms、team overview 12.2ms、products 4.5ms——handler 本身均 <50ms；客户端观测值含鉴权/审计/序列化与 VM 争用。

仍 >50ms（客户端观测）：orders 58–86（192KB 响应+全集汇总/视图/异常判定）、aftersale 71–76（251KB）、review/report 54–55、tickets 45–51（360KB）。均为大载荷全集聚合，handler 地板 <50ms。

## 慢接口根因与优化（基线热中位 >200ms 逐项）

1. **/api/marketing/campaigns 20783→14ms（约 1400×）**：根因三层叠加——列表逐活动调用全量效果复盘（20 活动 × 窗口订单全拉取）；复盘逐单调用 `merchant_config.resolve()`，其每次新建 DB 连接 + `ensure_schema` 跑 DDL executescript（万级连接+DDL）。优化：商家成本配置 TTL 缓存（写时失效）、resolve 按商品记忆化、列表改批量摘要（同窗口+平台活动共享一次订单拉取与成本缓存）、方案规则单查询解析、窗口谓词改范围查询（可用索引）、订单表加 ordered_at/status/platform 索引。
2. **/api/inventory 1518→31ms、/api/inventory/alerts 1415→30ms**：`_layers_and_sales` 逐订单行全扫描 SKU 列表做归一化匹配（1000 行 × 300 SKU × 正则归一化）。优化：`_SkuIndex` 预计算编码/商品名索引+结果记忆化（匹配语义等价，含 ambiguous 判定），按平台建一次索引。
3. **/api/support/deep/overview 1406→22ms**：工单全量加载 2 次、升级列表查 2 次、超时工单逐单查升级等级（N+1）、category_stats 重复查询。优化：单次加载复用、升级批量 map、recent 由已加载行构造。
4. **/api/orders 882→59ms**：三遍扫表（筛选查询+全量查询+异常扫描各扫一遍）、`_public` 每行算两遍、异常扫描逐行 `_public`+时间戳三遍解析（ISO 串先失败 5 次 strptime）、汇总 5 遍遍历、每请求跑建表 DDL。优化：单次扫描共用公开视图、异常 ID 轻量扫描（口径等价，有等价性测试）、时间解析快路径、汇总单遍聚合、reason-stats 改 SQL 分组、DDL 每库只跑一次。
5. **/api/aftersale 695→72ms**：全量订单加载后逐订单扫工单列表。优化：工单按订单引用建索引（保序合并）、SQL 预筛候选订单（退款流或被工单引用，未归档口径不变；空 order_id 边缘回退全量保等价）。
6. **/api/overview/bootstrap 472→41ms**：四件套逐请求全算（tickets 双加载、seed 检查新连接、热点双查询）。优化：bootstrap 5 秒 TTL 缓存（按 market+DB 路径隔离）、tickets 单次加载、seed 检查复用连接、热点导入/证据池复用连接查询。
7. **/api/team/* 182–403→7–36ms**：`sources_status` 15 次连接逐表探测、`_rows` 每查询新建连接+PRAGMA、`llm_usage` 成本全量拉取逐行解析。优化：表名集合缓存（单查询）、线程复用连接、成本 SQL 聚合（json_extract）。
8. **/api/review/deep/weekly 388→35ms、/api/review/report 227→55ms**：案例/销售/预测反复全量加载（归因逐商品重载 500 条预测）。优化：单次加载复用（hit_rate/category_profit_ranking/attribution 传参复用）。
9. **/api/support/tickets 357→45ms**：`db.list_tickets()` 调用两次（列表+SLA 各一份）。优化：单次加载复用（main.py 缓存段落，见下）。
10. **/api/customers 212→33ms**：订单归一化逐行别名全扫描（12 次 _pick/行）+ SELECT *。优化：列计划直取+只选需要的列。
11. **全局**：各服务 `ensure_schema` 每请求 executescript DDL → `perf_cache.schema_once` 每库只跑一次（按 DB 路径隔离，测试 tmp 库互不污染）；只读查询走线程复用连接。

## 压测（核心 10 接口轮询 ×50）

| 档位 | 基线成功率 | 基线 p95 | 优化成功率（A/B） | 优化 p95（A/B） | 上一轮 |
|---|---|---|---|---|---|
| 并发 5 | 92%（4 请求 60s 超时） | 60070ms | 100% / 100% | 811 / 932ms | 成功率 100% |
| 并发 10 | 90%（5 请求 60s 超时） | 60090ms | 100% / 100% | 1725 / 2605ms | — |

上一轮（v0.3 test_perf 口径：并发 5 个分析请求）成功率 100%；本轮量级数据下基线因 campaigns 20s 级阻塞跌至 92%/90%，优化后恢复 100%/100%。并发 p95 仍在 0.8–2.6s：单进程 uvicorn + 同步端点线程池 + SQLite 写审计的串行化是主要因素（见遗留问题）。

## main.py 改动逐行说明（仅缓存段落）

1. 导入行：新增 `from .services import perf_cache  # deep2-perf 缓存段落：bootstrap TTL 缓存`（紧随 reports 导入之后）。
2. `overview_bootstrap` 上方新增缓存段落注释与 `_bootstrap_cache = perf_cache.TTLCache(ttl=5.0)`；函数体改为先查缓存、命中直接返回，未命中计算后写入缓存再返回（响应结构不变）。
3. `tickets()`：`items=db.list_tickets()` 改为 `all_tickets=db.list_tickets(); items=all_tickets`，返回行 `sla(db.list_tickets())` 改为 `sla(all_tickets)`（重复加载合并，语义不变；归入缓存段落请协调者复核）。

## services/ 改动清单

- 新增 `perf_cache.py`：schema_once（RLock，防持锁重入死锁）/ thread_conn / table_set / TTLCache，全部按 DB 路径隔离。
- `merchant_config.py`：DDL once；配置全量 TTL 缓存+写失效（upsert/delete）。
- `marketing.py`：DDL once；窗口范围谓词；resolve/运费记忆化；`_campaign_schemes` 单查询；`_effect_review_core` 拆分；`campaign_effect_summaries` 批量。
- `marketing_router.py`：列表效果列改批量摘要。
- `inventory.py`：DDL once；`_SkuIndex` 索引匹配（layers/forecast 共用）；热读连接复用。
- `orders.py`：DDL once+3 索引；list_orders 单扫描+汇总单遍+`_light` 轻量模式；异常 ID 轻量扫描；时间解析快路径（顺带修复 naive ISO 时间戳与 aware now 相减的潜在 TypeError）；reason-stats SQL 聚合；字典查询复用连接。
- `aftersale_router.py`：工单引用索引（保序）；候选订单 SQL 预筛+空引用回退。
- `support.py`：seed 检查复用连接；overdue 批量升级等级+可传工单列表。
- `support_policy.py`：DDL once；`escalated_levels_map`；category_stats recent 复用已加载行。
- `support_deep_router.py`：overview 单次加载工单/升级。
- `team.py`：DDL once；`_rows` 复用连接；表探测走表名集合缓存；llm_usage 成本 SQL 聚合。
- `customers.py`：DDL once；订单列计划+精简列选择；发货/标签读复用连接与表集合。
- `review.py`：预测 DDL once；hit_rate/category_profit_ranking/attribution 可传已加载数据复用。
- `reports.py`：日报选品候选 10 分钟缓存；周报预测单次加载。
- `sales.py`：销售/广告 DDL once；list_sales 复用连接。
- `reviews.py` / `alerts.py` / `products.py`：DDL once（products 建表迁移每库一次）。
- `hotspots.py`：导入/证据池复用连接查询。

## 测试

- 新增 `tests/test_perf_deep2.py` 8 个：配置缓存失效、批量摘要与单算等价、活动列表延迟护栏（10 活动×300 单 <2s）、SKU 索引匹配语义、订单筛选语义保持、异常 ID 快路径等价、bootstrap 缓存命中、schema_once。
- 回归：受影响模块 17 个测试文件共 **211 passed**（含原 test_perf 并发 5 成功率 100% 断言）。

## 遗留问题

1. 并发 p95 仍 0.8–2.6s：每请求 Auth 会话查询 + Audit 落库写（auth.py/audit.py，不在本线文件边界）与单进程同步线程池串行化；建议后续线评估审计异步批量写/多 worker。
2. bootstrap/tickets/orders/aftersale 大载荷（192–394KB）序列化占客户端观测大头；如需进一步压首屏，可评估 bootstrap 只回工单计数+首屏队列（需前端配合，本线边界外）。
3. `inventory.alerts()` 只看 list_inventory 第一页（20 条）内的低库存——既有正确性问题（非性能），本次未改语义，建议另行修复为全量低库存扫描。
4. `list_orders` 关键词由 SQL LIKE 改为大小写不敏感子串：关键词含 `%`/`_` 时不再作通配符（语义更符合商家搜索预期，属可感知变化，请协调者确认）。
5. bootstrap 5 秒缓存：工单/运行状态最多滞后 5 秒（前端另有 30 秒缓存+后台刷新）；商家成本配置缓存 30 秒 TTL，eval/runner 直写 DB 的路径最长 30 秒后可见（服务层写路径即时失效）。
6. 测量在共享 VM 并行线争用下进行，绝对值偏保守；试用隧道首开仍受隧道下限（2.3–3.3s 首字节）支配，重复打开走前端 30 秒缓存+后端毫秒级响应。
