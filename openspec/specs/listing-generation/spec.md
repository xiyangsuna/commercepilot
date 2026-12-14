# listing-generation Specification

## Purpose

Listing Agent 基于商家产品参数与选品上下文（竞品高频词、价格带、
证据、竞品品牌）由 LLM 生成可直接上架的物料：平台规范内标题、
带证据引用的卖点、详情页成稿、定价话术与搜索词，支持功能型/
场景型/性价比型三版本挑选；平台标题规则引擎（淘宝 30字/60权重、
拼多多/抖音规范、堆砌/密度检查）与扩充违规词库（广告法极限词+
平台违禁词）输出含词/位置/规则/改法的命中明细并护栏改写或标记
待人工；主图文案层级建议与完整度/合规/证据覆盖三项质量评分为
确定性计算。未配置智能生成服务时如实提示不编造文案。生成结果以
预填式落点：写入 localStorage 交接键 cp_listing_prefill（结构
{title, category, price, skus, main_image_copy, generated_fields,
source:'listing_agent'}）并跳商品中心新建商品，表单按
generated_fields 高亮标注智能生成字段，商家保存才落库；类目属性、
运费发货设置与渠道发布状态随物料草稿保存并进入预填。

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

### Requirement: 平台标题规则引擎

系统 SHALL 按目标平台规范检查商品标题：淘宝/天猫按 30 汉字/60 权重
字符（汉字计 2、其余计 1）计长，拼多多/抖音按 60 字符计长，其余
平台沿用既有字数上限。检查 SHALL 覆盖：长度超限与过短、平台禁用
特殊符号、跨平台词（标题中出现其他平台名）、联系方式导流（手机号/
网址）、关键词堆砌（同一 2-4 字子串或分词重复出现 3 次及以上）、
关键词密度过高、标点滥用。每条命中 SHALL 输出词、位置（起止下标）、
规则标识、严重度（error/warning/info）与改法建议，并随附标题度量
（字符数、汉字数、权重、平台上限）。存在 error 级命中时物料 SHALL
标记 needs_review。

#### Scenario: 淘宝标题超 30 汉字被拦截

- **WHEN** 淘宝目标标题含 35 个汉字（权重 70）
- **THEN** 规则引擎输出 title_too_long 命中（error）并给出精简建议，
  物料状态为 needs_review

#### Scenario: 关键词堆砌被识别

- **WHEN** 标题中「收纳」重复出现 4 次
- **THEN** 输出 keyword_stuffing 命中，含重复词、首次位置与改法建议

#### Scenario: 合规标题无 error 命中

- **WHEN** 标题长度合规、无禁用符号与重复堆砌
- **THEN** 规则检查无 error 级命中，物料保持 draft

### Requirement: 违规词库扩充与命中明细

违规词库 SHALL 在既有绝对化用语与未证实功效词之外扩充：广告法极限
词（最高级/独家/首个/首家/百分之百/终身/裸「最」等，裸「最」排除
最近/最后/最终/最初）与平台违禁词（刷单/刷好评/好评返现/微信/
加微信/加V/私下交易/线下交易/站外交易等）。护栏扫描 SHALL 输出
命中明细（词、字段、位置、规则、改法建议、处置动作：已改写/已
移除/待人工）；平台违禁词 SHALL 从文案中移除，极限词有合规改写
映射时改写、无映射时标记待人工。`check_listing_text` 未传 platform
时 SHALL 保持旧版输出口径（仅绝对化/功效/品牌/禁忌四类）。

#### Scenario: 平台违禁词被移除

- **WHEN** 卖点含「加微信私下交易更便宜」
- **THEN** 护栏移除违禁词、标记 needs_review，命中明细含词与位置

#### Scenario: 旧接口兼容

- **WHEN** 以旧签名调用 check_listing_text（不传 platform）扫描含
  「微信」的文本
- **THEN** 不产生 platform_forbidden 类命中，输出与旧版一致

### Requirement: 多版本物料生成

物料生成 SHALL 支持 versions 参数，一次生成功能型、场景型、性价比型
三个角度版本（可子集），每版独立过护栏并附规则命中、质量评分与
主图建议；性价比型价格表述 SHALL 只使用给定价格带数字。结果顶层
字段 SHALL 镜像第一版以保持旧接口形状，全部版本置于 versions 数组。
无 LLM 配置时 SHALL 返回 needs_llm 且 versions 为空，MUST NOT 以
模板文案冒充版本。已有物料 SHALL 可经版本端点补生成三版本。

#### Scenario: 三版本一次生成

- **WHEN** 商家录入产品参数且请求 versions 三角度
- **THEN** 返回 3 个版本（功能型/场景型/性价比型），每版标题在平台
  约束内且带独立评分，顶层字段与第一版一致

#### Scenario: 无 LLM 请求多版本

- **WHEN** 环境无 LLM 配置且请求多版本生成
- **THEN** 返回 needs_llm，versions 为空数组，不产出任何版本文案

### Requirement: 主图文案建议

系统 SHALL 由卖点确定性生成主图文字层级建议：主标（产品名精简）、
副标（首要卖点精简）、角标（售价或规格亮点）、卖点条（至多 3 条
短卖点）与版式说明；每项 SHALL 引用对应卖点的证据 id。生成只做
截断与重组既有文案，MUST NOT 编造新宣称；无生成卖点时 SHALL 退回
商家录入核心卖点并明示来源，卖点不足时 SHALL 给出补充建议。

#### Scenario: 由卖点生成主图层级

- **WHEN** 物料含 4 条带证据卖点与售价
- **THEN** 主图建议含主标/副标/角标/3 条卖点条，每项带证据引用

### Requirement: 物料质量评分

系统 SHALL 对物料给出完整度、合规、卖点证据覆盖三项 0-100 分与
加权综合分：完整度按标题/卖点/详情/话术/搜索词的齐备程度计，
合规按剩余规则命中严重度扣分，证据覆盖按带有效证据引用的卖点
占比计。每个扣分项 SHALL 给出问题与改法。评分 SHALL 为确定性
计算（不依赖 LLM），人工编辑保存后 SHALL 重新评分。

#### Scenario: 低证据覆盖给出改法

- **WHEN** 4 条卖点中仅 1 条带有效证据引用
- **THEN** 证据覆盖分约为 25，改法提示为其余卖点补充实测或参数证据

#### Scenario: 完整合规物料高分

- **WHEN** 物料标题合规、卖点 4-6 条全带证据、详情 5 章齐备
- **THEN** 三项评分均不低于 80，综合分不低于 80

### Requirement: 物料预填交接（Sidekick 式）

上架物料生成后，系统 SHALL 以「预填到商品编辑」为主要落点：把标题、
类目、价格、SKU 建议、主图文案写入浏览器 localStorage 交接键
cp_listing_prefill，结构为 {title, category, price,
skus:[{spec,price,stock}], main_image_copy,
generated_fields:[字段名...], source:'listing_agent'}（与商品新建
表单约定一致），并经导航回调进入商品中心（route 'products'）新建
商品；商品编辑表单读取预填并按 generated_fields 高亮标注智能生成
字段，商家保存才落库，预填本身 MUST NOT 直接创建商品。交接数据
SHALL 另含字段级来源标注 highlights（智能生成/商家录入/选品带入
及其中文说明）、物料 ID、所选版本角度、质量评分摘要与生成时间
作为扩展信息。

#### Scenario: 预填交接数据完整
- **WHEN** 商家在物料页点击「预填到商品编辑」
- **THEN** localStorage 的 cp_listing_prefill 含 title、category、
  price、skus、main_image_copy 与 generated_fields，source 为
  listing_agent

#### Scenario: 预填不落库
- **WHEN** 预填完成但商家未在商品页保存
- **THEN** 商品库不新增商品，预填数据仅存在于交接键

### Requirement: 物料表单密度与草稿字段

物料表单 SHALL 包含类目属性（动态键值行）、运费发货设置（运费
方式、发货时效、发货地）与渠道发布状态（各渠道草稿/待发布标记）
字段；这些字段 SHALL 随物料草稿保存并进入预填交接数据。后端物料
编辑接口白名单之外的草稿字段 SHALL 在本地草稿中保存并在界面如实
标注保存范围，MUST NOT 假装已落库到后端。

#### Scenario: 草稿字段进预填
- **WHEN** 商家填写类目属性与运费设置后执行预填
- **THEN** 交接数据含类目属性、运费发货设置与渠道发布状态

### Requirement: 版本对比与质量评分保留

预填式改造后 SHALL 保留三版本（功能型/场景型/性价比型）对比与
质量评分展示：版本可切换载入编辑区并对比标题与综合分，质量评分
含完整度/合规/证据覆盖与问题清单；预填 SHALL 使用当前所选版本
文案并在交接数据中标注版本角度。

#### Scenario: 按所选版本预填
- **WHEN** 商家选中场景型版本后执行预填
- **THEN** 交接数据的标题与卖点为场景型版本文案，版本角度标注为
  场景型
