# P1c 成本复测归因（验收门⑤）

## 总账

| 口径 | Codex（P1c 复跑） | Harness 轮 |
|---|---|---|
| 24 任务 credits 总计 | 238.33 | 51.07（父+子运行 credits_used 总和） |
| 证据条数总计 | 166（全部为 delegate 工具结果入账证据，且全部被结论引用） | 553（含子运行聚合证据与 case_precedent 先例种子） |
| 质量分布 | 24 verified（首跑口径 23 verified / 1 partial，C5 复跑 verified） | 13 verified / 11 partial |
| 证据不足拒绝 | 0 | 0 |
| 单任务 credits 区间 | 5.1–14.3 | 1.2–4.0（单 run 预算上限 3.0 封顶） |
| 单任务时长 | 79–228s | 58–69s（父运行口径，子运行并行） |

三例对照：P1c 三例 21.58 credits（9.65/6.17/5.76，证据 9/4/3，
全 verified）vs P1b 三例 32.24（14.58/13.09/4.57，证据 10/7/2，
客服 partial）vs P0 三例 17.99（单委托浅深度，证据 8）vs Harness
同题 23.70（证据 36）。P1c 三例成本低于 P1b 且客服例由 partial
提升 verified（证据深度指令生效）。

## 差异归因（逐项）

1. **预算口径不同（主因）**：Harness 每 run 预算上限 3.0 credits
   （max_credits=3.0，步数 ≤12），超限即 partial 收尾（S2/H1 等
   stop_reason=budget_exceeded）；Codex P1c 预算上限 60 credits/run，
   delegate 单会话 28 轮上限内自由取证。Harness 低成本是预算封顶
   的结果，不是同等深度下的效率优势——其 11/24 partial 与此直接
   相关。
2. **证据条数口径不同**：Harness 553 条含子运行（child_run:*，
   每任务 3–6 个子运行各贡献 4–5 条）与 case_precedent 先例种子
   （每任务 3–6 条，非本轮取证）；Codex 166 条全部为本轮 delegate
   工具结果经证据硬门入账的真实证据，且 cited=evidence（全部被
   结论引用，Critic 核查）。按「被引用真实证据」对齐：Codex 每
   任务 3–15 条；Harness 被引用数未单独计量（claims 引用子运行
   证据为主）。
3. **执行形态不同**：Harness 为多 Agent 循环（意图→计划→子运行
   并行取证→反思→Critic），子运行 credits 分散入账；Codex 为
   Codex turn 编排 + 单 delegate 会话串行取证（Qoder 自身循环），
   每轮工具往返都计 credits。串行深度取证（≥3 工具、≥2 来源的
   verified 门槛）是 Codex 单任务 5–14 credits 的主要构成。
4. **护城河开销**：Critic 终检本身零 credits（宿主确定性核查）；
   打回重做轮次计入（critic-reject 实测：双程 20.54 credits，
   重做约 +9）；预算缰绳/路线策略/自愈链为宿主侧确定性逻辑，
   自愈重试仅在工具失败时增加网关调用（不产生 Qoder credits，
   工具本身多为本地/连接器调用）。
5. **深度对齐结论**：以 verified 产出计，Codex 24/24 verified
   （首跑 23/24）成本 238.33，约 9.9 credits/verified 任务；
   Harness 13/24 verified 成本 51.07，约 3.9 credits/verified
   任务但另有 11 个 partial 需人工补齐/复跑（其补齐成本未计）。
   不要求 Codex 更低（验收口径：可解释）——差异可解释为预算
   封顶口径 + 证据计量口径 + 串行深度取证三项，无异常浪费
   （无重复委托：delegate_calls 每任务=1，防循环护栏未误触发）。

## 逐任务入账

逐任务 credits/token/证据见 compare-24.json 与成本账本
（codex_cost_ledger，GET /api/codex/runs/{id}/cost 可查）。
P1c 全程 credits 消耗：24 任务 238.33（末跑口径）+ 复跑额外
20.10（C2/R1/C5 首跑）+ 三例 21.58 + critic-reject 20.54 +
reject-chain 两轮约 12.2 + fault-kill 部分消耗（delegate 未结算
0 入账，实际 Qoder 侧有少量未结算消耗）≈ 313 credits。
预算注入两例 0 消耗（硬停在委托前/首轮）。
