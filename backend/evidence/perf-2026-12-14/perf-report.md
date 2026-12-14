# CommercePilot 性能攻坚与链路保运转报告（2026-12-14）

口径：本机直连独立实例（端口 18077 + 独立 DB），不含隧道外网延迟。
原始数据：`baseline.json`（优化前）、`optimized-v2.json`（优化后）、`loop-runs.json`（3 次深度分析）。

## 慢因定位（基线）

| 端点 | 基线 P50 | 基线 P95 | 慢因 |
|---|---|---|---|
| POST /api/selection/analyze（车载收纳） | 33.7s | 46.7s | 9 个价格源串行拉取 + 零售/1688/B站三路串行；单源慢则全链等 |
| POST /api/selection/analyze（宠物用品） | 11.1s | 11.2s | 同上 |
| POST /api/selection/deep/distribution | 30.4s | 40.6s | 内部重复调用 analyze 拉源 |
| GET /api/hotspots | 15ms | 70ms | 已较快（证据池规模尚小），但每请求全表扫描 |
| GET /api/overview/bootstrap | 24ms | 72ms | 已有 5s 缓存 |
| GET /api/loop/runs | 14ms | 46ms | 正常 |

前端侧放大体感：骨架屏无耗时/超时兜底；202 轮询预算被首请求剩余时间误杀（60s 总上限）。

## 优化手段

1. **价格源并行 + 全局截止降级**（`sources/domestic_price.py`）：9 源 ThreadPool 并行，
   全局截止 6s（`CP_PROVIDER_TIMEOUT_S`），超时源标 `unreachable` 降级跳过，
   返回 `source_status` 逐源状态（ok/empty/needs_key/unreachable）。
2. **选品三路并行**（`services/selection.py`）：零售源/1688 工厂源/B站需求证据并行；
   需求证据等待上限 6s，超时降级为信号缺失。
3. **选品结果缓存 SWR**：新鲜 120s 直出；过期至 1800s 先出旧结果并标注
   `stale` + 后台单飞刷新；冷计算单飞（并发同词只拉源一次）；
   结果带 `cache.data_time`，前端明示数据时间与「刷新最新数据」强制重算入口；
   缓存键按 DB 路径隔离（商家成本随库变化不可混用）。
4. **启动预热**：热点全量缓存 + 关注词（含选品页默认落地词）候选池后台预热。
5. **热点全量缓存**：20s TTL 全量聚合复用再分页，响应带 `data_time`。
6. **前端兜底**：骨架屏显示真实耗时，8s 后明示慢因，45s 后给重试/取消；
   202 轮询预算独立 120s；选品页展示缓存数据时间、逐源状态、强制刷新按钮。
7. **链路保运转**：自主循环新增墙钟上限（默认 600s，`CP_LOOP_MAX_WALL_S`，
   触发 `wall_clock_timeout` 诚实停）；管理后台「核心 Agent 链路自检」
   （桥接源头探活/工具冒烟/最近运行/执行器，`GET/POST /api/observability/chain-health*`）。

## 优化后（optimized-v2）

| 端点 | 优化后 P50 | 优化后 P95 | 说明 |
|---|---|---|---|
| selection_analyze 车载收纳（缓存路径） | 83ms | 6.05s* | *首样本为冷查；缓存命中样本 75–83ms |
| selection_analyze 宠物用品（缓存路径） | 85ms | 6.07s* | 同上 |
| selection 冷查（force_refresh，防晒衣） | 6.05s | 6.05s | 全局截止封顶：最慢源 6s 内必返回部分结果 |
| selection 缓存命中（防晒衣） | 73ms | 73ms | 目标 P95 ≤2s 达成（缓存/预热路径） |
| selection_deep_distribution | 13ms | 14ms | 复用选品缓存，不再重复拉源（原 30s） |
| hotspots_list | 12ms | 53ms | 全量缓存 |
| overview_bootstrap | 77ms | 86ms | 维持毫秒级 |
| loop_runs_list | 8ms | 10ms | 维持 |

浏览器实测（dev 环境，含渲染）：选品页缓存复查点击→数据呈现 0.83s。
冷查首屏 ≈6s 上限（慢源封顶），骨架屏期间有耗时与来源状态明示，不再无限转圈。

## 3 次深度分析真实运行（loop-runs.json）

1. **经桥接源头**（run-1，loop-5e8f8fe9218b）：293s，2 步，证据 11 条，
   `bridge_transport=source`×3；`planner_finish` 后 Critic 诚实拦截
   （`blocked_by_critic`：联盟 key 未配、带价样本不足）——链路全程通，
   结论按产品规则拒绝编造。
2. **源头故障回退演练**（run-2，loop-aeba3e93ef6c）：源头指向坏端口，
   `submit_preferred` 自动回退文件队列（`bridge_transport=file-queue`×4、
   `fallback_used=file-queue`），254s，3 步，证据 11 条，全程完成。
3. **规则模式常规**（run-3）：首跑暴露真缺陷——`extract_keyword` 把指令套话
   「请基于真实竞品价格与需求证据给出结论」误当品类词，规则模式零证据。
   已修复（品类词表优先 + 指令套话停用词，附回归测试）；复跑 run-3b
   （loop-ddfc58c6dd56）：233s，11 步，证据 44 条，Critic 按带价样本口径
   诚实拦截。修复前 run-3 记录保留在 loop-runs.json 作对照。

每阶段有上界：工具超时（tools_robust）、桥接单次 240s、循环墙钟 600s、
步数 12、成本上限——无卡死路径。

## 回归测试

- 新增 `tests/test_perf_chain.py` 10 项：并行拉源、全局截止降级、缓存命中/过期/
  强制刷新、冷计算单飞、热点缓存、墙钟上限、链路自检端点（admin 200/operator 403）、
  关键词提取、源头回退文件队列。
- 受影响模块全量：195 passed（含 selection/hotspots/loop/bridge/contract 等 13 个文件）。
- 契约变更：`/api/hotspots` 响应新增 `data_time` 字段，契约测试已同步。
- 前端构建通过，`dist/assets` 无 `localhost:8000`。

## 截图

- `docs/screenshots/v14-ops-selection-fast.png`：选品页（数据时间/缓存标注/逐源状态/刷新入口）
- `docs/screenshots/v14-admin-chain-health.png`：管理后台链路自检卡片
