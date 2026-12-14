# Change: T 线 — GitHub Pages 常驻预览 Mock 模式补全（展示版）

## Why

用户定版：现阶段只做 GitHub Pages 展示版，Pages（https://xiyangsuna.github.io/commercepilot/）为常驻访问入口。Pages 是纯静态托管、无后端；现状 auth.ts 有 contract-mock 登录（admin/admin123、operator/operator123，网络不可达时回退），但 api.ts 无 mock 数据层，App 在后端不可达时显示「后端未连接」卡，Pages 上数据页不可用。展示版要求：Mock 数据像真实运营数据且自洽、九域+团队中心+管理后台每页有内容、演示动线（选品→深度分析→上架物料→客服处理→经营复盘）可一路点通、移动端 375px 可看、全程标注 Mock 不得冒充真实数据。

## What Changes

- 前端 Mock 数据层 `frontend/src/mock/`：按域组织的自洽演示数据集（商家/商品/订单/库存/客户/客服工单/热点/复盘/Agent 运行记录/治理概览等），与后端响应 schema 对齐；订单引用商品、工单引用订单、复盘数字与订单汇总对得上、团队运行记录与待批准计数一致。
- Mock 分发接入点（api.ts）：仅当会话 source=contract-mock 时激活；数据请求走本地 Mock 数据集（含直连 fetch 的组件与 api-r* 模块，经统一分发拦截）；写操作本地内存模拟并明示演示模式（可见反馈、不落库）；Mock 响应不写入真实 GET 缓存，防止污染真实模式。
- 双入口静态可用：运营端 / 与管理后台 /admin.html 在无后端时均可 mock 登录、导航、浏览主要页面；管理后台 mock 账号 admin 可进、operator 被拒口径与真实一致（既有路由守卫）。
- Mock 标识：顶栏「演示数据（Mock）」徽标 + 页脚/数据区标注，界面明示当前为演示数据。
- SSE 实时层在 Mock 下降级为静态：不建真实连接、不刷屏重连文案，状态明示「演示模式」。
- 真实模式不受影响：有后端时走真实 API；真实会话下后端临时不可达仍显示未连接卡，不回退 Mock 数据冒充真实。
- 验收：本地静态服务 dist（独立端口、无后端进程）Playwright 实测双入口登录→主要页面渲染→Mock 标识可见→零后端请求断言；截图 docs/screenshots/v13-pages-*.png（双入口 + 演示动线关键页 + 移动端）；构建 grep 无 localhost:8000；Pages 构建产物双入口文件齐全（index.html+admin.html）。

## Impact

- Affected specs: pages-mock-preview（新）
- Affected code: frontend/src/mock/（新）、frontend/src/api.ts（仅 Mock 分发接入点，缓存逻辑不回退）、frontend/src/App.tsx 与 AdminApp.tsx（mock 会话下 live 判定与 Mock 标识最小接线）、frontend/src/shells/AppShell.tsx（Mock 徽标）、docs/screenshots/v13-pages-*.png、backend/evidence/deep2-pages/
- 约束：不改后端、不改 auth.ts mock 账号口径、不改其他业务组件内部、不改 README；试用后端 8000 不重启（静态验证用独立端口且不连后端）；零异常外抛；Mock 数据不含真实密钥/内部 ID；不推送 GitHub（等用户截图确认）；全栈真机代码不删。
