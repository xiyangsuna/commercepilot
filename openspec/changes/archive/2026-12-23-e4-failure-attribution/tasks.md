# Tasks

- [x] 1.1 归因引擎 observability_attribution.py：环节五分类+未知、budget/approval/evidence_gap 标签、置信度、信号证据引用；规则优先、模型可选无 key 诚实降级
- [x] 1.2 落表 run_failure_attribution（run_id 外键/幂等水位）+ E1 消费挂钩自动归因（失败隔离）+ 存量 backfill
- [x] 1.3 聚合 API + 详情回放入口 + 回流候选生成（表+attribution_candidates.jsonl，指纹去重，来源 run 标注）
- [x] 2.1 前端 AttributionPanel（白底默认、分布/列表/详情/候选按钮、零裸 JSON）+ api.ts 类型；AdminPages 最小挂载
- [x] 2.2 新增测试 test_observability_attribution_e4.py（五分类/资格判定/幂等/聚合/候选去重/API 权限/无 key 降级）；SQLite+真实 PG 15434 独立库、basetemp 指 workspace、时间断言相对化
- [x] 3.1 真实存量只读归因分布报告 + ≥5 条真实回流候选落文件（backend/evidence/e4-attribution/，标注口径）
- [x] 3.2 前端构建 grep dist/assets localhost:8000 为空；截图 docs/screenshots/v30-e4-m3/e4-*.png（白底默认态）；汇报改动清单/共享文件增量/遗留缺口
