# P0-7/P0-8 证据汇总（测试数据）

> 全部数据为构造的商家导出样本与回填样本，非真实经营数据。

## 导入
- 淘宝样本首次导入：成功 6，失败 1（坏行演示），去重 0
- 拼多多样本导入：成功 2
- 淘宝样本重复导入：成功 0，去重跳过 6

## 复盘
- go 结论命中率：0.75（样本 4，命中 3）
- 品类毛利排行：
  - 汽车用品：销量 15.0，金额 570.2，退款率 7.5%，毛利 243.2
  - 宠物用品：销量 3.0，金额 897.0，退款率 33.3%，毛利 58.0
  - 未分类：销量 5.0，金额 503.0，退款率 0.0%，毛利 None

## 热点商家化（样本热点）
- watchlist 命中 2 条，排序首条：车载香氛成冬季爆款（命中词 ['汽车用品']，一键分析 keyword=汽车用品）

## 推送重试
- 假通道两次失败后成功：status=success，attempts=3

明细见 import-report.json 与 review-report-sample.json。
## 热点聚合借用整服务（借用调研并入）

- RSSHub：自托管 compose 服务默认（diygod/rsshub），公共实例可选；
  默认路由微博热搜/知乎热榜/36氪热榜/B站热门，单路由失败不拖垮整源
  （tests/test_borrowed_hotspots.py 假客户端验证解析与容错）。
- TrendRadar：注册表 needs_config（未部署时现有公开源照常，
  refresh 标 needs_config 非 failed 已测）；JSON/RSS feed 解析已测。
- 抖音 Evil0ctal：默认关，注册表与状态明示平台条款灰区。
- Spider_XHS：无开源许可证，降为可选外部工具导入兼容，
  注册表 license_risk 与 docs/data-sources.md 已标注。
- 聚合去重：同话题多源合并（保留最高热度+合并来源标注）后
  统一 watchlist 过滤，已测。
