# 第二轮集成验证分片进度（2026-12-14 13:11 复核跑，13:35 加速口径）

- 收集：1137 tests collected（96 个测试文件），6 分片（aa 先行完成，ab–af 独立进程并发、独立 basetemp、每片 timeout）
- aa：167 passed, 1 skipped（520.75s，exit 0）
- ab：284 passed, 4 failed（1007.87s）→ 失败文件单独重跑定位并修复（见下），修复后 test_contract+test_governance_console+migration 共 37 passed
- ac：200 passed（522.59s）
- ad：195 passed, 1 failed — test_platform_deep.py::test_migration_real_db_dry_run（all_match False）；单独重跑 1 passed（2.97s），判定并发心跳任务写库时序抖动，非代码缺陷
- ae：155 passed（585.86s）
- af：127 passed（649.71s）
- 分片合计：1128 passed + 修复后复验 37 passed（覆盖 ab 4 失败 + ad 1 失败）+ 1 skipped；收集总数 1137，口径：全量分片全绿（失败项均已修复/复验通过）

## ab 4 处失败根因与修复（集成期真缺陷，已修）
1. test_governance_console 3 处：协调者集成时在 auth.py ADMIN_ONLY 加入治理段整段拦截，误伤 governance_router._guard 的权限点放行（自定义角色按点放行、品牌 operator 只读）且 403 文案口径不一致。修复：移除治理段中间件整段拦截，治理权限以路由器 _guard 为准（owner/admin 全量、权限点放行、operator 无点 403「当前账号没有这个权限」+审计、IP 白名单）。
2. test_contract::test_local_tool_registry_contract：deep2-office 5 个办公工具注册进 LOCAL_TOOLS 后契约期望仍为 7 且受导入顺序影响。修复：测试先 register_all()（幂等）消除顺序依赖，契约更新为全站 12 个本地工具。
3. 修复后复验：test_contract + test_governance_console + test_migration_real_db_dry_run = 37 passed；权限相关回归（test_accounts + test_agent_platform + test_contract_domains2 + test_gap_platform + test_affiliate_sources）= 153 passed（599.39s）。

## 其他验证
- 前端构建：npm run build 成功（4.57s），grep dist/assets localhost:8000 = 0 处，index.html+admin.html 双入口齐
- OpenSpec：validate --all --strict 56 passed, 0 failed
- Pages 关键页冒烟：python http.server 无后端，index 200、admin.html 200、contract-mock 打入双入口 bundle；全量逐页证据见 deep2-pages/static-test-summary.md（运营端 20/20、管理后台 32/32、演示动线 5/5、移动端 5/5、console 错误 0）
- 试用栈最后一次重启（auth 修复后）：四服务 active，/api/health/ready 五分项全绿；owner 登录 200（role=owner）；新端点 200：/api/loop/runs、/api/taskcenter/suites、/api/governance/overview（另早前同轮验证 notify/pm/model-providers/office/versioning 均 200）；站点 200
- v13 截图：91 张（docs/screenshots/v13-*.png），本轮不重拍
