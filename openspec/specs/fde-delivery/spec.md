# fde-delivery Specification

## Purpose

FDE 现场交付能力：docker-compose 私有化部署与部署手册、ERP/CRM 存量系统 webhook 集成示例、需求翻译与场景识别工具包、验收口径与培训手册模板、方案一页纸，让系统能被客户现场端到端交付与验收。

## Requirements

### Requirement: 私有化部署交付
系统 SHALL 提供 docker-compose 一键部署（后端+前端）与部署手册，
本地验证可启动。

#### Scenario: compose 启动
- **WHEN** 执行 docker compose up
- **THEN** 服务健康检查通过（或诚实报告环境阻塞与替代验证）

### Requirement: 存量系统集成示例
系统 SHALL 提供模拟 ERP/CRM webhook 对接示例（订单/库存事件入站、
分析结论出站），含契约测试。

#### Scenario: webhook 联调
- **WHEN** 发送模拟 ERP 订单事件
- **THEN** 系统接收并触发客服/选品相关处理，契约测试通过

### Requirement: 验收与方案材料
系统 SHALL 提供验收口径模板、方案一页纸（业务价值+验收标准）、AI
辅助开发流程文档（OpenSpec 驱动、测试门禁、人工验收），如实不夸大。

#### Scenario: 材料齐备
- **WHEN** 查看 docs
- **THEN** 验收模板/一页纸/AI 流程文档存在且与实测证据一致
