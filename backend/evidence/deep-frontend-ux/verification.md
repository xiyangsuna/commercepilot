# deep-frontend-ux 验证记录（模块 H，2026-12-13）

环境：本地隔离后端（DB 副本 /tmp/cp-smoke.db，端口 8001）+ Vite dev(5199)/preview(5299) +
Playwright headless Chromium；沙箱 1.5 CPU，绝对毫秒数偏保守，相对顺序与结构结论有效。

## 构建

- `VITE_API_BASE= npm run build` 通过（tsc -b + vite build，28.10s），日志 build.log。
- 产物：Overview-CYni7PKB.js 21.62KB、OverviewCharts-CevQeorZ.js 3.98KB、charts-BuNBDy5Z.js 492.40KB。

## 首屏图表懒加载验收

- Overview chunk 静态 import charts 分包次数：0；main chunk：0。
- charts 仅被 OverviewCharts chunk 静态 import；Overview 以动态
  `import('./OverviewCharts-...js')` 加载，charts 仅出现在动态 import 的
  __vite__mapDeps 依赖映射中。
- 首屏渲染路径静态 recharts 检查：App/Overview/AgentGraph/shared 均无静态
  recharts import；TrendChart/RadarView/BrandPanel/SelectionLab/AnalysisStudio
  均在既有路由级 lazy 分包内。

## 二次打开 KPI 可见时间（生产构建 + preview，页内 performance 时钟）

- responseEnd 86ms；DOMContentLoaded 607ms。
- Overview 骨架出现 1583ms；KPI 数据可见 1818ms（骨架→KPI 235ms，缓存命中）。
- 图表渲染完成 3510ms（charts chunk 2199ms 开始请求，不阻塞 KPI）。
- Playwright 外层计时 3 次 reload 中位数 5332ms（含自动化轮询与并行构建负载，偏高）；
  页内 MutationObserver 标记为权威口径。
- 剩余成本：vendor JS 解析（DCL→骨架约 976ms，沙箱 CPU 受限）与会话校验
  （/api/auth/me），属 App/api 缓存域（主代理），H 模块已把数据等待段压到 235ms。

## 功能冒烟（真实接口数据）

- 慢连接（bootstrap 延迟 2.5s）下 Overview 专属骨架可见：是。
- 类目下钻：点击「公开源 · 30 条」→ 明细列表出现且含去选品按钮：是。
- KPI 下钻：点击「待审批运行」卡 → 行动队列出现 KPI 下钻筛选：是。
- 全局搜索 Ctrl+K 打开；搜「客服」命中工单 TKT-seed-7 与知识库 playbook；
  搜「宠物」命中热点与选品结论案例（/api/review/cases）；Enter 选中工单 → 跳客服页：是；
  Esc 关闭：是。截图 cp-search-desktop.png。
- 移动端 375px：修复前 Overview scrollWidth 776（队列 wrapper 缺 min-w-0，
  表格撑爆栅格）；修复后 Overview/下钻后/客服/搜索均为 375/375 无横向溢出；
  导航抽屉可开；移动端类目下钻可用。截图 cp-overview-mobile-v2.png。

## App.tsx 合并补丁（协调者执行，本模块未改 App.tsx）

验证期间临时挂载测试后已还原，App.tsx 与测试前备份 diff 为 0。
正式合并只需两处：

1. import 区（LoginPage import 之前）加：
   `import GlobalSearch from './components/GlobalSearch';`
2. AppShell 的 headerExtra 内、SegmentedControl 之前加：
   `<GlobalSearch onNavigate={navigate} onSelection={goSelection} onAnalysis={goAnalysis} market={market} />`

## 遗留

- 物料无列表接口，全局搜索物料组按物料 ID 精确查询（已在 UI 明示）。
- 全局搜索正式生效依赖协调者合并上述 App.tsx 补丁。
- 前端视觉改动截图已留证据目录，按流程给用户过目后再推送。
