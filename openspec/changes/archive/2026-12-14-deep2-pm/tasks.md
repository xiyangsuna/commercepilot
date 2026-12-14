# Tasks

- [x] 1.1 建 OpenSpec 变更并 strict validate 通过
- [x] 1.2 逐平台官方文档调研落 docs/connectors/pm-*.md（14 家，含借用决策表）
- [x] 1.3 PM 核心：统一接口/配置存储脱敏/状态映射/同步引擎/重试/冲突策略（pm_base.py）
- [x] 1.4 平台适配薄层：pm_domestic.py（8 家）+ pm_global.py（6 家）
- [x] 1.5 后端路由 pm_router.py（配置/测试/项目任务/一键建任务/回同步/Webhook/评论/同步记录）
- [x] 1.6 管理后台 PmConnectorsAdmin 组件（配置页+同步记录页）
- [x] 1.7 mock 全链路测试通过（每家鉴权→建任务→状态回同步→评论）+ 冲突/重试验证
- [x] 1.8 8001 临时实例截图 v13-pm-connectors.png、v13-pm-sync.png
- [x] 1.9 openspec archive deep2-pm -y
