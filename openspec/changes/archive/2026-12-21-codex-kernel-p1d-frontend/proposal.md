# Change: Codex 内核 P1d 前端 1:1 工作台迁入生产前端

## Why

P1 方案（docs/codex-kernel-p1-plan.md §2 P1d）与原型截图已获用户批准
（2026-12-21 14:21「方案和截图都过关，按 P1a→P1d 开工」）。原型
（~/workspace/cp-codex-spike/frontend-prototype，P0 真跑回放驱动）需迁入
生产前端 frontend/src/codex-workbench/，以独立路由上线、旧工作台零改动
保留，并补齐流式回放动画、steer 队列真实化、interrupt、审批三档、
模型选择器与成果抽屉，接 P1a 事件流（SSE + seq 游标）。

## What Changes

- codex-workbench（新能力）：assistant-ui primitives 基座的 Codex 形态
  工作台——三栏布局、ThreadList 按域分组、Reasoning 双通道折叠
  （Codex reasoning + Qoder commentary）、工具卡具名 renderer +
  delegate 嵌套卡、计划清单（composer 上方 + 任务侧栏）、审批卡三档
  作用域（Allow once / Allow for session / 拒绝）、模型选择器
  （Qoder 挂靠默认 + Responses profile「待接入」诚实空态 + effort 四档）、
  成果抽屉（草稿 artifact + 证据 source/时间/hash + Sources）、
  steer 队列卡、interrupt、上下文环、心跳状态、快捷键与深浅主题。
- 事件映射层 item-to-parts.ts：PG 事件（方案 §1.3 类型表 +
  §1.7 delegate_* + approval_requested/approval_decided）→ 视图模型；
  未知 type 忽略不崩溃；事件到达即渲染，无前端侧额外静默。
- 事件流 event-stream.ts：SSE 消费 + seq 游标断线重连补齐；
  回放模式用 P0 真实录制事件（replay-fixtures/，由
  evidence/qoder-*.jsonl + qoder-stream-*.jsonl 转换生成）以真实
  时间戳倍速播放；真实模式接 P1a codex_kernel_router 接口
  （发问/steer/interrupt/审批决定/SSE），接口层薄适配隔离，
  P1a 形状若有出入只改适配层。
- 独立路由 #codex-workbench：App.tsx 只加路由分发（RouteKey +
  全屏渲染分支 + 导航入口），旧工作台组件零改动；不推送。
- 生产构建铁律：构建后 grep dist/assets 无 localhost:8000
  （api.ts 生产默认同源 + .env.production VITE_API_BASE=）。
- 前端永不抛原始异常：友好中文文案 + 恢复动作，细节进 console。

## Impact

- Affected specs: codex-workbench（新增）
- Affected code: frontend/src/codex-workbench/（新目录）、
  frontend/src/App.tsx（路由分发最小改动）；后端零改动（P1a 并行线）。
- 品牌：保留 CommercePilot 自有品牌名；布局与交互模式 1:1 复刻
  Codex 形态，像素按近似 token（官方规格未公开，如实标注），
  不复制 Codex 闭源资产。
