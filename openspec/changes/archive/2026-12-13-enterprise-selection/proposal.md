# Proposal: enterprise-selection 选品可信化

## Why

企业级审计实查：当前选品候选池是硬编码种子（`CANDIDATES_RAW`），
需求/竞争/趋势/风险四维分数是种子常数；无带价样本时价格与利润结论
回退演示价；拿货价不存在（`demo_estimate`）；利润参数写死
（运费 6%、平台费 8%、广告 10%、退货 8%）。单商家自用场景下，
这类结论不可信、不可行动。本变更把选品改造成真实信号驱动：
候选来自真实搜索聚合、评分来自真实信号、无数据明确拒绝结论、
成本来自商家自己的配置。

## What Changes

- 候选生成：真实商品按标题聚类成候选；无真实结果返回数据不足，
  不回退种子候选（`use_real=false` 的显式离线种子模式保留给
  评估确定性用途，并明确标注非真实结论）。
- 评分信号化：demand（样本量/销量/B站需求证据）、competition
  （店铺集中度/同款数量）、trend（需求与非演示热点速度）、
  risk（价格离散度/数据完整度）、margin（商家成本利润）；
  无信号维度明示缺失并降低置信度，不填常数。
- 取消演示回退：无带价样本或无拿货价时拒绝 `go` 结论，
  候选结论为 `insufficient_data`，结果含缺失项清单；
  `fallback_demo` 在真实路径恒为 false。
- 商家成本配置：拿货价（手动录入+供应商报价 CSV 导入）、
  运费模板、平台扣点、退货率、广告占比，按平台+类目（+产品键）
  存储于 SQLite 新表；analyze 全链路改用商家配置，结论标注
  成本口径与来源（商家录入/导入/1688 工厂价/缺失）。

## Impact

- Affected specs: product-selection（修改评分/结论需求，新增
  真实聚合与数据不足需求）、merchant-cost-config（新增）。
- Affected code: `backend/app/services/selection.py`（重写真实路径）、
  新增 `backend/app/services/merchant_config.py`；`sources/` 只读复用。
- API 兼容：`POST /api/selection/analyze` 响应保留既有字段，
  新增 `selection_status`、`missing_items`、候选 `confidence`/
  `missing_signals`/`cost_detail`；`verdict` 新增 `insufficient_data`。
- main.py 需新增商家成本配置 CRUD/导入端点（协调者合并接线）。
