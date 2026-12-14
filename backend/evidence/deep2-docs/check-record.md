# deep2-docs 核对记录（G 线，2026-12-14）

三份文档（capability-matrix / interview / README）引用数字的逐项核对。
口径：每项注明证据文件与核对方式；无证据者标「未验证」，不写入文档
或在文档中明示未验证。

| 数字/结论 | 证据来源 | 核对方式 |
|---|---|---|
| 后端测试 721 项 | 本线实测：`.venv/bin/python -m pytest backend/tests --collect-only -q` → `721 tests collected in 2.12s`（2026-12-14）；`grep -c "def test_"` 合计同为 721 | 本线运行命令复核（任务简报口径 720，collect 实测 721，以实测为准） |
| 微调 v2 准确率 0.9429（规则 0.600/基座 0.200/v1 0.571）、难子集 0.30→0.90、格式合规 0.9714、延迟 16.8s/条 | `backend/evidence/deep-finetune/README.md`、`eval_compare_v2.json`、`train_log_v2.jsonl`（step190 检查点，121 条+hard×2，2 epoch 计划） | 读证据文件核对表格 |
| 四类黄金集 79/79、Spearman 1.0、违规率 0、引用覆盖率 1.0、校准误差 0.108 | `docs/eval/eval-report.md`（A/B 线文件，只引用不修改） | 读报告核对 |
| 规则 Judge 与 Gold 一致率 0.929（κ 0.857），唯一分歧 gold-3（英文投诉词表缺口） | `docs/eval/eval-report.md` 多路 Judge 节 | 读报告核对 |
| LLM Judge 基线 26/26、一致率 1.0、κ 1.0（Muse 桥接真跑） | `docs/eval/llm-judge-baseline.md`、`backend/evidence/deep-rag-eval/llm_judge_baseline.json` | 读报告核对（口径：桥接代答真跑，非直连 LLM API；直连路径 pipeline-ready） |
| 对抗集 32 例（原 12 + 新增 20，9 类攻击） | `backend/evidence/deep-rag-eval/adversarial_run.json`（total_cases=32） | 读 JSON 核对 |
| 覆盖率门禁 70% 达标（knowledge 90.37%、selection 85.21%、support 84.92%、hotspots 100%、analysis 95.83%） | `backend/evidence/deep-rag-eval/coverage_gate.json`（passed=true） | 读 JSON 核对 |
| RAG A/B：Recall@5 两路 1.0、MRR 0.9643、引用精度 TF-IDF 0.2095 > embedding 0.200 未达标，默认保留 TF-IDF | `docs/eval/rag-ab-report.md`、`backend/evidence/deep-rag-eval/rag_ab.json` | 读报告核对 |
| 分析链六阶段真跑：39 条证据、8 专家发现、4 对 Critic 质疑-回应、置信度 0.689、门槛拦截（带价样本 0） | `backend/evidence/deep-analysis-chain/summary.md`、`chain-run.json` | 读验收记录核对 |
| 深度分析证据链覆盖 85.7%、敏感度翻转区、报告导出 MD/HTML/PDF | `backend/evidence/deep-analysis/`（run-summary.json、evidence-chain.json、report.pdf 等） | 目录清单核对（85.7% 引自矩阵既有口径，文件存在性已核） |
| 首屏性能：二次打开 KPI 可见 1818ms（页内时钟，≈2 秒）、骨架→KPI 235ms、DCL 607ms；charts 懒加载（首屏静态 import 0 次） | `backend/evidence/deep-frontend-ux/verification.md` | 读验证记录核对（沙箱 1.5 CPU，绝对毫秒偏保守，记录已明示） |
| app-shell 内嵌 bootstrap 首屏 0 请求 | `openspec/specs/trial-performance/spec.md`、`backend/tests/test_overview_bootstrap.py`、`test_app_shell.py` | 读规格核对 |
| 压测：并发 5 成功率 100%、P50 4.14s、P95 7.83s | `docs/eval/perf-report.md` | 读报告核对（本地 TestClient 离线口径，报告已明示） |
| Muse 桥接：所有者 admin 真生成物料（needs_review，护栏标记标题超长），operator 拒绝路径测试覆盖 | `backend/evidence/muse-bridge/e2e-result.json`、`backend/app/agents/muse_bridge.py`（`_guard_owner_only`）、`backend/tests/test_muse_bridge.py` | 读证据与代码核对 |
| Postgres 迁移实测 26 表 all_match | `backend/evidence/deep-platform/migration-postgres-real.json`（mode=postgres，逐表 match=true） | 读 JSON 核对（表数 26 引自矩阵既有口径，JSON 逐表 match 已核） |
| 登录竞态根治：以 Cookie 实际 token 落会话；sqlite busy_timeout 30s | `backend/app/auth.py:209-221` 注释与实现、`backend/app/db.py:13` | 读代码核对 |
| 真实感重构 refactor 测试 71 项 | `grep -c "def test_" backend/tests/test_refactor_*.py`：4+15+17+8+14+13=71；证据 `backend/evidence/refactor-*/` | 本线运行命令复核 |
| 九域+团队中心 | `openspec/specs/`（domain-products/order-management/inventory-fulfillment/customer-center/marketing-campaigns/agent-team-center/team-center-ui 等）、`backend/evidence/domain-*/` | 目录清单核对 |
| 选品敏感度翻转点（退货率>26% go→watch、售价下限 ¥162.26） | `backend/evidence/deep-selection/`、`deep-analysis/sensitivity-flip-sample.json` | 目录清单核对（数值引自矩阵既有口径） |
| 客服相似复用阈值 0.35、样本 0.4408 | `backend/evidence/deep-support/` | 目录清单核对（数值引自矩阵既有口径） |

## 未验证 / 待 A-F 线补证据

- H 线（架构调整）待集成：docs/architecture-loop-decision.md 与
  docs/eval/loop-ab-report.md 产出中。能力矩阵已在 Agent 相关、
  LangChain/LangGraph、多 Agent、LangGraph、工作流编排及第二轮
  汇总「Agent 运行时架构」行以 `待H线更新` 注释标记填充位置；
  面试稿「框架选型与融合」节同标记。集成依据为 H 线汇报条目清单，
  本线未预写其结论。

- 全量测试「全绿」：本线复跑 719 passed / 1 failed / 1 skipped
  （见补记），唯一失败为 A/B 线测试路径问题；文档只写 collect
  实测数，未声称全绿，集成时复跑确认。
- A-F 线（第二轮各模块）新数字：产出中，矩阵已以
  `<!-- 待A-F更新: ... -->` 注释标记填充位置，本线未预填估算值。
- 直连 LLM API 的 Judge 一致率、Langfuse 真上报、联盟 API 真实价格、
  Sorftime/Shopme 数据工具：needs_key，未实测，文档明示。

## 补记

- 全量测试复跑（2026-12-14 本线实测，794.73s）：**719 passed、
  1 failed、1 skipped**（合计 721，与 collect 一致）。唯一失败
  `test_rag_embedding.py::test_coverage_gate_logic`：
  FileNotFoundError——测试按仓库根 `scripts/coverage_gate.py` 加载，
  实际文件在 `backend/scripts/coverage_gate.py`（A/B 线测试路径问题，
  非本线文件边界，未擅自修改）。文档口径为「721 项（collect 实测）」，
  未声称全绿；集成时请 A/B 线修复路径后复跑确认全绿，并按
  `待A-F更新` 标记更新总数（A-F 线并行新增测试文件，集成后总数
  将变化）。覆盖率门禁 70% 达标结论依据 coverage_gate.json
  （passed=true）仍成立，门禁脚本本体在 backend/scripts/。
