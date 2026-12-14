# 六阶段分析链评测报告（deep2-chain 第二轮）

> 实测：`cd backend && ../.venv/bin/python -m app.eval.chain_eval`
> （规则专家口径，无 LLM key；LLM 专家路径标 needs_key，未编造）。
> 原始证据：`backend/evidence/deep2-chain/`（chain_eval_results.json、
> golden_chain.jsonl、修复前轮次 chain_eval_round2_prefix.json）。
> 黄金集定义：`backend/app/eval/chain_golden.py`（35 条，全部为本轮新增）。

## 黄金集构成（新增 35 条，目标 ≥15）

| 期望 | 条数 | 覆盖 |
|---|---|---|
| 拦截 block | 14 | 价格冲突、go 与负利润矛盾、单源、商品证据全过期、重复虚增、异常价 42%、毛利率越界、纯演示、无价标题、带价 2 个、候选数据不足、Critic 未跑完、零证据、复合风险叠加 |
| 放行但须质疑 pass_flag | 12 | 过期占比过半、工厂价口径、幸存者偏差、单平台、成本费率缺失、带价恰 3、单异常价、重复过半、VOC 无数据断言、敏感度脆弱、趋势衰退却 go、价格冲突 30% |
| 干净放行 pass | 9 | 富样本 go、诚实 no_go、带价恰 20、watch、窄价格带、过期少数、轻微重复、四来源、价格偏差 10% |

## Critic 拦截率与误杀率（真跑 run_critic + synthesize）

| | 预测拦截 | 预测放行 |
|---|---|---|
| 金标应拦截（14） | **TP 14** | FN 0 |
| 金标应放行（21） | FP 0 | **TN 21** |

- **拦截率（坏结论被拦截）= 14/14 = 100%**
- **误杀率（好结论被拦截）= 0/21 = 0%**
- 质疑召回（pass_flag 须以期望 issue 质疑）= 12/12 = 100%
- 端到端子集（start_chain 真跑六阶段，假源注入）：多平台富样本→go、
  单平台→go（price_band_misread 质疑）、过期源→证据不足
  （stale_evidence 拦截）、needs_key→证据不足，4/4 符合期望。

### 修复前对照（同集 35 条，修复前轮次实测）

修复前：TP 13 / FN 1（复合风险 chain-b14 被放行）/ FP 0 / TN 21，
拦截率 92.9%，质疑召回 9/12=75%（敏感度脆弱、趋势冲突、30% 价格
冲突三条漏报）。本轮修复三处根因后达上表数字：

1. **敏感度翻转点键名失配**：run_critic 读 `return_rate_flip`，
   敏感度实际输出 `return_rate_breakeven`/`return_rate_max_for_go`，
   sensitivity_fragile 质疑从未触发（死代码）。已修复并新增保 go
   价格下限脆弱检查。
2. **价格冲突两级化**：偏离 >40% 为 high 拦截、>25% 为 medium 质疑
   （原仅 >40% 一档，30% 冲突漏报）；新增趋势衰退却 go 的冲突质疑。
3. **复合风险门槛**：≥3 类未决质疑且含 high → 拦截（单项 medium
   不拦截的叠加风险此前穿过门槛）。

新增三类证据深度质疑（stale_evidence / evidence_conflict /
numeric_trap）中 high 级未决直接进硬门槛，与既有三条件并列。

## 置信度校准（分桶正确率 vs 置信度）

正确性口径：拦截类正确=被拦截；放行类正确=放行且判定与金标一致。
本集准确率 100%，ECE 因此主要度量「自信不足」（accuracy−confidence），
解读时须结合 Brier 与分半稳定性（偶/奇半 ECE：校准分 0.131/0.144）。

| 指标 | 原始分（证据强度） | 校准分（结论正确概率） | 上一轮 |
|---|---|---|---|
| ECE | 0.176 | **0.137** | —（上一轮未测 ECE） |
| Brier | 0.072 | **0.024** | — |
| 旧口径校准误差 \|conf−分档中点\| | 0.0595 | **0.033** | 0.066（baseline.json analysis） |

校准分桶（校准分）：[0,0.5) n=1 均置信 0.492 正确率 1.0；
[0.75,0.85) n=10 均置信 0.838 正确率 1.0；[0.85,1] n=24 均置信
0.889 正确率 1.0。校准映射参数（拦截单原因 0.88/多原因 0.95、
放行收缩 0.95）由修复前轮次数据校准，最终 ECE 为同集内测，
已在代码与本报告明示；原始分语义为证据强度（零证据拦截时原始分
0.037 但拦截结论本身确定正确），这正是原始分 ECE 偏高的主因，
校准分修正了这一语义错位。

## 证据链覆盖率

- 黄金集均值 0.971（构造发现均带引用，属上限口径，仅作链路连通性参考）。
- 端到端真跑：多平台/单平台/过期源 1.000，needs_key 0.857，均值 0.964。
- 上一轮对比：任务书口径覆盖 85.7%、置信度 0.92；仓库
  `backend/evidence/deep-analysis-chain/chain-run.json` 实测覆盖
  0.875、置信度 0.689（真实源 priced=0 的单次运行）。两口径来源
  不同，本报告并列注明；本轮端到端覆盖（0.964）与仓库口径可比，
  提升来自规则专家发现引用完整性（needs_key 场景 0.857 与上轮
  0.875 同量级，差异为样本构成）。

## 已知局限

- 黄金集为构造证据（确定性），拦截率 100% 不代表真实数据分布下的
  拦截率；真实源样本构成（苏宁无价标题等）下门槛行为已在端到端
  子集与既有 deep-analysis-chain 验收中覆盖。
- VOC 痛点断言检查（critic.py `kind=="voc"`）在链条规则专家下
  不可达（规则专家产 evidence_gap 而非 voc 断言），黄金集
  chain-f09 以 critique 单元口径覆盖；LLM 专家路径同理不产 voc
  kind，该检查实际只对 analysis_graph 旧路径有效，建议后续统一
  finding kind 口径（不在本轮文件边界内改 critic.py）。
- LLM 专家路径未测（needs_key）：配置 DeepSeek/Muse 桥接后应以
  同一黄金集复测 LLM 发现的引用有效性与拦截率变化。

## 复现

```bash
cd backend && ../.venv/bin/python -m app.eval.chain_eval
../.venv/bin/python -m pytest tests/test_chain_eval.py tests/test_analysis_chain.py -q
```
