# 数据源覆盖矩阵

CommercePilot 的数据层分三层 + MCP。原则：**真请求验证成功才标「已接入」，
失败如实标；演示数据永远带 `is_demo=true`；不内置第三方爬虫代码，不做
验证码破解、假账号或绕登录墙。**

## 覆盖矩阵

| 数据源 | 平台 | 层级 | 接入方式 | 状态 | 最近验证 |
|---|---|---|---|---|---|
| B站热门公开接口 | Bilibili | A | 公开 HTTP 接口 `api.bilibili.com/x/web-interface/popular` | 已接入（真请求 200） | 2026-12-13 |
| Hacker News | HN | A | Algolia 公开 API `hn.algolia.com/api/v1/search` | 已接入（真请求 200） | 2026-12-13 |
| 36氪 RSS | 36氪 | A | RSS `36kr.com/feed` | 可达但内容非 RSS（200 返回 HTML 页，解析 0 条） | 2026-12-13 |
| MediaCrawler | 小红书/抖音/B站/微博/知乎/快手 | B | 用户本地运行后导出 JSON/CSV，经 `/api/sources/import` 导入 | 适配器就绪（默认关） | — |
| Spider_XHS | 小红书 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — |
| MarketSpider | 淘宝/京东/1688 | B | 同上，导出导入兼容 | 适配器就绪（默认关） | — |
| cn-ecommerce-search (Shopme MCP) | 淘宝/天猫/京东/拼多多/1688/速卖通/抖音/小红书 | MCP | MCP `search_products` / `get_product_detail`，免 Key | 未配置（骨架+健康检查就绪） | — |
| Sorftime Seller Agent MCP | Amazon/Walmart/TikTok Shop/Shopee/TEMU/1688 | MCP | MCP 工具集 | 未配置（骨架+健康检查就绪） | — |
| ZooData Skills | Amazon | MCP | 技能/API | 未配置（骨架就绪） | — |
| 手动导入 | 任意 | C | `POST /api/sources/import` JSON（模板见下） | 已接入 | 2026-12-13（测试覆盖） |
| 演示种子数据 | — | 演示 | 内置 `backend/app/seed.py` | 演示专用，`is_demo=true` | — |

## A 层真请求验证证据（2026-12-13）

在本机环境以真实 HTTP 请求探测（经 egress 代理，系统 CA）：

- `GET https://api.bilibili.com/x/web-interface/popular?ps=5&pn=1`
  → **200**，JSON `{"code":0,"message":"OK",...}`，含热门视频列表。
- `GET https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=5`
  → **200**，含 `hits` 数组。
- `GET https://36kr.com/feed` → **200**，但返回 HTML 页面而非 RSS XML；
  适配器容错解析，0 条时在矩阵 detail 标注「可达但内容非 RSS」。

运行时可通过 `POST /api/sources/refresh` 重新拉取 A 层，状态与
`last_checked` 随之更新；失败时状态记 `failed` 并附错误摘要，绝不用
演示数据冒充。

## B 层授权适配器（默认关）

以下开源项目由用户自行在其环境运行，CommercePilot 只做**导出格式导入
兼容**，不打包其代码：

- [NanmiCoder/MediaCrawler](https://github.com/NanmiCoder/MediaCrawler)
  （~27.7k stars）：小红书/抖音/B站/微博/知乎/贴吧/快手多平台采集。
- [cv-cat/Spider_XHS](https://github.com/cv-cat/Spider_XHS)：小红书全场景采集。
- [zhangjiancong/MarketSpider](https://github.com/zhangjiancong/MarketSpider)：
  淘宝/京东/1688 商品采集。

导入格式（MediaCrawler 导出字段的子集即可）：

```json
{
  "source_name": "mediacrawler-xhs",
  "records": [
    {"platform": "xiaohongshu", "title": "笔记标题",
     "url": "https://www.xiaohongshu.com/explore/...",
     "likes": 1200, "comments": 86, "ts": "2026-12-13T10:00:00+08:00"}
  ]
}
```

必填：`platform` / `title` / `url`；单次上限 500 条；非法条目逐条返回
错误原因。导入数据 `is_demo=false`，进入证据池参与热点佐证。

## MCP 数据源（默认关，配置即用）

- [ITemperor/cn-ecommerce-search](https://github.com/ITemperor/cn-ecommerce-search)：
  Shopme MCP，8 个国内平台 `search_products` / `get_product_detail`，免 Key。
- [DannylydST/sorftime-seller-agent](https://github.com/DannylydST/sorftime-seller-agent)：
  Sorftime MCP，Amazon/Walmart/TikTok Shop/Shopee/TEMU/1688 等 132 个工具。
- [SerendipityOneInc/ZooData-Skills](https://github.com/SerendipityOneInc/ZooData-Skills)：
  Amazon 商品/关键词数据技能。

配置方式：设置环境变量 `COMMERCEPILOT_MCP_CN_ECOMMERCE=1` /
`COMMERCEPILOT_MCP_SORFTIME=1` 并按各项目文档启动其 MCP 服务；
`GET /api/sources` 的健康检查会探测配置状态。未配置时 UI 明示「未配置」，
选品/热点结论只基于已有证据，不编造 MCP 数据。所有 MCP 工具在
`backend/app/agents/tools_registry.py` 单点注册，SDK 节点与图节点共用。

## 参考架构（未打包代码）

- [suryatc547/ecom-intel-agent](https://github.com/suryatc547/ecom-intel-agent)：
  LangGraph 竞品情报三节点（Searcher/Scraper/Analyst）。
- [wangdw495/ecommerce-price-analysis](https://github.com/wangdw495/ecommerce-price-analysis)：
  多平台价格监控与分析。
- [MeRay-dev/awesome-ecommerce-retail-tools](https://github.com/MeRay-dev/awesome-ecommerce-retail-tools)：
  国内电商开源工具选型清单（本矩阵 B 层选型来源）。

## 演示数据声明

内置种子数据（宠物用品/汽车用品/家居小电/美妆个护/户外品类、虚构品牌、
示例工单）全部为演示数据，API 与 UI 均带 `is_demo=true` 与水印文案，
不得当作真实市场数据引用。真实结论只来自 A 层真请求、B 层导入与
已配置的 MCP 源。
