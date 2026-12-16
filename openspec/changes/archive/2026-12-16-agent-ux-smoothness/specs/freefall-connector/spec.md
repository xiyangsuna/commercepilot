# freefall-connector Specification

## Purpose

Freefall 连接器协议：开源项目 Freefall（MIT）经其 MCP 接口作为真
实工具/连接器集成进 CommercePilot 工具网关，浏览器操作能力走统
一治理（审批门、dry-run 预览、域名控制、管理端配置）；未安装或未
配置时诚实呈现 needs_config，不假装可用、不运行其安装脚本。

## ADDED Requirements

### Requirement: MCP 接口集成与网关治理
Freefall 工具 SHALL 经 MCP 接口注册进工具目录，调用 SHALL 走统一
网关（权限、审批门、预算、审计）；写操作 SHALL 支持 dry-run 预览
且默认 dry-run。

#### Scenario: 浏览器写操作先预览
- **WHEN** Agent 拟经 Freefall 在商家后台执行写操作
- **THEN** 先产出 dry-run 预览并进入审批，批准后才真实执行

### Requirement: 管理端配置与诚实态
管理端 SHALL 提供 Freefall 连接器配置与连通性测试；未安装/未配置
时状态 SHALL 为 needs_config 并给出配置指引，工具目录 SHALL NOT
将其标为可用。

#### Scenario: 未安装诚实呈现
- **WHEN** Freefall 服务未部署
- **THEN** 管理端显示 needs_config 与配置入口，Agent 不调用该工具编造结果
