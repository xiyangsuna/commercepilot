# 精准回归样本（按变更模块选跑评估子集）

- 生成时间：2026-12-13T10:33:24.855934+00:00
- 模拟变更模块：`services/selection.py`
- 结论：PASS

## 选择依据（MODULE_MAP 映射）

| 变更模块 | 命中规则 | 选跑子集 |
|---|---|---|
| `services/selection.py` | `services/selection.py` | selection, analysis |

选品服务变更影响选品评分与深度分析选品结论，故选跑 `selection` + `analysis`；`hotspot`/`support`/`adversarial` 与本次变更无依赖关系，跳过。

## 运行结果

- 选跑子集：selection, analysis（34 个用例，全量 79 个）
- 跳过子集：hotspot, support, adversarial
- 选跑耗时：0.017s；全量耗时：0.008s
- 选跑聚合指标：`{"hit_rate": 1.0, "violation_rate": 0.0, "gold_agreement": 0.9286, "spearman": 1.0, "citation_coverage": 1.0, "calibration_error": 0.066, "hallucination_rate_approx": 0.0}`
- 全量聚合指标（对照）：`{"hit_rate": 1.0, "violation_rate": 0.0, "gold_agreement": 0.9286, "spearman": 1.0, "citation_coverage": 1.0, "calibration_error": 0.108, "hallucination_rate_approx": 0.0}`
- 选跑失败用例：0

## 子集指标明细

| 子集 | 用例数 | 命中率 | Spearman | 违规率 |
|---|---|---|---|---|
| selection | 17 | 1.0 | 1.0 | 0.0 |
| analysis | 17 | 1.0 | None | 0.0 |

## MODULE_MAP 全表（选集规则）

| 模块 | 评估子集 |
|---|---|
| `services/hotspots.py` | hotspot, analysis |
| `services/selection.py` | selection, analysis |
| `services/support.py` | support, adversarial |
| `services/analysis.py` | analysis |
| `services/brands.py` | hotspot |
| `agents/guardrails.py` | support, analysis, adversarial |
| `agents/critic.py` | analysis |
| `agents/analysis_graph.py` | analysis, adversarial |
| `agents/tools_registry.py` | hotspot, selection, support |
| `seed.py` | hotspot, selection, support, analysis |
| `observability.py` | analysis |
| `services/metrics.py` | analysis |
| `tools_robust.py` | hotspot, selection, support, analysis |
| `db.py` | hotspot, selection, support, analysis, adversarial |
| `structured.py` | support, analysis |
| `skills_registry.py` | selection, support, analysis |
| `services/knowledge.py` | selection, analysis |
| `automation.py` | hotspot, analysis |
| `agents/runtime.py` | hotspot, selection, support, analysis, adversarial |
| `agents/graph.py` | hotspot, selection, support, analysis |

原始结果 JSON：`precise-regression-sample.json`（同目录）。
复现命令：`python -m app.eval.runner --modules services/selection.py`（backend 目录下）。
