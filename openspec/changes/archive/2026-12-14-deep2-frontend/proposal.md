# Change: 第二轮深度优化 D 线 — 前端一致性巡检与修复

## Why

九域（今日运营/商品中心/交易中心/库存履约/客户中心/营销中心/市场洞察/
数据分析/Agent 团队中心）与管理后台经多轮并行开发后，各页空状态、错误文案、
加载态与移动端布局口径不一：部分页面仍直抛 HTTP 状态码/后端技术措辞
（如「后端未返回…」「HTTP 500」）给运营用户，部分空状态只有一句话无下一步
动作，部分加载态用整页骨架冒充表格/列表或用纯文本「加载中…」，375px 下
个别宽表/工具栏存在挤压风险。运营端零异常外抛是既定硬规则，需要逐页巡检
并统一口径，同时重拍 v13 截图覆盖九域与管理后台主要页。

## What Changes

- 巡检：用 Playwright（本地 4173/预览端口，连试用后端 8000 只读巡检，不重启
  后端；写操作验证用 8001 临时后端+临时 DB）逐页检查运营端九域全部路由页、
  Agent 团队中心各 Tab 与管理后台全部路由页的空状态、错误态中文文案、
  加载态（骨架/占位）与移动端（375px）布局，问题清单写入
  `backend/evidence/deep2-frontend/`。
- 错误口径统一：所有直连 fetch 的组件/API 层（api-ra/rb/rd/re 与组件内
  p1Fetch 等）统一经友好映射——后端中文业务文案（无技术痕迹）可直显，其余
  按状态映射为友好中文，细节只进 console；运营端页面与 toast 不出现 HTTP
  状态码、路径、堆栈、英文异常与「后端未返回/服务端端点未合并」等技术措辞。
  `api.ts` 仅改错误文案映射相关（如有），并在汇报中说明。
- 空状态口径统一：无数据（还没有X+导入/新建/去X动作）、筛选无结果
  （没有符合筛选条件的X+清除筛选）、尚未运行/待输入（尚未…+操作指引）、
  无权限三类口径一致；主要页空状态给出标题、说明与下一步动作。
- 加载态统一：各页 loading 使用与目标布局接近的骨架 variant（table/list/
  chart/kpi/cards/page），纯文本「加载中…」改为骨架或带状态标注的占位；
  缺失重试的错误态补齐恢复动作。
- 移动端修复：375px 下页面无横向溢出，宽表在容器内横向滚动，工具栏/分段
  控件/页头动作区可换行或横滑不挤压。
- 截图：重拍 `docs/screenshots/v13-*.png`，覆盖运营端九域主要页+团队中心
  +管理后台主要页（参照 v12 的 38 张覆盖面），截图为真实页面状态不造假数据。

## Impact

- Affected specs: frontend-ux（新增一致性巡检口径要求）。
- Affected code: `frontend/src/` 下组件与页面（证据卡 Evidence 组件除外，
  属 B 线；`api.ts` 仅错误文案映射）、`docs/screenshots/v13-*.png`、
  `backend/evidence/deep2-frontend/`、`openspec/changes/deep2-frontend/`。
- 不改：后端代码、README、能力矩阵；不重启试用后端 8000；不推送 GitHub。
- 验证：`openspec validate deep2-frontend --strict` 通过后实现；
  `npx tsc -b` 通过；完整构建由协调者统一做（本线若构建验证须 grep
  dist/assets 确认无 localhost:8000）；完成后 `openspec archive deep2-frontend -y`。
