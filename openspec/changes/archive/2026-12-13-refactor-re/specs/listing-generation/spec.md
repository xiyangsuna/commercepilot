# listing-generation Specification

## ADDED Requirements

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
