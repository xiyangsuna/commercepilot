# listing-generation Specification

## Purpose

Listing Agent 基于选品分析结论与知识库技巧生成商品文案策略，
护栏拦截夸大宣传与侵权风险，人工定稿后才进入开店包。

## ADDED Requirements

### Requirement: 文案策略生成
Listing Agent SHALL 基于选品结论与竞品卖点词频生成：商品标题
（国内版+英文版）、核心卖点（引用竞品证据或 playbook）、详情页
结构、定价话术要点。生成内容 SHALL 标注所依据的证据 id。

#### Scenario: 生成喂食器 Listing
- **WHEN** 选品结论为宠物喂食器 Go
- **THEN** 输出含双语标题与卖点且每条卖点带证据引用

### Requirement: 夸大与侵权护栏
输出护栏 SHALL 拦截绝对化用语（最/第一/100% 等）、未证实功效
宣称、竞品品牌名侵权使用；命中时 SHALL 降级改写或标记待人工
处理，MUST NOT 直接定稿。

#### Scenario: 绝对化用语被拦截
- **WHEN** 草稿含「全网第一」
- **THEN** 护栏标记该句并给出合规改写建议

### Requirement: 人工定稿门
Listing SHALL 经人工确认（Pipeline 审批门）后才标记定稿并进入
开店包；未定稿版本 SHALL 可重新生成或编辑后再次提交。

#### Scenario: 未确认不定稿
- **WHEN** Listing 已生成但未审批
- **THEN** 开店包导出标注 Listing 为草稿状态
