# deep2-gates 发布门禁报告（真跑）

生成时间：2026-12-14T01:29:27.502493+00:00。运行：`evidence/deep2-gates/run_gates.py`（独立临时 DB，不影响试用后端 8000）。数字均为本次实测。

## 总判定：通过（release allowed）

## 1. 发布门禁（eval 基线对比）

- 判定：release allowed（run eval-3ccee85e）
- 计数：pass 7 / fail 0 / skipped 0 / missing 0
- 基线生成：2026-12-13T13:33:17.764836+00:00

| 指标 | 当前 | 基线 | 差值 | 状态 |
|---|---|---|---|---|
| hit_rate | 1.0 | 1.0 | 0.0 | pass |
| spearman | 1.0 | 1.0 | 0.0 | pass |
| citation_coverage | 1.0 | 1.0 | 0.0 | pass |
| gold_agreement | 0.9286 | 0.9286 | 0.0 | pass |
| violation_rate | 0.0 | 0.0 | 0.0 | pass |
| calibration_error | 0.083 | 0.083 | 0.0 | pass |
| hallucination_rate_approx | 0.0 | 0.0 | 0.0 | pass |

## 2. 精准回归（九域映射选集真跑）

| 域 | 选集 | 用例（实测/样本） | hit_rate | 精准非全量 | 映射一致 |
|---|---|---|---|---|---|
| 客户中心（customers） | analysis,support | 33/33 | 1.0 | 是 | 是 |
| 数据分析（data_analysis） | analysis,hotspot | 34/34 | 1.0 | 是 | 是 |
| 库存履约（inventory） | analysis | 17/17 | 1.0 | 是 | 是 |
| 市场洞察（market_insight） | analysis,hotspot | 34/34 | 1.0 | 是 | 是 |
| 营销中心（marketing） | analysis,selection | 34/34 | 1.0 | 是 | 是 |
| 交易中心（orders） | analysis,support | 33/33 | 1.0 | 是 | 是 |
| 平台底座（全域影响）（platform_foundation） | adversarial,analysis,hotspot,selection,support | 99/99 | 1.0 | 是 | 是 |
| 商品中心（products） | analysis,selection | 34/34 | 1.0 | 是 | 是 |
| 客服与售后（support_aftersale） | adversarial,support | 48/48 | 1.0 | 是 | 是 |
| Agent 团队中心（team） | adversarial,analysis,support | 65/65 | 1.0 | 是 | 是 |

- 未映射后端模块回退：['hotspot', 'selection', 'support', 'analysis', 'adversarial']
- 前端路径选集：[]（不触发评估）

## 3. 九域测试门禁（pytest 分片）

- 合计：passed 104 / failed 0 / xfailed 1（xfailed 为已知业务 bug 的 strict 标记，见下）
- tests/test_contract_domains2.py：76 passed, 2 warnings in 75.75s (0:01:15)
- tests/test_regression_domains2.py：20 passed, 1 xfailed, 2 warnings in 22.08s
- tests/test_eval_gate.py：8 passed, 2 warnings in 9.65s

## 4. needs_key 接入点

| 项 | env | 已配置 | 缺席行为 | 一键接入 |
|---|---|---|---|---|
| LLM Judge | OPENAI_API_KEY/DEEPSEEK_API_KEY | 否（needs_key 明示） | 明示缺席并弃权（verdict=abstain），门禁其余项照常出数 | 配置任一 env 后重跑本脚本：llm_judge 走真实 OpenAI 兼容调用；调用失败弃权并注明原因 |
| Sorftime 数据源 | SORFTIME_ACCOUNT_SK/SORFTIME_KEY | 否（needs_key 明示） | health.status=needs_key，工具调用返回 needs_key 错误码 | 配置 SORFTIME_ACCOUNT_SK 后重跑：握手 tools/list 返回真实工具表 |
| 淘宝联盟 | TAOBAO_APP_KEY/TAOBAO_APP_SECRET/TAOBAO_ADZONE_ID | 否（needs_key 明示） | 适配器 needs_config / 推送未配置明示，不编造真实数据 | 配置 TAOBAO_APP_KEY/TAOBAO_APP_SECRET/TAOBAO_ADZONE_ID 后对应真实路径自动启用 |
| 京东联盟 | JD_APP_KEY/JD_APP_SECRET | 否（needs_key 明示） | 适配器 needs_config / 推送未配置明示，不编造真实数据 | 配置 JD_APP_KEY/JD_APP_SECRET 后对应真实路径自动启用 |
| 拼多多进宝 | PDD_CLIENT_ID/PDD_CLIENT_SECRET/PDD_PID | 否（needs_key 明示） | 适配器 needs_config / 推送未配置明示，不编造真实数据 | 配置 PDD_CLIENT_ID/PDD_CLIENT_SECRET/PDD_PID 后对应真实路径自动启用 |
| 钉钉推送 | DINGTALK_WEBHOOK_URL | 否（needs_key 明示） | 适配器 needs_config / 推送未配置明示，不编造真实数据 | 配置 DINGTALK_WEBHOOK_URL 后对应真实路径自动启用 |
| 飞书推送 | FEISHU_WEBHOOK_URL | 否（needs_key 明示） | 适配器 needs_config / 推送未配置明示，不编造真实数据 | 配置 FEISHU_WEBHOOK_URL 后对应真实路径自动启用 |

## 已知问题（测试钉住、待协调者派修，本线未改业务代码）

1. 客户聚合脱敏撞名：聚合 key 为脱敏昵称（首字母+***），buyer_zhang 与
   buyer_li 同为 b*** 被误并同一客户。test_regression_domains2 以
   xfail(strict) 钉住，修复后 XPASS 提示移除标记。
2. 错误体形状双轨：域路由业务错误 {"detail": str}，aftersale/team/auth
   与校验错误为 {"error": {code, message}} 信封。契约测试按域钉住现状，
   统一时测试会失败触发复核。
3. 库存发货视图/客户未关联咨询对订单表做防御式探测：订单域未被触碰前
   ready=false/orders_ready=false（诚实明示未就绪），触碰后转 true；
   订单表懒创建口径已由契约测试钉住。
