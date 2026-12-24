# CommercePilot 文档索引

本目录文档与仓库现状同步（E4 失败归因+M3 决策反哺注入已实施，2026-12-23：
默认引擎 `codex`、`model_loop` 回退保留；CI 全量
2,044 passed / 18 skipped / 0 failed（CI #132，提交 b815f54）、覆盖率 81.55%（coverage-gate #47）、Eval Gate #13 已绿、Pages #49 已绿（769c855，本提交未触发）；E4+M3 轮本地真实 PG 2,026/16/0 并列；E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%（历史口径）；24 任务 24/24 verified、
证据不足拒绝 = 0）。数字口径：
已实测者附证据路径；需密钥/执照者明示 needs_key/needs_license；
未验证者标注未验证。逐项核对记录：
`backend/evidence/deep2-docs/check-record.md`。

## 能力与讲述

| 文档 | 用途 |
|---|---|
| [capability-matrix.md](capability-matrix.md) | 岗位能力矩阵：189 JD 频次 → 项目证据 → 状态；第二轮汇总与 needs_key 清单 |
| [capability-plan.md](capability-plan.md) | 能力补齐方案：JD 频次驱动的 P0/P1/P2 优先级与验收证据 |
| [interview.md](interview.md) | 面试讲述稿：五件闭环/九域/分析链/评测数字/诚实口径 |
| [interview-talking-points.md](interview-talking-points.md) | 面试讲述要点（难点提炼版）：30 秒开场、五大难点 STAR 讲述稿、追问预判、岗位侧重、数字速查 |
| [agent-book-mapping.md](agent-book-mapping.md) | ai-agent-book 十章 → 实现位置 → 验证证据 |

## 评测与性能（docs/eval/）

| 文档 | 用途 |
|---|---|
| [eval/eval-report.md](eval/eval-report.md) | 评估报告：黄金集 79/79、多路 Judge、归因、A/B、检索指标 |
| [eval/llm-judge-baseline.md](eval/llm-judge-baseline.md) | LLM Judge 一致率基线（桥接真跑 26/26，κ 1.0） |
| [eval/rag-ab-report.md](eval/rag-ab-report.md) | RAG 向量路 A/B：TF-IDF vs bge（未达标保留 TF-IDF） |
| [eval/perf-report.md](eval/perf-report.md) | 压测报告（并发 5、P50/P95，本地离线口径） |
| [eval/finetune-report.md](eval/finetune-report.md) | 微调报告：SFT 管线/LoRA v1 真跑/Ollama 执行器（v2 证据在 backend/evidence/deep-finetune/） |
| [eval/ci-coverage-patch.yml.txt](eval/ci-coverage-patch.yml.txt) | CI 覆盖率门禁补丁（待网页补传 CI 工作流） |
| [eval/loop-ab-report.md](eval/loop-ab-report.md) | 自主循环 vs 图编排 A/B 报告 |

## 数据与部署

| 文档 | 用途 |
|---|---|
| [data-sources.md](data-sources.md) | 数据源覆盖矩阵与验证证据 |
| [local-run.md](local-run.md) | 本地运行：Mac 一键启动（单端口 8790）/模型三选一/性能实测/Docker 对比/常见问题 |
| [enterprise-deploy.md](enterprise-deploy.md) | 企业级部署：权限矩阵/备份/反代/PG 迁移路径/Muse 桥接 |
| [observability.md](observability.md) | Langfuse 观测与本地 trace 回放 |
| [langfuse-integration.md](langfuse-integration.md) | Langfuse 全链路集成：trace 树/generation/scores/Dataset/离线补传、云端与自托管试用 |
| [shopme-review.md](shopme-review.md) | Shopme 包审查与 401 结论 |
| [v02-sources-probe.md](v02-sources-probe.md) | Sorftime+公开源探针 |
| [v02-domestic-price-probe.md](v02-domestic-price-probe.md) | 国内商品价格路线探针 |
| [v02-knowledge-probe.md](v02-knowledge-probe.md) | 知识来源探针与种子说明 |

## 设计与流程

| 文档 | 用途 |
|---|---|
| [codex-kernel-p1-plan.md](codex-kernel-p1-plan.md) | Codex 内核 P1 实施方案与验收门（已验收，默认引擎 codex） |
| [research-codex-kernel-2026-12-21.md](research-codex-kernel-2026-12-21.md) | Codex 内核研究定版（借用决策/分期验收/风险） |
| [harness-design.md](harness-design.md) | Harness 设计（状态/工具注册/执行器边界，model_loop 回退引擎） |
| [architecture-loop-decision.md](architecture-loop-decision.md) | Agent 运行时架构决策：LangGraph 编排骨架+自主循环核心 |
| [tool-design-spec.md](tool-design-spec.md) | 工具设计规范（分类/描述质量/健壮性） |
| [ai-assisted-dev-workflow.md](ai-assisted-dev-workflow.md) | AI 辅助开发流程证据（OpenSpec+门禁） |

## 复盘与难点

| 文档 | 用途 |
|---|---|
| [dev-challenges-and-solutions.md](dev-challenges-and-solutions.md) | 开发难点与解决方案全记录：真实数据、分析链、性能、契约口径、安全、PG 迁移与并发、CI 工程、部署自愈、并行合并、发布渠道，含验证数字与诚实边界 |
| [bug-sweep-2026-12-14.md](bug-sweep-2026-12-14.md) | 系统化 Bug 扫荡报告：57 项逐项问题、修复要点与回归测试清单 |

## 国内连接器（docs/connectors/）

| 文档 | 用途 |
|---|---|
| [connectors/README.md](connectors/README.md) | 连接器总览（钉钉/飞书/企业微信/Webhook） |
| [connectors/dingtalk.md](connectors/dingtalk.md) | 钉钉群机器人与卡片审批 |
| [connectors/feishu.md](connectors/feishu.md) | 飞书群机器人与卡片审批 |
| [connectors/wecom.md](connectors/wecom.md) | 企业微信群机器人 |
| [connectors/generic-webhook.md](connectors/generic-webhook.md) | 通用 Webhook（加签/验签） |
| [connectors/mcp-tools.md](connectors/mcp-tools.md) | MCP 工具化连接器与国内 MCP 注册表 |
| [connectors/evidence-mock-chain.md](connectors/evidence-mock-chain.md) | 连接器 mock 全链路证据 |

## FDE 交付（docs/fde/）

| 文档 | 用途 |
|---|---|
| [fde/fde-delivery-kit.md](fde/fde-delivery-kit.md) | 需求翻译/场景识别/培训/合规工具包 |
| [fde/deploy-manual.md](fde/deploy-manual.md) | 私有化部署手册（含推理服务口径） |
| [fde/acceptance-template.md](fde/acceptance-template.md) | 验收口径模板 |
| [fde/one-pager.md](fde/one-pager.md) | 方案一页纸 |
| [fde/demo-script.md](fde/demo-script.md) | 3 分钟演示脚本 |

## 规格与证据入口

- OpenSpec 规格：`openspec/specs/`（规格先行，变更归档于
  `openspec/changes/archive/`）。
- 运行证据：`backend/evidence/`（deep-* 深度优化、domain-* 九域、
  refactor-* 真实感重构、muse-bridge、deep2-docs 核对记录）。
- 界面截图：`docs/screenshots/`。
