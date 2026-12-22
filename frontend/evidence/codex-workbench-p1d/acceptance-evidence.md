# P1d 验收证据汇总（2026-12-21）

## 验收门逐项结果

### ① 逐元素对照表全勾
见 `element-checklist.md`：P0 全部 ✅、P1 全部 ✅、P2 如实标注未做。

### ② 全流程跑通（回放 + 本地 mock SSE 双路实测）
脚本 `verify-p1d.mjs`（Playwright 真实渲染，生产构建 dist）：**21/21 PASS**
（结果 `verify-results.json`）。
- 回放路（P0 真跑录制，311 条 PG 形状事件）：发问→思考流（双通道）→
  delegate 工具卡（commentary×15+工具×16）→审批卡三档→结论→成果抽屉；
  steer 队列注入、审批决定、渲染延迟、轮次指标全过。
- live 路（mock-codex-kernel.mjs 实现 P1a 预期接口形状，事件源同为 P0 录制）：
  发问→思考流→工具卡→steer 队列→Send now 注入→断线重连（seq 补齐）→
  审批卡→审批决定走 API（防重放）→interrupt 中断，全过。
- **边界标注**：live 路为「前端行为验证」（mock 后端）；P1a 真实后端联调
  （真实 run 数据、真实审批落库、真实 steer 注入效果）待 P1a 就绪后复验。
  接口层已隔离在 `api-client.ts`（CW_API 路径表），P1a 形状若有出入只改此文件。

### ③ 首内容/静默前端体感复核
- 回放以真实时间戳 30–60 倍速播放，渲染延迟探针（事件到达→下一帧）：
  141 样本，avg 7.4ms，max 56.2ms —— 事件到达即渲染，无前端侧额外静默。
- 事件流本身：首内容 0.015s、最大静默 3.54s（心跳 47 次），与 P0 实测
  （首内容 0.092s 口径含网络、最大静默有效 3.59s）一致量级。
- reducer 为纯函数即时应用，无节流/防抖/批量延迟。

### ④ 截图 9 张（Playwright 真实渲染，逐张目检）
`docs/screenshots/v26-codex-workbench/`：
01 主界面全景 / 02 思考+工具卡展开 / 03 审批卡 / 04 成果抽屉 /
05 模型选择器 / 06 steer 队列 / 07 试用栈旧工作台 / 08 试用栈新工作台 /
09 浅色主题。待协调线交用户 verdict。

### ⑤ 构建 grep + 旧工作台冒烟
- `npm run build` 成功；`grep -rl localhost:8000 dist/assets/` 无命中（exit 1）；
  codex-workbench 独立 chunk（lazy），不进首屏。
- 旧工作台冒烟：mock 路与试用栈路均 PASS（登录正常、旧工作台正常打开、
  新入口按钮可见、双向切换正常）。

## 试用栈部署验证
- 前端重建后 Caddy 读 dist 即生效（未改服务配置；发现 frontend 服务 inactive
  已 `systemctl start` 恢复，未改 unit）。
- `GET /` 200、`GET /api/health` 200（Caddy 代理真实后端）。
- 真实 owner 登录：旧工作台正常 → 点「Codex 工作台（新）」→ 新路由打开
  （模式徽标「回放」——P1a 未部署时自动探测回退，诚实标注）→ 回放播放
  delegate 卡可见 → 浅色主题 → 返回旧工作台，全过（`verify-trial.mjs` 6/6）。

## 回放验证 vs 真实联调边界
| 项 | 已验证 | 待 P1a 联调复验 |
|---|---|---|
| 事件映射/渲染/思考双通道/工具卡/计划 | 回放（真实录制事件）✅ | 真实事件流同构，预期直通 |
| SSE 断线重连 seq 补齐 | mock SSE ✅（after_seq 补发+去重） | 真实后端补发语义 |
| steer 注入 | mock ✅（前端队列+注入呈现） | 真实 turn 边界注入效果 |
| interrupt | mock ✅ | 真实 turn 中断终态 |
| 审批决定 | mock ✅（三档+防重放前端侧） | 真实落库+artifact 版本执行 |
| 成果抽屉数据 | 回放 fixture ✅ / live 复用既有 artifacts·evidence 接口（mock 验证） | 真实 run 数据 |
| 模型选择器 | 前端 ✅（待接入诚实空态） | Responses key 接入后启用 |

## 已知差距
- P1a 接口路径为预期形状（/api/codex-kernel/*），以协调线通知为准对齐 api-client.ts。
- approval_requested/approval_decided 为前端预期 PG type（方案 §1.3 表未单列审批事件），
  需 P1a 确认命名；映射层对未知 type 容错，改名只改 item-to-parts 两处 case。
- delegate_tool_completed 的完成时刻在回放 fixture 中为近似（录制无工具完成时间戳），
  UI 不展示该近似值；工具结果摘要以证据引用呈现（录制无逐工具结果文本，不编造）。
- 设置页/附件/Files·Terminal 面板为 P2，未做。
