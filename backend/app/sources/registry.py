
from .. import db
import os

SOURCES = [
    {"id":"bilibili-popular","name":"B站热门","platform":"bilibili","tier":"A","method":"公开 API 真请求","default_status":"available","detail":"公开接口，refresh 时真请求验证"},
    {"id":"hackernews-algolia","name":"Hacker News","platform":"hackernews","tier":"A","method":"Algolia API 真请求","default_status":"available","detail":"公开接口，refresh 时真请求验证"},
    {"id":"36kr-rss","name":"36氪 RSS","platform":"36kr","tier":"A","method":"RSS 真请求","default_status":"available","detail":"公开 RSS，refresh 时真请求验证（实测可能返回 HTML，容错标注）"},
    {"id":"mediacrawler","name":"MediaCrawler 导入兼容","platform":"multi","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅做导出 JSON/CSV 导入兼容，不内置抓取代码"},
    {"id":"spider-xhs","name":"Spider_XHS 导入兼容","platform":"xiaohongshu","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅导入兼容，需用户自备授权导出"},
    {"id":"marketspider","name":"MarketSpider 导入兼容","platform":"multi","tier":"B","method":"导出文件导入（默认关）","default_status":"available","detail":"仅导入兼容，默认关"},
    {"id":"cn-ecommerce-search","name":"cn-ecommerce-search MCP","platform":"multi","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 MCP 环境变量，默认关"},
    {"id":"sorftime","name":"Sorftime MCP","platform":"amazon","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 SORFTIME 环境变量，默认关"},
    {"id":"zoodata","name":"ZooData MCP","platform":"multi","tier":"MCP","method":"MCP 适配器骨架","default_status":"not_configured","detail":"未配置 MCP 环境变量，默认关"},
    {"id":"manual-import","name":"手动 JSON 导入","platform":"multi","tier":"C","method":"POST /api/sources/import","default_status":"available","detail":"单次上限 500 条，逐条校验"},
]

def list_sources():
    status=db.get_source_status()
    out=[]
    for s in SOURCES:
        st=status.get(s["id"])
        out.append({"id":s["id"],"name":s["name"],"platform":s["platform"],"tier":s["tier"],"method":s["method"],
            "status": st["status"] if st else s["default_status"],
            "last_checked": st["last_checked"] if st else None,
            "detail": st["detail"] if st else s["detail"]})
    return {"items": out}
