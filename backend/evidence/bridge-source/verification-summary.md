# Muse Bridge 源头集成验证记录（2026-12-14）

## 源头直连（127.0.0.1:8791，systemd muse-bridge-source.service）

- `GET /health` → ok，含 `token_configured`、`pending_requests`、`last_call{latency_ms,status}`。
- 带 tools 对话：curl 发起 → 工作者作答 tool_calls → 响应形状标准
  （`curl-tools-response.json`：finish_reason=tool_calls，arguments 为 JSON 字符串）。
- 鉴权：无 token 401；非所有者 actor 403 `bridge_forbidden` 且不入队；
  models 200（`curl-auth-checks.txt`）。

## CommercePilot 独立实例深度分析（端口 18099，独立 DB /tmp/cp-bridge-verify.db）

- owner（sang）登录 200；供应商状态：muse_bridge 已配置，
  base_url=http://127.0.0.1:8791/v1，bridge_source.healthy=true，
  last_call_latency_ms=6012（`provider-status.json`）。
- `POST /api/loop/analysis/start`（mode=llm）run `loop-c21d1403551b`：
  - 规划器 3 轮经源头调用（请求 actor=system 为源头进程提交特征；
    CP 直连文件队列会记 actor=sang），工具取证 6 次
    （selection.analyze、price_distribution、knowledge.search、
    competitor_breakdown、risk_analysis、calc_profit），
    证据 44 条、独立来源 9 个、带价样本 28。
  - 专家阶段 4 个专家经源头作答（selection/brand/support_impact/trend），
    Critic 门禁完成（critic_completed=true）。
  - 终局 `blocked_by_critic`：选品候选判定 insufficient_data
    （联盟 key 未配，候选级数据不足），结论诚实输出
    `insufficient_evidence`（置信度 0.947 规则计算），
    链条全程通、门禁按设计拦截 go 结论（`loop-run.json`）。
- 源头 /health 末次调用 status=ok、latency 30s（工作者人工轮询作答延迟）。

## 说明

- 试用栈（8000/4173）未重启、未受影响；trial.env 已注入
  MUSE_BRIDGE_SOURCE_TOKEN 与 MUSE_BRIDGE_SOURCE_URL，
  主代理安排重启后试用栈即走源头。
- 前端 dist 已重建（Caddy 直读 dist，供应商页源头状态展示已生效；
  后端字段重启后齐备，缺失时前端优雅降级不显示该行）。
