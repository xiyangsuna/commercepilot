# Change: 第二轮深度优化 P 线 — 管理后台治理控制台（按参考菜单补全）

## Why

管理后台现为四组（管理概览/Agent 平台/配置中心/治理与门禁/系统），与千问办公式参考菜单（工作台/用户与体验/组织与安全/AI 管理/数据与运营/开放与集成）差距明显：无组织与部门、无安全管控策略面、无数字员工档案、无 AI 资产统一清单、无网页发布、无用量计量与配额、无终端管理、无开放平台（Webhook/API 文档）、审计不可检索导出。集成架构定版：治理平面=管理后台按截图菜单重组为治理控制台，权限矩阵后端强制（owner>admin>operator），所有治理动作进审计。本变更逐项对齐 15 项（已有补深度、缺失新建），单商家轻量：组织管理做组织/部门/成员/角色，不做多租户计费，页面与文档明示边界。

## What Changes

- 菜单重组（AdminApp）：工作台（管理概览）/用户与体验（用户管理、个性化配置）/组织与安全（组织管理、安全管控、用户终端）/AI 管理（模型管理归位 L 线、数字员工、AI 资产、Agent 平台、知识库、评估门禁）/数据与运营（订阅与用量、数据统计、日志审计、网页发布、自动化、运行记录、商家成本、客服政策、店铺设置、备份）/开放与集成（开放平台、集成管理、数据源与连接器、店铺与渠道）。既有页面仅菜单归位，不重写。
- 后端新路由 backend/app/governance_router.py（/api/governance/*，接口层强制 admin/owner，operator 403；自助偏好与已发布页为受控例外）+ 服务 backend/app/services/governance_*.py（store/org/security/personal/usage/assets/publish），治理表懒建（governance_*），会话/锁定数据只读复用 auth 既有表，策略存治理表；全部治理动作写审计（governance.*）；密钥/令牌脱敏；错误体中文友好。
- 15 项逐项：①概览关键指标卡（用户数/今日调用/用量/待治理事项）②用户详情（登录历史/用量/会话）③个性化（用户偏好+站点品牌，运营端生效接口）④组织（组织/部门树/成员归属/角色权限矩阵+自定义角色权限点/部门数据范围轻量）⑤安全管控（锁定/密码/会话超时/IP 白名单开关与治理面强制/异常登录告警/敏感操作二次确认清单）⑥模型管理仅菜单归位（L 线实现）⑦数字员工（AGENT_ROSTER 同源：职责/技能/模型/工具权限/工作状态/绩效）⑧AI 资产（Prompt/Skill/知识库/评测集/微调版本统一清单：版本/状态/引用/上下线）⑨网页发布（报告/选品/活动一键发布可分享链接：发布/下线/访问统计/有效期，内容来自站内真实数据，脱敏不暴露内部 ID 与密钥）⑩用户终端（会话设备/IP/时间、远程踢出、异常标记）⑪订阅与用量（llm_usage 台账按用户/组织归集、配额与超限策略、报表导出）⑫数据统计（活跃用户/功能使用/Agent 运行/成本趋势，图表数据+导出）⑬日志审计补检索/导出/敏感高亮 ⑭开放平台（令牌复用 J 线 gap 实现+权限域、Webhook 订阅签名、开放 API 文档页）⑮集成管理聚合骨架（M/O 适配器入口，协调者对齐）。
- 前端新组件 frontend/src/components/governance/（菜单全貌与每项关键页，单商家轻量边界明示，零异常外抛）。
- 验收：逐项功能测试 + 权限矩阵测试（operator 403 接口层）；Playwright 截图 v13-gov-*.png（8001 临时实例+临时 DB）；证据 backend/evidence/deep2-governance/。

## Impact

- Affected specs: governance-console（新）
- Affected code: backend/app/governance_router.py（新）、backend/app/services/governance_*.py（新）、backend/tests/test_governance_*.py（新）、frontend/src/AdminApp.tsx（菜单重组）、frontend/src/components/governance/（新）、docs/screenshots/v13-gov-*.png（新）、backend/evidence/deep2-governance/（新）。main.py 注册、auth ADMIN_ONLY/PUBLIC 增补由协调者合并（汇报给片段）；不改 auth.py 核心、不改其他业务模块与 README。
- 约束：试用 8000 不重启；治理动作全审计；密钥脱敏；数字只写实测；不推送 GitHub。单商家轻量：组织/部门仅做归属与可见范围，不做多租户计费与隔离。
