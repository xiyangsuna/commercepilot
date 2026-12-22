# P1e 验收证据（2026-12-22）

## 模块集成
- 侧栏双区：上区 9 组 20 业务模块导航（角标同源，售后/客服 77 真实待办），下区会话列表。
- 20/20 模块逐项点通（module-check.mjs），主区复用旧页面组件，无页面错误。
- 「让 Agent 处理本页」带上下文预填 composer（截图 v27 03）。
- 旧工作台入口移除（顶栏/侧栏/命令面板/导航），旧深链重定向新工作台；
  后端 model_loop 引擎回退开关保留。
- 截图：docs/screenshots/v27-p1e-integration/ 01/02/03。

## 真执行三例（默认 codex 引擎，普通入口）
| 例 | run | 终态/质量 | 证据 | credits | 总时长 | 首内容* | 最大静默 |
|---|---|---|---|---|---|---|---|
| 选品搜索 | run_ca2e7b2fb422440f | completed/verified | 9 | 8.36 | 134s | 2.78s | 3.96s |
| 客服草稿 | run_957062fcfa4e4ba1 | waiting_approval（草稿待批）/verified | 3 | 7.37 | 147s | 1.90s | 3.98s |
| 经营复盘 | run_506e444690f842e3 | 结论已出、草稿待批/verified | 8 | 11.00 | 161s | 1.37s | 10.21s→已修 |

\* 首内容为首个 reasoning_delta；后端 first_content_s（首心跳）0.25–0.37s，
意图/计划块在 0.2s 级可见。选品例结论诚实标注淘宝/京东销量证据不足、
不建议直接入场，未编造销量。
复盘例最大静默 10.21s 根因：审批等待期心跳保活间隔 10s；已收紧至 5s
（heartbeat.py APPROVAL_KEEPALIVE_S，单测同步），预算 ≤6s。
三例 credits 合计 26.73。草稿/写提案审批均未代批。

## 切默认冒烟（此前）
- 默认客服例 completed/verified 5.68cr；默认闲聊例 completed/verified
  5.24cr/80.5s；model_loop 回退例 completed/verified。
- 登录 401 文案修复 + 回归测试 3 passed。

## CI 失败根因与修复
- CI #105/coverage #34 红：切默认后存量用例经普通入口被 codex 异步
  分发污染。conftest 固定测试期 CP_DEFAULT_ENGINE=model_loop，
  codex 专项用例 monkeypatch 显式覆盖验默认/回退。
