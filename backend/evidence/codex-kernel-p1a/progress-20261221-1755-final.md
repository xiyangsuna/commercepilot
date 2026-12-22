# P1a 终报 2026-12-21 17:55 CST — 六门全过

## 验收门逐项

- ① 三例真跑 PASS（three-cases-final.json）：
  - 选品 run_3f1207a475a444ff：waiting_approval，首内容 0.181s，
    最大静默 4.01s，reasoning 20 + commentary 12，证据 7，credits 11.82
  - 闲聊 run_51366fbef1b5412a：completed，首内容 0.19s，
    最大静默 4.01s，reasoning 20 + commentary 10，credits 4.26
  - 客服 run_cc72db5f421e4246：waiting_approval，首内容 0.151s，
    最大静默 3.81s，reasoning 20 + commentary 9，credits 4.17
  - 修复后复验闲聊 run_4f7c1a35ecdd41cc：completed，0.327s/4.0s，
    credits 5.00（post-fix-chat.json）
- ② 工具集断言 PASS（toolset.json）：11 工具 = 6 MCP +
  update_plan + 4 无害内置，forbidden=∅
- ③ 故障注入 PASS：杀 app-server → interrupted 诚实终态
  （fault-kill.json）；断 MCP delegate → guardrail 命中 →
  failed 诚实终态（fault-mcp.json）；无悬空 run
- ④ 双写 PASS（dual-write.json）：双引擎同题均 completed，
  seq 单调无缺口可对照
- ⑤ 真实 PG 全量绿：4 分片（fullsuite-shard*-run2.log）
  1832 passed + 3 复跑通过（2 个审批竞态已修代码、1 个并行
  争用时序 flake），16 skipped，0 failed（rerun-failed.log）
- ⑥ 契约测试入套件绿：tests/codex_kernel 31 passed（PG）

## OpenSpec

change `codex-kernel-p1a`：validate --strict 通过，已归档
（openspec/changes/archive/2026-12-21-codex-kernel-p1a，
specs/codex-kernel/spec.md +4 requirements）。

## 试用栈部署

systemd commercepilot-backend 新代码运行中（VM 16:13 替换后
已重建全部单元），/api/health 200，owner 登录与三例经 API
跑通，model_loop 默认引擎冒烟 completed。未推送任何东西。

## credits 账目

定版三例 20.25；复跑/复验：选品 budget 失败轮未结算、
双写 codex 4.21、post-fix 闲聊 5.00；首跑三例 22.38
（闲聊终态修正前）。P1a 真跑可结算合计约 51.8 credits。

## 已知缺口与 P1b 待办

- Responses provider direct 接受度未验（路由层确定性薄层占位，
  reasoning 文案明示委托关系）
- delegate 白名单仅选品 5 工具；客服 triage 入白名单 → P1b
- P1a 质量分级为证据条数启发式；Critic 终检 → P1c
- MCP 为 JSON+无状态模式（progress 不转发、心跳兜底）
- 故障注入窗口最大静默 15.1s（杀进程+对账期，非三例静默门）
- 前端对齐：实际 API 前缀 /api/codex（非 /api/codex-kernel），
  approval_requested/approval_decided 别名事件已落库
  （progress-1446 路径表）
