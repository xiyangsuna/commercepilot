# listing-generation Specification

## Purpose

Listing Agent 基于选品分析结论与知识库技巧生成商品文案策略，
护栏拦截夸大宣传与侵权风险，人工定稿后才进入开店包。

## Requirements

### Requirement: 文案策略生成
Listing 生成 SHALL 以产品参数模型为输入（产品名、品类、材质、规格
参数、适用场景、核心卖点、禁忌词、目标平台），并结合选品上下文
（竞品高频词、价格带、证据、竞品品牌名）由 LLM 生成：平台字数
约束内标题（国内版+英文版）、核心卖点、详情页成稿、定价话术与
搜索词。每条卖点 SHALL 引用证据 id 或产品参数来源，无有效引用的
卖点 SHALL 标注为推测。生成结果 SHALL 可人工编辑保存并导出
Markdown 与纯文本。

#### Scenario: 生成喂食器 Listing
- **WHEN** 商家录入喂食器参数（材质/规格/卖点）且选品上下文含竞品词频与价格带
- **THEN** 输出标题在平台字数约束内、卖点带证据引用、详情成稿可导出

#### Scenario: 人工编辑后导出
- **WHEN** 商家修改标题并保存
- **THEN** 编辑落库且导出文本含修改后标题，护栏复检结果随附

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

### Requirement: 无 LLM 时明示需配置
未配置任何 LLM 时，物料生成 SHALL 明确返回 `needs_llm` 状态与
配置指引，MUST NOT 以模板拼接文案冒充生成结果。

#### Scenario: 无 key 请求生成
- **WHEN** 环境无 LLM 配置且请求生成物料
- **THEN** 返回 needs_llm 与配置指引，不产出标题/卖点文案

### Requirement: 物料护栏全覆盖
物料护栏 SHALL 扫描标题、卖点、详情成稿、定价话术与搜索词，
拦截绝对化用语、未证实功效宣称、竞品品牌名与商家录入的禁忌词；
命中 SHALL 降级改写或删除并标记 `needs_review`，MUST NOT 直接
定稿。标题超过目标平台字数约束 SHALL 标记待人工处理。

#### Scenario: 禁忌词被拦截
- **WHEN** 成稿含商家录入的禁忌词
- **THEN** 护栏标记该词并从文案中移除，状态为 needs_review
