# knowledge-base Specification

## Purpose

知识库是 Agent 的经验记忆：国内外帖子与课程资源沉淀为带引用的
playbook，分析时检索引用。前端知识库页仅为查看/导入入口。

## ADDED Requirements

### Requirement: 来源真验证
知识来源 SHALL 逐个真请求验证（V2EX 公开 API、RSS、GitHub 配方、
公开课程目录等）；需登录或不可达的来源 SHALL 如实标注，MUST NOT
冒充已接入。验证结论记录于 docs/v02-knowledge-probe.md。

#### Scenario: 课程源需登录
- **WHEN** 某课程平台搜索接口要求登录
- **THEN** 矩阵标注 needs_login 并提供手动导入路径

### Requirement: Playbook 结构与种子
Playbook 条目 SHALL 含 scene/title/steps/source_url/source_type/
market/evidence/origin。种子库 SHALL ≥20 条且每条 source_url 真实
可达；origin=fetched 仅用于实抓内容，策展条目标 curated。

#### Scenario: 种子引用完整性
- **WHEN** 读取种子 playbook
- **THEN** 每条均有非空 source_url 与 steps

### Requirement: 分析引用经验
分析与选品/Listing 节点 SHALL 按 scene+market+关键词检索 playbook，
命中条目作为 kind=playbook 证据被结论引用（带链接）。

#### Scenario: 定价分析引用技巧
- **WHEN** 分析涉及定价且知识库有定价 playbook
- **THEN** 报告证据链包含该 playbook 条目链接

### Requirement: 手动导入抽取
系统 SHALL 支持粘贴文章 URL 或文本导入，规则式抽取标题与要点并
打标 scene/market，origin=imported；抽取失败 SHALL 返回明确错误。

#### Scenario: 粘贴文本导入
- **WHEN** 用户粘贴一篇选品经验文本并指定场景
- **THEN** 生成 playbook 条目且可在知识库检索到
