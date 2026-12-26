# 贡献指南

[AGENTS.md](AGENTS.md) 是人和 AI 共同遵守的仓库规则。这里提供从接手任务到交付评审的操作清单；背景见 [AI 辅助开发工作流](docs/ai-assisted-dev-workflow.md)，行为契约见 [OpenSpec 规格](openspec/specs/)。

## 1. 明确范围

1. 从 `git status --short` 开始，记录已有改动，不把它们带入本次交付。
2. 写清当前问题、目标、不做的事和可观察的验收条件。变更产品行为或契约时，按 [OpenSpec 配置](openspec/config.yaml) 先写中文 proposal、场景和 tasks，人审范围后再编码；只修文档时不用补规格。
3. 找到现有模块和相关测试，先做最小可验证改动。鉴权或审批策略、黄金集或基线、破坏性数据操作须先经维护者确认，并说明回滚与剩余风险。

## 2. 按改动选择验证

启动和依赖安装见 [README](README.md) 与 [本地运行说明](docs/local-run.md)。后端使用 Python 3.12；前端使用 `frontend/package-lock.json` 锁定依赖，可在 `frontend/` 运行 `npm ci` 安装。本地跑前端专项测试建议用 Node.js 22.12+。

| 改动 | 运行位置与检查 |
| --- | --- |
| 文档与协作规则 | 根目录：`git diff --check`；另检查未跟踪的新文件、文档链接、命令和路径。无需跑应用测试。 |
| 规格 | 根目录（已安装 OpenSpec CLI）：`openspec validate --all --strict`。 |
| 后端逻辑或 API | 根目录：先跑受影响的 pytest 用例（例如 `python -m pytest backend/tests/test_agent_runs_core.py -q` 验证 Run、SSE 和归属），必要时用 `-k` 缩小范围；收官全量入口为 `python -m pytest backend/tests -q`。涉及 SQL、迁移或并发时用独立 PostgreSQL 测试库复验。 |
| 工具注册或执行契约 | 根目录（独立测试库）：`python backend/scripts/tool_smoke.py --ci`。它会初始化库并可能写健康记录，即使没开 `--allow-writes` 也不能在业务库运行。 |
| 前端 | `frontend/`：`npm run build`（类型检查和双入口构建），按需 `npm run lint`。改登录错误或产物呈现时分别跑 `npm run test:login-errors`、`npm run test:artifact-presenter`；改 UI 时再用浏览器验证相关主流程和失败态。 |
| 核心模块覆盖率 | `backend/`（独立 PostgreSQL 测试库）：`python scripts/coverage_gate.py --threshold 70`。门槛是每个纳入的核心模块 ≥ 70%，不是用全仓平均值替代。 |
| Agent、证据、提示词或评估链路 | `backend/`（独立工作副本、测试库，不配置外部 Judge）：`python -m app.eval.gate --json-out eval-gate-report.json`。Nightly 真跑会调用试用栈并消耗 credits，不作为默认本地验证。 |

**隔离优先。** 在设置 `CP_PROFILE=test` 的测试环境运行后端检查；检查 `CP_TEST_DATABASE_URL` 与 `DATABASE_URL` 指向，pytest 夹具会删除并重建测试 schema。SQLite 通过不代表 PostgreSQL 通过。涉及评估的检查也可能改写 `backend/eval/candidates.jsonl`（即使 `persist=False`），须在独立副本运行，不覆盖他人的候选数据。

以仓库里的 [CI](.github/workflows/ci.yml)、[覆盖率门禁](.github/workflows/coverage.yml)、[Eval Gate](.github/workflows/eval-gate.yml) 为准。主 CI 运行 PostgreSQL 后端测试、工具冒烟和前端构建；前端 lint 和专项测试是本地按需检查，不是主 CI 已配置的门禁。合并前核对适用检查结果，不以跳过测试或改低门禁代替修复。

## 3. 交付与评审

- 对照规格和最终 diff，确认没有无关改动、生成物、私有配置或敏感数据。命令有前置条件就写清，结果可附 CI 链接、脱敏截图或结论可追溯的证据。
- 使用 PR 模板记录变更范围、已跑检查、未跑/失败项及风险。鉴权、数据、审批或外部行为有改动时，给出拒绝路径的回归证据；涉及迁移或上线的改动注明影响范围、验证步骤和回滚方案。
- 把 demo、mock、`needs_key`、未实测明确标签化，不用截图、通过的单测或替代环境冒充真实端到端验收。推送、发布、真实外部操作由有权限的人明确确认。本次任务的批准不自动授权下一次操作。
