from .. import db
import os

# ttl_seconds: refresh 时按此判断是否真请求（探针报告 docs/v02-sources-probe.md）
SOURCES = [
    {"id":"bilibili-popular","name":"B站热门","platform":"bilibili","tier":"A","method":"公开 API 真请求","default_status":"available","detail":"公开接口，refresh 时真请求验证","ttl_seconds":600},
    {"id":"hackernews-algolia","name":"Hacker News","platform":"hackernews","tier":"A","method":"Algolia API 真请求","default_status":"available","detail":"公开接口，refresh 时真请求验证","ttl_seconds":600},
    {"id":"weibo-hotsearch","name":"微博热搜","platform":"weibo","tier":"A","method":"公开接口真请求","default_status":"available","detail":"探针验证 connected（50 条含热度）；refresh 时真请求复验","ttl_seconds":300},
    {"id":"v2ex-hot","name":"V2EX 热门","platform":"v2ex","tier":"A","method":"公开 API 真请求","default_status":"available","detail":"探针验证 connected（10 条）；promotions 节点降权标注","ttl_seconds":600},
    {"id":"sspai-rss","name":"少数派 RSS","platform":"sspai","tier":"A","method":"RSS 真请求","default_status":"available","detail":"探针验证 connected（标准 RSS 2.0）","ttl_seconds":1800},
    {"id":"juejin-rank","name":"掘金热榜","platform":"juejin","tier":"A","method":"公开接口真请求","default_status":"available","detail":"探针验证 connected（article_rank 50 条）","ttl_seconds":600},
    {"id":"36kr-rss","name":"36氪 RSS","platform":"36kr","tier":"A","method":"RSS 真请求","default_status":"failed","detail":"探针复核 failed：全入口 WAF 验证挑战假 200，免验证公开入口不可用；可走用户授权导入","ttl_seconds":3600},
    {"id":"zhihu-hot","name":"知乎热榜","platform":"zhihu","tier":"A","method":"公开接口真请求","default_status":"failed","detail":"探针验证 failed：API 401 需登录、网页 403 反爬挑战；免登录不可用，可走用户授权导入","ttl_seconds":3600},
    {"id":"spider-xhs","name":"Spider_XHS（可选外部工具）","platform":"xiaohongshu","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"可选外部工具，不并入代码：Spider_XHS 无开源许可证（默认保留所有权利），仅做其导出文件的导入兼容；使用该工具采集的授权与合规风险由使用者自担，需用户自备授权导出","ttl_seconds":None},
    {"id":"rsshub","name":"RSSHub 路由聚合（整服务）","platform":"multi","tier":"EXT","method":"独立服务 HTTP 调用（自托管默认）","default_status":"needs_config","detail":"DIYgod/RSSHub（AGPL-3.0）独立服务调用无传染：docker compose 自托管 rsshub 服务（RSSHUB_BASE_URL，默认 http://rsshub:1200），或 RSSHUB_USE_PUBLIC=1 用公共实例 rsshub.app。默认路由：微博热搜/知乎热榜/36氪热榜/B站热门，RSSHUB_ROUTES 可配","ttl_seconds":600},
    {"id":"trendradar","name":"TrendRadar 聚合（整服务）","platform":"multi","tier":"EXT","method":"独立部署 feed 拉取","default_status":"needs_config","detail":"sansan0/TrendRadar（GPL-3.0）独立部署（官方镜像 wantcat/trendradar，compose profile trendradar）：TRENDRADAR_FEED_URL 指向其聚合 feed 后启用；未部署时 needs_config，现有公开源照常。只拉取数据不并入代码","ttl_seconds":600},
    {"id":"douyin-evil0ctal","name":"抖音热搜（整服务·可选）","platform":"douyin","tier":"EXT","method":"独立服务 HTTP 调用（默认关）","default_status":"needs_config","detail":"Evil0ctal/Douyin_TikTok_Download_API（Apache-2.0）整服务可选：设置 DOUYIN_API_BASE_URL 后启用。公开数据采集存在平台条款灰区，启用者自担合规风险","ttl_seconds":600},
    {"id":"marketspider","name":"MarketSpider 导入兼容","platform":"multi","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅导入兼容，默认关","ttl_seconds":None},
    {"id":"taobao-affiliate","name":"淘宝联盟 TOP（官方）","platform":"taobao/tmall","tier":"A","method":"官方联盟 API（自研签名）","default_status":"needs_key","detail":"主数据源：tbk.dg.material.optional 物料搜索（券后价/佣金/近30天销量）+ tbk.item.info.get。配置 TAOBAO_APP_KEY/TAOBAO_APP_SECRET/TAOBAO_ADZONE_ID 后启用（淘宝联盟后台 pub.alimama.com 注册）；联盟库无结果作信号呈现（长尾货未参加推广）","ttl_seconds":21600},
    {"id":"jd-union","name":"京东联盟（官方）","platform":"jd","tier":"A","method":"官方联盟 API（自研签名）","default_status":"needs_key","detail":"主数据源：jd.union.open.goods.query 关键词搜索（需申请权限，未获批自动降级 jingfen 精选并明示）。配置 JD_APP_KEY/JD_APP_SECRET 后启用（京东联盟 union.jd.com 注册）","ttl_seconds":21600},
    {"id":"pdd-ddk","name":"多多进宝（官方）","platform":"pdd","tier":"A","method":"官方联盟 API（自研签名）","default_status":"needs_key","detail":"主数据源：pdd.ddk.goods.search（券后拼单价/销量/佣金率）。配置 PDD_CLIENT_ID/PDD_CLIENT_SECRET/PDD_PID 后启用（多多进宝 jinbao.pinduoduo.com 注册）；3C 大件覆盖弱、配件类正常，空结果作信号呈现","ttl_seconds":21600},
    {"id":"alibaba-1688-api","name":"1688 官方 API（骨架）","platform":"1688","tier":"A","method":"官方 API 骨架","default_status":"needs_license","detail":"1688 官方 API 需企业认证（营业执照），当前未认证：仅接口骨架，状态 needs_license；批发价走商家成本配置（手动录入/供应商报价 CSV 导入）","ttl_seconds":None},
    {"id":"shopme","name":"Shopme 商品搜索（补充源）","platform":"taobao/tmall/xhs","tier":"A","method":"HTTPS 直连（审查后）","default_status":"needs_key","detail":"补充源（来源不透明，不作主线）：服务端已关闭免 Key（401），配置 SHOPME_API_KEY 后启用；仅淘宝/天猫/小红书零售价，无 1688 工厂价。搜索词发往 api.shopmeagent.com。申请: navi@shopmeagent.com","ttl_seconds":21600},
    {"id":"suning","name":"苏宁易购搜索（SSR）","platform":"suning","tier":"A","method":"搜索页 SSR 解析","default_status":"available","detail":"探针验证 connected（部分）：真实标题/品牌/链接可得；价格异步加载，内嵌 JSON 提取不到时 price_cny=None 并明示。低频+缓存 6h","ttl_seconds":21600},
    {"id":"bilibili-demand","name":"B站搜索需求证据","platform":"bilibili","tier":"A","method":"search/all/v2 真请求","default_status":"available","detail":"探针验证 connected：视频量/播放量需求证据（内容热度非销量）；间隔≥2s+缓存 1h+412 退避","ttl_seconds":3600},
    {"id":"jd-search","name":"京东搜索","platform":"jd","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证 failed：风控拦截（risk_handler），免登录路线不可用，不绕过","ttl_seconds":None},
    {"id":"taobao-1688","name":"淘宝/1688 搜索","platform":"taobao/1688","tier":"A","method":"公开搜索页","default_status":"needs_login","detail":"探针验证：需登录态，免登录不可用；1688 供应价走用户授权适配器/手动导入（B/C 层）","ttl_seconds":None},
    {"id":"pdd-search","name":"拼多多搜索","platform":"pdd","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证 failed：缺请求签名，免登录路线不可用，不绕过","ttl_seconds":None},
    {"id":"smzdm","name":"什么值得买","platform":"smzdm","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证：WAF 拦截，待真实浏览器路线验证（不在后端直连范围）","ttl_seconds":None},
    {"id":"sorftime","name":"Sorftime MCP","platform":"amazon","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 SORFTIME_KEY：握手可达但工具目录被鉴权闸门隐藏（needs_key）；open.sorftime.com 免费领取 Account-SK","ttl_seconds":None},
    {"id":"zoodata","name":"ZooData MCP","platform":"multi","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 MCP 环境变量，默认关","ttl_seconds":None},
    {"id":"manual-import","name":"手动 JSON 导入","platform":"multi","tier":"C","method":"POST /api/sources/import","default_status":"available","detail":"单次上限 500 条，逐条校验","ttl_seconds":None},
    # S 线 GitHub 借用接入（deep2-datasources）：借用决策见 docs/data-sources.md
    {"id":"gh-newsnow","name":"NewsNow 热点聚合（借用）","platform":"multi","tier":"EXT","method":"独立服务 HTTP 调用（公共实例默认）","default_status":"available","detail":"newsnext/newsnow（MIT）公开实例 API：头条/百度/抖音/华尔街见闻/财联社等免登录榜单；NEWSNOW_BASE_URL 可切自托管。上游已宣布 NewsNext 继任、暂停接受贡献","ttl_seconds":600},
    {"id":"gh-dailyhot","name":"DailyHotApi 热点聚合（借用）","platform":"multi","tier":"EXT","method":"独立服务 HTTP 调用（自托管）","default_status":"needs_config","detail":"imsyy/DailyHotApi（MIT）：官方公共演示实例自本机出口不可达（2026-12-14 实测）；自托管官方镜像 imsyy/dailyhot-api 后设 DAILYHOT_BASE_URL 启用。只启用免登录路由","ttl_seconds":600},
    {"id":"gh-suning-price","name":"苏宁带价样本（DS 公开价接口）","platform":"suning","tier":"A","method":"搜索页 SSR + ds.suning.com 公开价格接口","default_status":"available","detail":"苏宁搜索页自带公开价格接口 generalForTile 批量取价（免登录无签名，城市码025口径）：真实标题+零售价带价样本；缓存 6h 低频","ttl_seconds":21600},
    {"id":"gh-smzdm","name":"什么值得买好价（RSSHub 路由借用）","platform":"multi","tier":"EXT","method":"RSSHub 独立服务路由调用","default_status":"available","detail":"DIYgod/RSSHub（AGPL-3.0）/smzdm/keyword 路由：好价标题明示到手价解析为带价样本。自托管 RSSHub 优先、官方公共实例兜底；2026-12-14 实测公共实例自本机出口不可用，失败如实降级。排行榜路由需登录 Cookie 不借用","ttl_seconds":21600},
    {"id":"gh-openprices","name":"Open Prices 跨境带价（借用）","platform":"openprices","tier":"A","method":"公开 API 真请求","default_status":"available","detail":"openfoodfacts/open-prices（数据 ODbL）众包真实零售价：OFF 检索+价格查询，样本带采集日期与署名；食品杂货类跨境带价样本，不做汇率换算","ttl_seconds":21600},
    {"id":"open-meteo-weather","name":"Open-Meteo 天气（公开 API）","platform":"weather","tier":"A","method":"公开 API 真请求（免密钥）","default_status":"available","detail":"Open-Meteo 地理编码+预报（CC BY 4.0）：选品季节性/物流时效/大促天气风险；每次真实查询更新探活状态与延迟，响应带 data_time，缓存 30min","ttl_seconds":1800},
    # 数据真实性硬门线（2026-12-16）：crawl4ai 借用接入，借用决策见 docs/borrow-list.md
    {"id":"frankfurter-fx","name":"Frankfurter 汇率（公开 API）","platform":"fx","tier":"A","method":"公开 API 真请求（免密钥）","default_status":"available","detail":"lineofflight/frankfurter（开源，ECB 参考汇率）：跨境选品币种换算；备用 ExchangeRate-API open endpoint；每次真实查询更新探活，缓存 6h。参考汇率非可成交价","ttl_seconds":21600},
    {"id":"holiday-cn","name":"中国节假日日历（开源数据）","platform":"calendar","tier":"A","method":"公开 JSON 真请求（jsDelivr CDN）","default_status":"available","detail":"NateScarlet/holiday-cn（MIT）：国务院放假安排结构化数据，大促排期/物流时效/客服排班；双源（jsDelivr+GitHub raw），缓存 7d","ttl_seconds":604800},
    {"id":"crawl4ai-web","name":"Crawl4AI 公开网页抽取（借用）","platform":"web","tier":"EXT","method":"公开页面结构化抽取（crawl4ai）","default_status":"needs_config","detail":"unclecode/crawl4ai（Apache-2.0）公开商品/竞品/榜单页结构化抽取：配置 CRAWL4AI_ALLOWLIST_DOMAINS（可抓取域名白名单）+ CRAWL4AI_SEARCH_URL_TEMPLATES 后启用；只抓公开免登录页面，尊重 robots.txt 与限流（间隔+UA 明示），不绕登录墙/验证码/反爬。证据等级 web_extracted（网页抽取·待核验，带来源 URL/抓取时间/内容哈希/置信度），单独不支撑 go 结论","ttl_seconds":21600},
    # 证据不足清零·数据面线（2026-12-17）：GDELT 新源，借用决策见 docs/borrow-list.md
    {"id":"gdelt-news","name":"GDELT 全球新闻（公开 API）","platform":"gdelt","tier":"A","method":"公开 API 真请求（免密钥）","default_status":"available","detail":"GDELT Project DOC 2.0 API（api.gdeltproject.org）：全球新闻舆情/跨境事件佐证，证据等级 api_direct；限速 1 次/5s/IP，5s 节流+30min 缓存+429 退避重试；2026-12-17 实测：共享出口 IP 多次 429/超时后真请求 200 成功（25 条，延迟 26.5s，落库带 source/data_time/content_hash），失败诚实降级不伪造条目","ttl_seconds":1800},
]

_AFFILIATE_ENV = {
    "taobao-affiliate": (("TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID"), "淘宝联盟"),
    "jd-union": (("JD_APP_KEY", "JD_APP_SECRET"), "京东联盟"),
    "pdd-ddk": (("PDD_CLIENT_ID", "PDD_CLIENT_SECRET"), "多多进宝"),
}

def _dynamic_status(s):
    """key 型源的静态状态（不发网络请求）。"""
    if s["id"] in _AFFILIATE_ENV:
        envs, label = _AFFILIATE_ENV[s["id"]]
        if all(os.environ.get(e) for e in envs):
            # 已配置≠已验证：无探活记录时明示未验证，禁止造假 connected
            return "available", f"已配置{label}密钥（{'/'.join(envs)}）；连通性尚未探活验证，数据源刷新时真请求验证"
        return "needs_key", s["detail"]
    if s["id"] == "alibaba-1688-api":
        return "needs_license", s["detail"]
    if s["id"] == "shopme":
        if os.environ.get("SHOPME_API_KEY"):
            return "available", "已配置 SHOPME_API_KEY（header 名待官方确认）；以实际搜索调用为准。搜索词发往 api.shopmeagent.com"
        return "needs_key", s["detail"]
    if s["id"] == "sorftime":
        from .sorftime import static_status
        st = static_status()
        # status 保持 not_configured 兼容 v0.1 语义，needs_key 细节在 health_status/detail 明示
        return ("not_configured" if st["status"] == "needs_key" else st["status"]), st["detail"]
    if s["id"] in ("rsshub", "trendradar", "douyin-evil0ctal"):
        from . import borrowed_hotspots as bh
        fn = {"rsshub": bh.rsshub_status, "trendradar": bh.trendradar_status,
              "douyin-evil0ctal": bh.douyin_status}[s["id"]]
        st = fn()
        return st["status"], st["detail"]
    if s["id"] == "gh-newsnow":
        from .gh_newsnow import newsnow_status
        st = newsnow_status()
        return st["status"], st["detail"]
    if s["id"] == "gh-dailyhot":
        from .gh_dailyhot import dailyhot_status
        st = dailyhot_status()
        return st["status"], st["detail"]
    if s["id"] == "crawl4ai-web":
        from .crawl4ai_source import static_status
        st = static_status()
        return st["status"], st["detail"]
    return None, None

def list_sources():
    """数据源状态：只呈现真实探活/刷新结果，禁止造假 connected。

    状态优先级：持久化真探活状态（source_status）> 探活元数据 >
    密钥配置静态状态 > 注册表默认。逐源附最近检查时间、最近成功
    时间（data_time）、最近延迟、最近错误与最近条数。
    """
    from .cache_layer import get_all_probes
    status=db.get_source_status()
    probes=get_all_probes()
    out=[]
    for s in SOURCES:
        st=status.get(s["id"])
        probe=probes.get(s["id"]) or {}
        dyn_status, dyn_detail = _dynamic_status(s)
        entry={"id":s["id"],"name":s["name"],"platform":s["platform"],"tier":s["tier"],"method":s["method"],
            "status": (st["status"] if st else None) or probe.get("status") or dyn_status or s["default_status"],
            "last_checked": (st["last_checked"] if st else None) or probe.get("checked_at"),
            "last_ok_at": st.get("last_ok_at") if st else None,
            "data_time": st.get("last_ok_at") if st else None,
            "last_count": st.get("last_count") if st else probe.get("count"),
            "last_latency_ms": probe.get("latency_ms"),
            "last_error": probe.get("error"),
            "probe_checked_at": probe.get("checked_at"),
            "probe_ok": probe.get("ok"),
            "ttl_seconds": s.get("ttl_seconds"),
            "detail": (st["detail"] if st else None) or probe.get("detail") or dyn_detail or s["detail"]}
        if s["id"] == "sorftime":
            from .sorftime import static_status
            entry["health_status"] = static_status()["status"]
        if s["id"] == "shopme":
            entry["health_status"] = "ok" if os.environ.get("SHOPME_API_KEY") else "needs_key"
            entry["data_egress"] = "搜索关键词与商品 ID/URL 以明文 JSON 发往 api.shopmeagent.com（Shopme 服务器）"
        if s["id"] in ("rsshub", "trendradar", "douyin-evil0ctal", "gh-newsnow", "gh-dailyhot", "gh-smzdm"):
            entry["health_status"] = entry["status"]
            entry["borrowed_service"] = True
        if s["id"] == "crawl4ai-web":
            entry["health_status"] = entry["status"]
            entry["borrowed_service"] = True
            entry["truth_tier"] = "web_extracted"
            entry["truth_tier_label"] = "网页抽取·待核验"
        if s["id"] == "spider-xhs":
            entry["license_risk"] = "无开源许可证：仅可选外部工具导入兼容，不并入代码"
        out.append(entry)
    return {"items": out}
