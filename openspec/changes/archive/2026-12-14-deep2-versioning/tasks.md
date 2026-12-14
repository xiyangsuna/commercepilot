# Tasks

- [x] 1.1 建 OpenSpec 变更并 strict validate 通过
- [x] 1.2 后端版本中心服务 backend/app/services/versioning.py：统一版本表+当前指针+审批表、13 类资产快照适配器（快照/校验/发布写回）、草稿→门禁→审批→发布→回滚、字段+文本 diff、运行版本钉住
- [x] 1.3 后端路由 backend/app/versioning_router.py（/api/versioning/*，admin/owner 接口层强制、审计 versioning.*、中文错误）+ 运行记录版本字段最小接线（agents/graph.py payload/trace versions）
- [x] 1.4 前端版本中心组件 frontend/src/components/VersionCenter.tsx（总览/时间线/diff/审批，jsdiff 渲染，导航接入片段交协调者）
- [x] 1.5 四类资产全链路测试（Prompt/Skill/政策/成本：建版本→diff→门禁→审批→回滚→运行引用）+ 门禁拦截/锁定/权限测试通过，证据落 backend/evidence/deep2-versioning/
- [x] 1.6 8001 临时实例 Playwright 截图 v13-versioning.png、v13-versioning-diff.png
- [x] 1.7 openspec archive deep2-versioning -y（Purpose 换真实用途）
