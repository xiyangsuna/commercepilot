# S 线真跑证据汇总（2026-12-14）

原始记录：`evidence-run.json`（最终真跑）、`probe-raw.json` /
`probe2-raw.json` / `probe4-raw.json` / `probe5-raw.json` /
`probe6-raw.json` / `probe7-raw.json`（各轮探针）、
`suning-page-probe.json` / `suning-js-probe.json`（苏宁价格接口发现过程）。
真跑使用独立临时 DB，不碰试用后端 8000 的库；每源请求个位数、正常 UA。

## 逐源结果

| 源 | 结果 | 条数 | 成功率/说明 | 新鲜度 |
|---|---|---|---|---|
| gh-newsnow | 成功 | 120 条证据 | 6/7 路由通：头条/百度/抖音/华尔街见闻/财联社/知乎各 20 条；36氪路由公共实例侧 500（单路由降级） | 实例缓存 ≤30 分钟 |
| gh-dailyhot | needs_config | 0 | 官方公共演示实例 api-hot.imsyy.top 自本机出口连接断开（5 路由全失败，见 probe-raw.json）；自托管官方镜像后启用 | — |
| gh-suning-price | 成功 | 20 条，带价 20 | 「宠物喂食器」价格带 ¥10.7–1099（小米米家智能宠物喂食器2 ¥489、松下 ¥799）；DS 整批 30 条触发 status 1000，改 10 条分批后全通 | 请求时点实时价，缓存 6h |
| gh-smzdm | 成功 | 15 条，带价 15 | 价格带 ¥10.5–546.43（霍曼 PF20 ¥279.3）；同日早些时候公共实例 6 连败（503/超时/断连）后恢复，波动如实记录于 probe5/6 | 好价发布时点，缓存 6h |
| gh-openprices | 成功 | 1 条带价 | Nutella 3.99 USD，采集于 2025-12-24（ODbL 署名随样本）；OFF 检索 10 商品中 1 个有价格记录 | 众包采集日期标注 |

## 带价样本选品验证

「宠物喂食器」全回退链（search_with_fallback）：data_status=real_partial，
带价样本 35 条（苏宁 DS 20 + SMZDM 15），前 20 条价格带 ¥10.7–1099、
中位 ¥49.7。接入前带价样本为 0、价格侧必然回退演示；接入后无 key
亦可基于真实带价样本出价格带结论（real_partial 原因：既有苏宁标题源
同名无价条目并存，见 docs/data-sources.md 遗留项）。

## 失败如实记录

- DailyHotApi 公共实例：5/5 路由 RemoteProtocolError（本机出口不可达）。
- RSSHub 公共实例（SMZDM 路由）：rsshub.app Cloudflare 挑战/断连；
  rssforever/umzzz 503；slarker/rss.tips 超时；pseudoyu/owo.nz 断连
  （probe5/6）；最终真跑时恢复成功——公共实例可用性随出口与时点波动，
  生产建议自托管。
- SMZDM 直连：HTTP 202 JS 挑战页（probe7），按红线不绕过。
- 京东 p.3.cn：DNS 已失效（上游项目 2026 实测标注），未接入。
- OFF 旧搜索接口 search.pl：503 两次；改用 search.openfoodfacts.org 成功。
