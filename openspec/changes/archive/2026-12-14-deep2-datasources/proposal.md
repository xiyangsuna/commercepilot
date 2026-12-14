# Change: 第二轮深度优化 S 线 — 数据源接入借用 GitHub 开源方法

## Why

无 key 时真实数据缺口实测（docs/data-sources.md 现状）：选品带价样本为 0
（苏宁只有标题、价格异步加载取不到；淘宝/京东/拼多多公开页全部被风控/登录墙/
签名拦截；三家官方联盟 API needs_key）；热点缺知乎/36氪（直连 failed）、
抖音/头条/百度无源；跨境带价样本为 0（Sorftime needs_key）。
用户方法指令与铁律：官方 API > GitHub 成熟开源项目的接入方法（开源采集器/
聚合器/RSSHub 类路由/公开数据镜像）> 自研薄客户端；GitHub 有现成实现就
直接集成，自研项必须附「无成熟项目覆盖」核查结论。

## What Changes

- 借用调研（许可证/活跃/star/方法合规性逐项核查，决策落 docs/data-sources.md）：
  - 热点聚合：imsyy/DailyHotApi（MIT，~4.1k stars，2026-12 仍在推送）——
    公共演示实例 api-hot.imsyy.top 直连 + DAILYHOT_BASE_URL 自托管覆盖；
    只启用免登录路由（头条/百度/知乎/36氪/抖音等以真跑为准）。
  - 带价好价：DIYgod/RSSHub（AGPL-3.0，独立服务调用）`/smzdm/keyword/:keyword`
    路由——什么值得买好价条目标题含真实到手价，解析为带价选品样本；
    RSSHub 基址复用既有解析（自托管优先，公共实例兜底），缓存 6h 低频。
  - 跨境带价：openfoodfacts/open-prices（代码 AGPL-3.0、数据 ODbL）公开
    API——众包真实零售价（食品杂货类），按 OFF 商品检索 + 价格查询产出
    跨境带价样本，价格带采集日期与 ODbL 署名。
  - 评估不借用（写明原因）：newsnext/newsnow（MIT 22.6k stars 但贡献冻结、
    与 DailyHotApi 重叠，留作备选）；goesByhc/cn-scraper-mcp 与
    JeremyDong22/taobao_mcp（淘宝/京东/拼多多需登录 Cookie/浏览器指纹，
    触红线）；京东 p.3.cn 价格接口（DNS 已死）；huizhek 历史价 API
    （第三方不透明接口）；苏宁网盟官方 API（needs_key，归联盟线候选，
    本线不改联盟客户端）；付费数据 API（JustOneAPI/EveryInfra，非开源方法）。
- 接入实现（薄适配层，backend/app/sources/gh_*.py 新文件）：
  - gh_dailyhot.py：DailyHotApi 热点适配器（证据条目产出，单路由失败不拖垮整源）。
  - gh_smzdm.py：SMZDM 好价 DomesticPriceProvider（标题价解析 + 商城识别 +
    price_note 明示好价口径），注册进 domestic_price 回退链（苏宁之后）。
  - gh_openprices.py：Open Prices 跨境带价 provider（platform=openprices，
    仅跨境食品杂货类，currency 按源数据，price_note 含采集日期）。
  - 注册最小扩展：registry.py 新增 3 条源登记 + dynamic status；
    public_sources.py FETCHERS 追加 gh-dailyhot；domestic_price.py
    _providers 追加两个 provider（改动在汇报中说明）。
- 验收：每源真实跑通证据落 backend/evidence/deep2-datasources/
  （条数/成功率/新鲜度）；带价样本真跑选品验证给出样本数；
  backend/tests/test_datasources_gh.py 覆盖解析/降级 mock 路径。

## Impact

- Affected specs: gh-datasources（新）
- Affected code: backend/app/sources/gh_dailyhot.py、gh_smzdm.py、
  gh_openprices.py（新）；registry.py / public_sources.py / domestic_price.py
  最小注册扩展；backend/tests/test_datasources_gh.py（新）；
  docs/data-sources.md；backend/evidence/deep2-datasources/（新）
- 红线不变：只用公开免登录数据与开源项目公开方法；不绕登录墙、不破解
  验证码、不伪造账号、不高频抓取（每源验证请求个位数、正常 UA、
  尊重限流、缓存降频）；需登录态/验证码/账号池的方法一律不借用并写明。
- 约束：试用后端 8000 不重启；数字只写实测；不推送 GitHub。
