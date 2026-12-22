# P1d×P1a 真实联调证据汇总（2026-12-21）

试用栈真实后端（systemd commercepilot-backend + Caddy 读 dist），engine=codex。
脚本：live-verify2.mjs（4 例真跑，22/23）+ live-followup.mjs（旧工作台冒烟）+ live-recheck.mjs（零 credits 复验 6/6）。
原始数据：live-results.json / live-run3.log / live-followup-results.json / live-recheck-results.json。

## 六项结果

1. 闲聊「你好，你能做什么」run_0f737aee889d4b6a：首内容 0.313s（后端 metrics；前端首轮询即见）、最大静默 4.02s（前端体感 4.1s）、reasoning_delta 20 + delegate_commentary 13 双通道、delegate_qoder 工具卡、结论含 12 条证据引用、终态 completed、credits 9.398。渲染延迟探针：349 样本 max 103.4ms / avg 12.8ms。
2. 客服拒绝 run_9fa59410dfee4ac8：草稿卡单卡出现（approval.required 已去重）、拒绝后后端 draft_publish=rejected（未执行）、UI 已拒绝回显、credits 4.600。注：拒绝后后端又产生第二张 mcp_elicitation（Codex 后续 turn），前端如实呈现待审批；该 elicitation 拒绝后 run 卡在 running 且 turn/interrupt 报 no active turn（后端状态不一致，待 P1b 处理，前端无误报）。
3. 客服批准 run_2d500449a45b4de4：draft_publish=approved、run completed、approval_decided 回显、credits 4.522。
4. steer（闲聊例内）：运行中入队→Send now→「补充指令已注入当前运行」可见、结论按注入收尾。
5. interrupt run_104fc028305c4809：运行中中断→UI 已中断、后端 interrupted、credits 0。
6. 断线重连（闲聊例内 forceReconnect + 复验）：seq 单调连续（358 事件 seq_contiguous=true）、重连后无重复卡/无重复用户气泡；终态后关流无「重连中」误报。
7. 成果抽屉：批准例 artifact_6c391130b65f4931 approved + 证据 2 条（source/时间/hash 齐全）；闲聊例证据 12 条。

## Credits

正式联调 4 例合计 18.52（9.398+4.600+0+4.522）。另有两轮中止尝试：v1 闲聊例完成约 5.00、客服例部分消耗（0.00 入账）；v2 首轮闲聊例因 elicitation 卡未渲染悬挂（0 credits）。全部尝试总消耗 ≈23.5。

## 联调中发现并修复的前端缺陷

- elicitation 卡（kind=mcp_elicitation）未渲染（RunExtras 只出 draft_publish 卡）→ 已修，live-01b/02 可见。
- 用户消息双气泡（本地乐观渲染 + 后端 userMessage 回声）→ 去重。
- 终态后 SSE 关流误报「重连中」→ run.* 终态主动关流。
- 抽屉草稿状态显示 not_required → 以 /api/codex/runs/{id} approvals 为准。
- approval_decided 回显 accept 未映射中文 → 补 DECISION_LABEL。

## 后端观察（不改后端，留 P1b）

- 草稿拒绝后出现第二张 elicitation 且 run 终态推进卡住（running + no active turn）。
- 审批等待期前端最大静默可达 15–60s（host_heartbeat 15s 降频 + run.heartbeat 30s），运行期 ≤4.1s 达标。
