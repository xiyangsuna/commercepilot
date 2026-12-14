# pipeline-launch Specification

## Purpose

分析驱动的开店决策链：选品分析→货源→利润复核→Listing 策略→
开店可行性→运营日历，每步产物为分析结论，三道审批门把关。
前端以单一「上架物料」工作台呈现：带入选品结论→生成物料与
版本→开店计划与审批门→导出。

## Requirements

### Requirement: Pipeline 阶段与产物
Pipeline SHALL 依次产出：选品分析报告、货源确认（1688 真实报价
或回退标注）、利润复核（含敏感度）、Listing 策略、开店可行性
分析、30 天运营日历。每阶段产物 SHALL 落库为 artifact 并可单独
读取。

#### Scenario: 全程跑通一个品类
- **WHEN** 以「宠物喂食器」启动 Pipeline 并逐门批准
- **THEN** 六阶段产物齐全且状态 completed

### Requirement: 三道审批门
选品 Go、Listing 定稿、开店计划 SHALL 各设 interrupt 审批门；
未批准时 Pipeline SHALL 停在 awaiting_approval，拒绝时 SHALL
记录理由并可回退重跑该阶段。

#### Scenario: 选品门拒绝
- **WHEN** 用户在选品门选择拒绝并填写理由
- **THEN** Pipeline 停在该阶段且理由落库

### Requirement: 开店可行性分析
Launch Agent SHALL 对比 Shopify/抖音小店/淘宝/拼多多/速卖通的
费用、门槛、适合品类与回款，给出推荐与理由，并产出店铺搭建
清单、首批 SKU 计划、定价策略、上架检查表、客服话术初始化
（复用 Support 政策库）。系统 MUST NOT 代替用户在真实平台注册，
UI SHALL 明示注册由用户本人完成。

#### Scenario: 平台推荐带理由
- **WHEN** 品类为低价家居小件且预算有限
- **THEN** 推荐结果含平台对比表与选择理由

### Requirement: 开店包导出
`GET /api/pipeline/{id}/export` SHALL 导出 Markdown 开店包：各阶段
结论、证据链接、审批记录、清单与日历；未定稿项 SHALL 明示状态。

#### Scenario: 导出开店包
- **WHEN** Pipeline 完成全部审批后请求导出
- **THEN** 返回含六阶段内容的 Markdown

### Requirement: 上架物料单一工作台
上架物料 SHALL 以单一工作台呈现一条完整链路：带入选品结论
（候选名称、结论、分数、售价、拿货价）→ 生成物料（产品参数
→ 标题/卖点/详情成稿）→ 版本与质量（多版本切换、质量评分、
平台规则检查、保存复检）→ 开店计划流水线（阶段产物与审批门）
→ 导出（物料 Markdown/纯文本与开店包）。页面 MUST NOT 并列
两个语义重叠的生成入口；物料生成区段 SHALL 作为工作台的
明确步骤嵌入，流水线区段 SHALL 明确其为开店计划与审批门
步骤。导航与路由 SHALL 只有一个「上架物料」入口。

#### Scenario: 从选品候选到导出一条线
- **WHEN** 运营从选品页把 GO 候选送入上架物料
- **THEN** 工作台顶部显示带入的选品结论，依次完成物料生成、版本挑选与导出，无需在两个入口间猜测先后

#### Scenario: 手动进入工作台
- **WHEN** 运营直接打开上架物料页（无选品带入）
- **THEN** 工作台明示可手动填写品类与产品参数开始，并保留回选品页核对利润的入口
