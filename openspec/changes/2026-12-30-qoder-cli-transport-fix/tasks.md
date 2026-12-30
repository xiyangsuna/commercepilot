# 任务与复验记录

- [x] `capability_for` qoder 定版 gateway/CLI 传输（model_router.py）
- [x] 默认模型名统一 Auto（config.py、model_providers.py、
      qoder_sdk_runner.py、eval/runner.py；预置列表 Auto 置首）
- [x] 测试更新：test_model_routing 能力矩阵断言改按新定版；
      test_qoder_provider 两处默认模型断言 Ultimate→Auto
      （含用例改名 test_qoder_default_auto_1m_high）
- [x] 定向测试：test_model_routing + test_qoder_provider +
      test_model_providers + test_model_harness = 78 passed；
      test_agent_runs_core + test_agent_p2 + test_agent_admin +
      test_agent_loops + test_loop_ab = 90 passed
      （均以 CP_ENV_FILE 指向空文件运行，与 CI 同口径；本地 backend/.env
      含真实 PAT 时 config.py 会在 import 时加载 .env，
      test_model_providers 两条「无 env 未配置」断言会因此失败，
      属本地环境伪影、非本次改动引入，CI 无此文件不受影响）
- [x] 抽屉 engine 改 model_loop（批 3a 已落地并推送，api.ts:1488，
      远端读回确认 engine:'codex' 残留为 0）
- [x] 复验①问答真跑：run_62382d0916d34ac2 completed，模型真回答
      （七字短句校验通过），scope=qoder/Auto/staged/prompt_json
- [x] 客服草稿执行器补线：新增 agents/llm_support.py（发现口径对接，
      假客户端单测验证 draft_source=qoder 口径；test_support /
      test_support_loop / test_loop_engine / test_loop_router 共 44 passed）
- [x] 复验②客服草稿真跑（产品原生客服 loop 链）：POST
      /api/loop/support/start 以保温杯漏水退货原文真跑，
      loop-ee7f79a546de completed（mode=llm、stop=sufficient、门禁
      passed、verdict=draft_ready）；草稿证据
      key_numbers={draft_source: "qoder", executor: "qoder",
      guardrail_tripped: false}；工单 TKT-7941365d 落库
      （status=pending_approval、is_demo=false），并出现在
      GET /api/team/approvals 的 support_drafts 组（10 → 11 条，命中
      新工单）。注：agent run 计划步路径下 save_draft 步会被证据门
      降级（无真实订单证据时不执行写步，为既有设计纪律），故验收
      口径取 loop 链；该差异已在 proposal.md 注明。
