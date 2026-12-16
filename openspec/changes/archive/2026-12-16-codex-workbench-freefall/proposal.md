# Change: Codex 式工作台重写 + Freefall 集成

## Why

用户 2026-12-16 批准方案并明确要求集成 GitHub 项目
`walidboulanouar/freefall`（MIT，OpenAI Skydive 开源平替），且前端页面
要做成和 Codex App 一样的界面（视觉与交互贴近 Codex 实际界面，不只
布局模式）。Agent-first 改造（2026-12-15 收官，CI #76 全绿 1399
passed）已建成统一 Task/Run、PG 事件流、审批绑定版本哈希、租约/
fencing、checkpoint、Outbox 幂等骨架，与 Codex harness 的
Thread/Turn/Step + Op/Event 模型高度同构。本 change 在该骨架上：

1. 前端按 Codex App 蓝本重写 Agent 工作台（窄边栏线程列表、对话流
   紧凑活动行、计划清单实时勾选、底部圆角输入框含模型选择、审批卡
   内嵌对话流、成果文件卡），借鉴布局与交互模式，不复制商标/图标/
   专有素材；组件按借用铁律优先成熟开源实现。
2. 后端补齐 Thread/Turn 语义、steer 插话队列、协作式取消令牌树、
   token 流式事件、会话级工具授权（两级安全）。
3. 借 Freefall 的流式调度、planner+decider 两级模型分工、dry-run
   安全门、Esc 中断、MCP 模式，落地浏览器操作工具（商家后台网页
   操作，截图取证、审批门控、dry-run 预览、默认关）。

## What Changes

- 后端（Thread/Turn + steer + 流式 + 会话授权）：
  - `threads` 语义层：任务=Thread、运行=Turn；`runs` 增量加
    thread_id/turn_index（增量迁移、旧入口历史可读）；新增
    `/api/agent/threads` 集合与 `/turns` 多轮续跑（继承上一轮结论
    与成果引用）。
  - Steer 队列：`POST /api/agent/runs/{run_id}/steer` 幂等落库，
    `steer.received` 事件即时可见，下一步边界注入上下文并产生
    `steer.applied`；终态拒绝并给明确错误码。
  - 协作式取消令牌树：中断沿在途工具调用传播，迟到结果经 fencing
    拦截不触发写动作。
  - 流式输出：支持流式的 provider 产生 `message.delta` 事件（seq
    保序、断线可补发）；无原生流 provider（Qoder）不产生假 delta。
  - 会话级授权：`session_grants`（thread+tool 维度），commit 工具
    审批门可被本线程授权放行；可撤销、落审计事件，跨线程不生效。
- 前端（Codex App 蓝本重写）：
  - 窄边栏：新建任务、线程列表按时间分组、底部用户/设置区、Cmd+K。
  - 对话流：用户消息块、工具调用紧凑行（图标+状态）、计划清单实时
    勾选、执行摘要折叠、成果文件卡；审批卡内嵌对话流（动作详情+
    批准/拒绝/编辑）。
  - 底部圆角输入框：内嵌模型选择与发送；运行中变 steer 输入+停止
    按钮；Esc 中断；语音输入（Web Speech API，不支持诚实禁用）。
  - 状态全部来自事件流（seq 保序、去重、重连补发），无假进度/
    假流式；移动端分区适配。
- Freefall 集成（借模式、薄适配，决策落 docs/borrow-list.md）：
  - 浏览器操作工具 `browser.open_page/snapshot/click/fill`：工具
    元数据分级（read/commit）、截图取证落证据、域名白名单、登录态
    配置缺失时 needs_config 诚实空状态；写动作必经审批。
  - dry-run 预览：run 级 dry_run 下 commit 工具只产预览 artifact，
    零副作用有测试证明。
  - 两级模型分工：PLANNER_MODEL/DECIDER_MODEL 可选配置，未配置
    decider 回退单模型并诚实标注；记账沿用预算面板口径。
  - 浏览器工具同步注册 MCP 工具条目。

## Non-goals

- 不运行 Freefall 安装脚本/桌面二进制，不整仓 vendoring；只研读借鉴
  设计模式，少量代码引用保留 MIT 署名。
- 不复制 Codex 商标、图标与专有素材。
- 浏览器工具不绕登录墙、不破验证码、不伪造账号、不操作白名单外域名。
- 不改试用栈 env 与用户 Mac 配置；推送由父代理统一执行。
