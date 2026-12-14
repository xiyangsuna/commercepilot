# Change: 第二轮深度优化 版本化中心线 — 管理后台版本中心

## Why

可版本化资产散落在各存储：Prompt 模板（platform_prompts + history）、Skill（manifest 版本字段）、Agent 配置（platform_agent_versions）、知识库 playbook、评测黄金集、客服政策（已版本化）、商家成本配置、连接器配置、模型路由、微调 versions.json、上架物料模板、自动化规则。改动无统一版本登记、无发布审批、无回滚、无 diff，Agent 运行也无法定位当时所用的 Prompt/Skill/模型路由版本，出问题无法复现与回退。本变更建统一版本中心：统一版本表 + 各资产快照适配器（只读现有存储做快照，发布时经适配器写回，不推翻现有存储），草稿→门禁→审批→发布→回滚全链路留痕，运行记录钉住所用版本。版本中心同时作为 P 线 AI 资产管理页的数据源（同源引用）。

## What Changes

- 统一版本注册表（backend/app/services/versioning.py）：版本表 asset_versions（asset_type/asset_id/version/content_hash/content_json/status/author/note/created_at + 发布/门禁/审批/回滚字段）+ 当前版本指针 asset_current + 版本审批 version_approvals。资产类型 13 类：prompt、skill、agent_config、expert_suite（预留，Q 线专家套件接入）、knowledge、evalset、support_policy、merchant_cost、connector_config、model_routing、finetune、listing_template、automation_rule。每类一个快照适配器：list_assets（枚举）、snapshot（读现有存储生成内容）、validate（内容校验）、apply（发布/回滚写回现有存储，复用既有写路径如政策 update_policy、Prompt 历史快照、Agent 配置快照）。
- 版本操作：新建草稿版本（快照当前源内容或提交编辑内容）；提交发布先跑评测门禁（候选内容校验 + 复用 eval runner.release_check 按资产类型映射黄金子集回归，不达标拦截并中文明示原因，版本停留草稿）；门禁通过生成待批准记录进版本审批队列（与现有待批准集合同口径，提供 collect 片段由协调者并入 approvals_router）；审批通过才 apply 写回并置为当前版本，旧版转 superseded；一键回滚生成新版本（内容=目标版本，旧当前版转 rolled_back，不删历史）；已发布/已替代版本锁定不可改（改草稿才可编辑）。
- 版本对比：字段级结构化 diff（逐字段 added/removed/changed）+ 文本字段行级 diff（后端 difflib 统一 diff，前端 jsdiff 渲染高亮）。
- 运行联动：团队运行 payload 与 trace 增加 versions 字段（运行启动时钉住各资产当前发布版本：Prompt/Skill/Agent 配置/模型路由/政策等），轨迹回放接口可按 run_id 查当时版本并定位到版本中心时间线。
- 页面：管理后台新增「版本中心」（frontend/src/components/VersionCenter.tsx，归入 AI 管理组，导航接入由协调者合并）：资产总览（类型筛选/搜索/当前版本/漂移提示）、单资产版本时间线、diff 对比、发布审批队列、建草稿/提交/回滚操作。P 线 AI 资产页以版本中心为数据源（同源引用，接口 GET /api/versioning/assets）。
- 验收：Prompt/Skill/客服政策/商家成本参数四类资产全链路（建版本→diff→门禁→发布审批→回滚→运行记录引用版本）测试通过；门禁拦截验证；Playwright 截图 v13-versioning.png、v13-versioning-diff.png（8001 临时实例+临时 DB）；证据 backend/evidence/deep2-versioning/。

## Impact

- Affected specs: versioning-center（新）
- Affected code: backend/app/services/versioning.py（新）、backend/app/versioning_router.py（新，/api/versioning/*，接口层强制 admin/owner；main.py 注册与 auth ADMIN_ONLY 由协调者合并，汇报给片段）、运行记录版本字段最小接线 backend/app/agents/graph.py（run_team/resume_team payload+trace 增加 versions，逐项汇报）、backend/tests/test_versioning_*.py（新）、frontend/src/components/VersionCenter.tsx（新；前端 diff 渲染借用 jsdiff `diff` 包，package.json 变更为集成项）、docs/screenshots/v13-versioning*.png（新）、backend/evidence/deep2-versioning/（新）。
- 不改：main.py、现有资产存储结构（适配器只读快照+发布写回复用既有写路径）、其他业务模块、README。
- 约束：试用 8000 不重启；发布/回滚/审批/门禁拦截全部进审计（versioning.*）；门禁拦截中文明示；零异常外抛；数字只写实测；不推送 GitHub。
- 借用口径：前端 diff 渲染用 jsdiff（BSD-3-Clause）；后端文本 diff 用 Python 标准库 difflib（PSF）；内容哈希 hashlib sha256；版本存储模式为快照表+当前指针（django-reversion/sqlalchemy-continuum 均绑定 ORM，与本项目原生 sqlite3 存储不契合，无成熟项目可直接覆盖统一多资产版本中心，自研薄层，核查结论落证据借用清单）。
