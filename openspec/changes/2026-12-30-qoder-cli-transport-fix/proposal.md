# 紧急修复：Qoder 执行层双路径打通（抽屉 engine + model_loop 传输定版）

日期：2026-12-30。来源：Qoder 接入验收线实测（health 通、应用内两条执行路径全断）。

## 根因

1. **抽屉写死 engine=codex**：`frontend/src/api.ts` 的 `createAskTask` 以
   `engine: 'codex'` 创建 run，该路径依赖仓库中不存在的 Codex app-server
   二进制，run 必然 failed。按已拍板架构裁定（Codex 内核只作执行器插件、
   抽屉走 live/ 通道 + 自编排路径），抽屉应改走 `model_loop`。
   （前端改动已由批 3a 并行落地并推送，见批 3 提案；本提案只记后端部分。）
2. **model_loop 的 Qoder 传输假可用**：`model_router.capability_for` 在
   `sdk_status().available` 为真时返回 `transport=qoder_sdk`，但无头 PAT
   模式下 SDK 的模型 catalog 未初始化，向 SDK 请求模型直接报
   `Main model "auto" of provider "qoder" not found in its catalog`，
   run 在产出任何事件前降级收尾（credits 0、无工具调用、只出降级模板）。
   同时默认模型名口径不一：health/配置默认 "Ultimate"，经直调实测在
   Qoder 侧当前不可用；实测可用的是 "Auto" 路由（`qodercli -p -m Auto`）。

## 定版改动（后端）

- `agents/model_router.py`：`capability_for("qoder", …)` 不再返回
  `qoder_sdk` 传输，定版只走 gateway（staged + prompt_json，经
  LLMClient → `call_qoder_cli` 子进程）。SDK runner 代码保留但退出
  model_loop 选择面（后续归批 7 插件化口径清理）。
- 模型名统一为 **Auto**：`config.py` 的 qoder 默认模型、
  `agents/model_providers.py` 的 `call_qoder_cli` 兜底默认与预置模型
  列表首位（`resolve_provider` 的默认取首位）、`agents/qoder_sdk_runner.py`
  与 `eval/runner.py` 的兜底默认，全部由 "Ultimate" 改为 "Auto"；
  本地实例 `backend/.env` 另加 `QODER_MODEL=Auto`（不入库）。
- **客服草稿执行器补线（复验②时发现的第三处断点）**：
  `services/support.generate_draft` 的执行器发现口径
  （`_discover_draft_executor`）只认 Ollama（env 门控）与
  `agents/llm_support` / `agents/support_llm` 两处预留模块，后者在仓库中
  从未实现——LLM 已接通时客服草稿仍只能出规则模板。本次新增
  `agents/llm_support.py`：`get_support_draft_executor()` 在
  llm_config 启用时返回基于 LLMClient 的执行器（候选草稿仍过
  generate_draft 的护栏，拦截降级口径不变），未启用返回 None
  回落模板。supervisor 计划步路径（agent run 的 save_draft 步）另有
  证据门降级行为，客服链的验收口径以产品原生 loop 链
  （POST /api/loop/support/start）为准。

## 验收（真跑，2026-12-30 本地 8790 实例）

- health：provider=qoder、model=Auto、llm_enabled=true。
- 问答：以与修复后抽屉相同的请求（POST /api/codex/runs,
  engine=model_loop）提问，run completed，结论为模型真回答（带证据
  引用的经营结论 + 指令要求的恰好七个字短句「先通数据再巡检」），
  scope 显示 qoder/Auto、staged、prompt_json。
- 客服草稿：见 tasks.md 复验记录。
- 成本口径说明：成本账本按 `call_qoder_cli` 回传的 `total_credits`
  入账；对照组两次应用外直调（短/长生成各一）Qoder 均返回
  `total_credits: 0`——该账号当前计量即为 0，账本如实记 0.0，
  非应用侧漏记。
