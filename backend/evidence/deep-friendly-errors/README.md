# 运营端零异常外抛验收（2026-12-13）

## 代码层
- grep 全仓：`instanceof Error ?` 展示型残留 0；仅 auth.ts:125 一处控制流判断（网络错误走演示兜底，不展示）。
- err.message / error.message 原始展示残留 0；18 个组件使用 friendlyError。
- friendlyError 增强：后端中文业务文案直显（如登录失败原因），含 HTTP 码/英文异常特征一律走友好兜底，技术细节只进 console.warn。
- ErrorBoundary 已挂两端路由层（key=route）。

## Playwright 实测（本地 Caddy 4173 + 试用后端）
1. 后端全断（未登录）：登录页正常渲染，技术泄漏 0（无 HTTP 码/Failed to fetch/TypeError//api/ 路径/undefined）。
2. 登录后后端中断再刷新：页面以缓存数据正常渲染（今日行动 KPI 与图表可见），无技术泄漏；顶栏「刷新连接」为恢复动作。截图 cp-friendly-drop2.png。
3. 登录失败提示为中文友好文案「登录失败」（含后端业务原因直显），无英文报错。

## 口径
- 缓存渲染期间顶栏仍显示上次连接状态，属 SWR 缓存的预期行为；无缓存时走未连接卡（10 秒自动重试）。
