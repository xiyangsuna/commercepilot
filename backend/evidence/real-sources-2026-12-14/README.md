# 真实数据源探活证据（2026-12-14，enterprise-pg-demock C 线）

探活方式：本机网络真请求（应用自身 fetcher/provider 路径），隔离临时库，
不触试用栈。原始记录：`probe-results.json`（首轮 28 源）、
`probe-followup.json`（网关 POST/天气重试）、`probe-openprices.json`。
探活脚本：`probe_real_sources.py`、`probe_followup.py`（可复跑）。

## 连通清单

| 源 | 状态 | 延迟 | 证据要点 |
|---|---|---|---|
| B站热门 bilibili-popular | connected | 1186ms | 真请求入库 |
| Hacker News | connected | 916ms | Algolia 真请求 |
| 微博热搜 | connected | 1534ms | 50 条含热度 |
| V2EX 热门 | connected | 1304ms | 真请求 |
| 少数派 RSS | connected | 1829ms | RSS 2.0 |
| 掘金热榜 | connected | 3736ms | article_rank |
| NewsNow 聚合 | connected | 2328ms | 公共实例多路由 |
| 苏宁 DS 带价 gh-suning-price | connected | 11701ms | 搜索页+DS 分批取价（慢源，回退链 6s 截止兜底、缓存 6h） |
| 苏宁 SSR suning | connected | 2584ms | 标题集 |
| B站需求 bilibili-demand | connected | 1253ms | 视频量/播放量 |
| Open-Meteo 天气 | connected（重试） | 5220ms | 首轮 429 限流（共享出口），重试 200：杭州 5.1°C 阴；已加 30min 缓存降频 |
| Open Prices | connected（慢） | 检索 1627ms / 价格 14509ms | nutella 价格记录可得；中文词「宠物喂食器」无价格记录（覆盖限食品杂货）；provider 超时放宽至 25s |
| 淘宝联盟网关 | 网关受理（needs_key） | POST 4162ms | 假密钥签名 POST → code 29 isv.appkey-not-exists：请求形状与 MD5 签名被网关受理，填真 key 即通 |
| 京东联盟网关 | 网关受理（needs_key） | POST 2210ms | 假密钥 → code 21 Invalid app_key |
| 多多进宝网关 | 网关受理（needs_key） | POST 2206ms | 假密钥 → 10016 clientId不正确（已补入 needs_key 映射） |
| 淘宝/京东/多多 provider | needs_key | — | 未配置 env 密钥（用户注册后填入即通） |
| Shopme | needs_key | 701ms | 商品接口 401（服务存活，待官方 Key） |
| Sorftime MCP | needs_key | 4398ms | 握手成功，工具目录被鉴权闸门隐藏（待 Account-SK） |
| 1688 官方 API | needs_license | — | 适配已就绪（HMAC-SHA1 签名+解析，契约测试覆盖）；AppKey 申请需企业认证（营业执照/个体户执照），认证后填 env 即通，待真实账号联调复验 |
| 36氪 RSS | failed | 3859ms | WAF 验证挑战假 200（结构校验拦截，诚实 failed） |
| 知乎热榜 | failed | 843ms | API 401 需登录（不绕登录，诚实 failed） |
| SMZDM 好价 gh-smzdm | unreachable | 26992ms | RSSHub 公共实例全灭（断连/503）；自托管 RSSHub 后自动恢复；回退链 6s 截止兜底 |
| RSSHub/TrendRadar/抖音/DailyHot | needs_config | — | 未部署整服务（配置后启用，非故障） |

## 本轮修复/补齐（与探活结论对应）

- 多多进宝错误码 10016 → needs_key（原误判 unreachable）。
- Open Prices 价格接口超时 15s→25s（实测 14.5s）。
- 天气 429 应对：30min 落库缓存 + data_time，降频防限流。
- 淘宝联盟去掉强制 has_coupon 过滤（样本偏差），券后价口径逐条明示。
- 联盟网关首轮 POST 15s 超时为瞬时出口抖动（GET 1.9–3.5s、POST 重试
  2.2–4.2s 均通），非请求形状问题。
- Shopme 无 Key 预检短路（不再发注定 401 的请求）。
- SMZDM 单实例超时 20s→8s（4 实例轮试 ≤32s）。

## 快拉实测（独立端口实例 8891，/api/open/prices「宠物用品」）

- 冷拉（无缓存）：6014ms（回退链 6s 全局截止，苏宁标题源先出，
  data_time 明示；慢源后台线程继续并落缓存）。
- 热拉（缓存+负缓存就绪）：19–41ms，priced=10（苏宁 DS 带价缓存
  命中），data_time 为样本最旧 fetched_at。
- 机制：落库缓存（product_cache，6h）+ 同词单飞 + 失败负缓存
  （300s，正缓存优先）+ 逐源线程内延迟计时。
