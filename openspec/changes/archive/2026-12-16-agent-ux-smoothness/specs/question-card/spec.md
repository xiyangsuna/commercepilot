# question-card Specification

## Purpose

澄清问题卡协议：Agent 需要补充信息时以选项卡提问（推荐项标记、
Other 自由输入恒可用），用户不答也按推荐值自动推进并明示假设；
用户选非推荐选项或自由补充后，后续步骤按所选内容重规划生效。
提问不打断流程，改答案一键可达。

## ADDED Requirements

### Requirement: 选项卡结构
input.required 事件 SHALL 带 question、结构化 options（每项含
value/label/recommended）、allow_other=true、recommended_value 与
auto_fill 说明；前端 SHALL 渲染为选项卡并提供 Other 自由输入。

#### Scenario: 模糊目标出问题卡
- **WHEN** 规划发现店铺范围未指定
- **THEN** input.required 带「按全店范围巡检（推荐）」等选项与 Other 入口

### Requirement: 不答自动填充
问题卡发出后系统 SHALL 即时按推荐值自动填充并继续（input.
auto_filled，touchpoint.required=false），并以假设横幅明示已采用的
假设，用户事后可改；不得阻塞等待用户答复。

#### Scenario: 用户不答继续跑
- **WHEN** 用户未对问题卡作出选择
- **THEN** 运行以推荐假设完成并在结论中标注假设来源

### Requirement: 改选与 Other 生效
用户选择非推荐选项或经 Other 自由输入补充条件时，系统 SHALL 经
消息通道接收（input.received）并重规划（plan.revised），后续步骤
按所选内容推进；终态后补充 SHALL 开新一轮并引用上轮结论。

#### Scenario: 选非推荐选项
- **WHEN** 用户在问题卡选择非推荐选项
- **THEN** 计划按所选范围修订，后续工具调用与结论体现该选择
