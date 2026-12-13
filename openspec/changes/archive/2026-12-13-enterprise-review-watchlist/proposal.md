# Change: 经营复盘 + 热点商家化（企业级 P0-7/P0-8）

## Why

企业级审计结论：系统能产出选品结论，但结论从未被事后验证——无订单/
销售数据入口，cases 只存结论不存结果（无 outcome），商家无法回答
「上次听你的上架了，到底赚没赚」。热点日报是全网聚合 top5，与商家
经营的品类无关，推给商家是噪音；推送失败被静默吞掉，无重试无告警。
单商家真实闭环的最后一环是复盘：结论 → 上架 → 销售 → 回填 → 命中率
→ 反哺下一次选品。本变更补齐这一环，并把热点日报商家化。

## What Changes

- 销售数据导入：商家后台订单/销售 CSV 导入（淘宝/拼多多常见导出
  列名映射配置，含别名与自定义映射），落库 sales_records
  （日期/商品/品类/销量/金额/退款/成本可选），导入报告
  （成功/跳过/失败行与原因）与内容哈希去重（重复导入不重复落库）。
- 结论事后验证：cases 增加 outcome 回填（是否上架、上架日期、
  关联商品、实际销量、实际毛利、备注），回填后可由销售数据自动
  汇总关联商品销量辅助核对；复盘报表接口：选品结论命中率
  （verdict=go 且已回填的案例中实际毛利为正比例）、品类毛利排行
  （按 sales_records 品类聚合毛利/销量/退款率）、客服量与响应
  时效周报（近 7 天工单量、平均首次响应、超时数、分类分布）。
- watchlist 商家化：商家关注类目/关键词/竞品词配置（增删查）；
  热点日报按相关性过滤排序——命中 watchlist 的条目优先并标注
  命中词与命中类型，未命中条目降权保留（不丢弃全网视野）；
  日报每条带「一键发起选品分析」参数（关键词/市场），供前端
  直接跳转分析。
- 推送可靠性：热点日报推送失败指数退避重试 3 次（1s/2s/4s，
  可注入 sleep 便于测试），最近推送结果（成功/失败、尝试次数、
  时间、错误）持久化并在状态接口暴露；重试耗尽仍失败时状态
  明示 failed，不静默。

## Impact

- 新增：backend/app/services/sales.py、watchlist.py、review.py、
  review_router.py；cases.py 增加 outcome 回填；automation.py
  热点日报改为 watchlist 过滤 + 推送重试。
- 数据：新增表 sales_records、watchlist_items、push_status；
  cases 表增量迁移 outcome 相关列（旧数据 outcome 为空，语义为
  未回填）。
- 接口（协调者合并 main.py 时挂载 review_router）：
  POST /api/sales/import、GET /api/sales/summary、
  POST /api/cases/{case_id}/outcome、GET /api/review/report、
  GET/POST/DELETE /api/watchlist、GET /api/automation/push-status。
- 不改 selection.py 与 frontend/；演示数据诚实标注不变，复盘样本
  数据标注为测试数据。
