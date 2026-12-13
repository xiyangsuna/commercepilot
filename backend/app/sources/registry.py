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
    {"id":"mediacrawler","name":"MediaCrawler 导入兼容","platform":"multi","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅做导出 JSON/CSV 导入兼容，不内置抓取代码","ttl_seconds":None},
    {"id":"spider-xhs","name":"Spider_XHS 导入兼容","platform":"xiaohongshu","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅导入兼容，需用户自备授权导出","ttl_seconds":None},
    {"id":"marketspider","name":"MarketSpider 导入兼容","platform":"multi","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅导入兼容，默认关","ttl_seconds":None},
    {"id":"shopme","name":"Shopme 商品搜索（直连）","platform":"taobao/tmall/xhs","tier":"A","method":"HTTPS 直连（审查后）","default_status":"needs_key","detail":"服务端已关闭免 Key（401）：配置 SHOPME_API_KEY 后启用；仅淘宝/天猫/小红书零售价，无 1688 工厂价。搜索词发往 api.shopmeagent.com。申请: navi@shopmeagent.com","ttl_seconds":21600},
    {"id":"suning","name":"苏宁易购搜索（SSR）","platform":"suning","tier":"A","method":"搜索页 SSR 解析","default_status":"available","detail":"探针验证 connected（部分）：真实标题/品牌/链接可得；价格异步加载，内嵌 JSON 提取不到时 price_cny=None 并明示。低频+缓存 6h","ttl_seconds":21600},
    {"id":"bilibili-demand","name":"B站搜索需求证据","platform":"bilibili","tier":"A","method":"search/all/v2 真请求","default_status":"available","detail":"探针验证 connected：视频量/播放量需求证据（内容热度非销量）；间隔≥2s+缓存 1h+412 退避","ttl_seconds":3600},
    {"id":"jd-search","name":"京东搜索","platform":"jd","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证 failed：风控拦截（risk_handler），免登录路线不可用，不绕过","ttl_seconds":None},
    {"id":"taobao-1688","name":"淘宝/1688 搜索","platform":"taobao/1688","tier":"A","method":"公开搜索页","default_status":"needs_login","detail":"探针验证：需登录态，免登录不可用；1688 供应价走用户授权适配器/手动导入（B/C 层）","ttl_seconds":None},
    {"id":"pdd-search","name":"拼多多搜索","platform":"pdd","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证 failed：缺请求签名，免登录路线不可用，不绕过","ttl_seconds":None},
    {"id":"smzdm","name":"什么值得买","platform":"smzdm","tier":"A","method":"公开搜索页","default_status":"failed","detail":"探针验证：WAF 拦截，待真实浏览器路线验证（不在后端直连范围）","ttl_seconds":None},
    {"id":"sorftime","name":"Sorftime MCP","platform":"amazon","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 SORFTIME_KEY：握手可达但工具目录被鉴权闸门隐藏（needs_key）；open.sorftime.com 免费领取 Account-SK","ttl_seconds":None},
    {"id":"zoodata","name":"ZooData MCP","platform":"multi","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 MCP 环境变量，默认关","ttl_seconds":None},
    {"id":"manual-import","name":"手动 JSON 导入","platform":"multi","tier":"C","method":"POST /api/sources/import","default_status":"available","detail":"单次上限 500 条，逐条校验","ttl_seconds":None},
]

def _dynamic_status(s):
    """key 型源的静态状态（不发网络请求）。"""
    if s["id"] == "shopme":
        if os.environ.get("SHOPME_API_KEY"):
            return "available", "已配置 SHOPME_API_KEY（header 名待官方确认）；以实际搜索调用为准。搜索词发往 api.shopmeagent.com"
        return "needs_key", s["detail"]
    if s["id"] == "sorftime":
        from .sorftime import static_status
        st = static_status()
        # status 保持 not_configured 兼容 v0.1 语义，needs_key 细节在 health_status/detail 明示
        return ("not_configured" if st["status"] == "needs_key" else st["status"]), st["detail"]
    return None, None

def list_sources():
    status=db.get_source_status()
    out=[]
    for s in SOURCES:
        st=status.get(s["id"])
        dyn_status, dyn_detail = _dynamic_status(s)
        entry={"id":s["id"],"name":s["name"],"platform":s["platform"],"tier":s["tier"],"method":s["method"],
            "status": (st["status"] if st else None) or dyn_status or s["default_status"],
            "last_checked": st["last_checked"] if st else None,
            "last_ok_at": st.get("last_ok_at") if st else None,
            "last_count": st.get("last_count") if st else None,
            "ttl_seconds": s.get("ttl_seconds"),
            "detail": (st["detail"] if st else None) or dyn_detail or s["detail"]}
        if s["id"] == "sorftime":
            from .sorftime import static_status
            entry["health_status"] = static_status()["status"]
        if s["id"] == "shopme":
            entry["health_status"] = "ok" if os.environ.get("SHOPME_API_KEY") else "needs_key"
            entry["data_egress"] = "搜索关键词与商品 ID/URL 以明文 JSON 发往 api.shopmeagent.com（Shopme 服务器）"
        out.append(entry)
    return {"items": out}
