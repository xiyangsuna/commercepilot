# browser-tools Specification

## Purpose

浏览器操作工具（借 Freefall 流式动作与安全门模式）：Agent 可在用户
授权的商家后台域名白名单内打开页面、截图取证、点击与填写，全部走
既有工具元数据分级与审批门；dry-run 预览先出动作计划、批准后执行；
登录态或浏览器环境缺失时诚实 needs_config，不假成功。

## ADDED Requirements

### Requirement: 浏览器工具分级与取证
浏览器工具 SHALL 注册统一元数据（side_effect/risk/idempotency）；
open/snapshot 为 read，click/fill 为 commit 并经审批门；每步 SHALL
截图取证并关联 run 与 tool_call 落证据。

#### Scenario: 点击动作经审批
- **WHEN** Agent 提议点击提交按钮
- **THEN** 动作进入等待审批，批准后执行并回执含执行后截图证据

### Requirement: 域名白名单与登录态门控
浏览器工具 SHALL 仅操作配置白名单域名；目标不在白名单或登录态配置
缺失 SHALL 返回 needs_config 与缺失项，SHALL NOT 绕登录墙、破验证
码或伪造账号。

#### Scenario: 白名单外域名被拒
- **WHEN** Agent 提议打开白名单外 URL
- **THEN** 工具拒绝执行并返回明确原因，不产生网络请求

### Requirement: dry-run 零副作用
run 级 dry_run 下 commit 浏览器工具 SHALL 只产出预览 artifact（动作
计划与预期效果），SHALL NOT 执行真实点击/填写；tool_executions 与
业务副作用计数 SHALL 不变。

#### Scenario: dry-run 预览不落副作用
- **WHEN** dry_run 运行执行到点击步骤
- **THEN** 产出预览 artifact 且业务表计数不变，事件标记 dry_run

### Requirement: 两级模型分工
系统 SHALL 支持 PLANNER_MODEL/DECIDER_MODEL 可选配置：规划模型负责
计划与结论，快速决策模型负责小步工具判断；未配置 decider 时 SHALL
回退单模型并在运行快照诚实标注，记账沿用预算口径。

#### Scenario: 未配置 decider 时回退
- **WHEN** 仅配置规划模型启动运行
- **THEN** 运行以单模型完成且快照标注 decider 未配置，不伪装两级分工
