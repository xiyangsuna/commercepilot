# deep-review Specification

## Purpose

热点日报深化（命中解释、内容选题、一键带入选品、推送卡片
操作）与经营复盘深化（利润偏差四因素归因、类目维度复盘、
结论沉淀 playbook、周报生成与推送），在既有 watchlist 商家
化排序与复盘报表之上补齐「为什么推、怎么拍、差在哪、沉淀
到哪」的日常闭环，数据不足与未配置状态一律如实明示。

## Requirements

### Requirement: 热点命中解释

系统 SHALL 为每条经商家化排序的热点附命中解释：命中
watchlist 词时标注词与类型（关注类目/关键词/竞品词）；
热点类目与关注类目相关（类目词出现在热点类目或标题中）
时标注类目相关；速度异常时标注 velocity 的 z 分（相对
本批热点 velocity 均值与标准差，z≥1 视为异常，样本少于
3 条时 z 分不可算并明示）。无任何命中原因时解释 SHALL
明示「全网热度入选（未命中 watchlist）」，不编造原因。

#### Scenario: 命中关键词的热点

- **WHEN** watchlist 含关键词「车载香氛」且热点标题含该词
- **THEN** 解释 reasons 含 watchlist_hit 项，标注词与类型

#### Scenario: 速度异常

- **WHEN** 本批热点 velocity 分布中某条 z 分 ≥1
- **THEN** 解释标注 velocity_anomaly 与 z 分数值

#### Scenario: 未命中任何原因

- **WHEN** 热点未命中 watchlist 且速度不异常
- **THEN** 解释 summary 明示全网热度入选，不出现虚构命中

### Requirement: 热点内容选题生成

系统 SHALL 由热点生成小红书与抖音内容选题，每平台 3 个
角度（痛点型/测评型/场景型），每条含标题角度、钩子、
大纲结构（分段列表）与建议标签。LLM 可用时 MAY 经现有
LLMClient 生成并标注 mode=llm；无可用 LLM 或生成失败
时 SHALL 回退规则模板并标注 mode=template 与回退原因，
不把模板产出冒充 LLM 产出。

#### Scenario: 无 LLM 时模板生成

- **WHEN** 未配置 LLM 时请求热点选题
- **THEN** 返回双平台各 3 条选题，mode=template 并明示原因

#### Scenario: 选题结构完整

- **WHEN** 生成任意选题
- **THEN** 每条含 platform/title_angle/hook/outline/tags 字段

### Requirement: 热点一键带入选品

系统 SHALL 记录热点带入选品事件（话题、带入关键词、
市场、来源、时间）并返回选品参数（keyword/market/
question）；前端按钮 SHALL 先记录事件再复用既有
onSelection 通道跳转选品页。带入事件 SHALL 可查询。

#### Scenario: 带入并记录

- **WHEN** 对热点「车载香氛走红」执行一键带入
- **THEN** 返回选品参数且事件落库可查

### Requirement: 推送卡片操作 payload 与动作分发

系统 SHALL 为热点日报条目构造飞书交互卡片与钉钉
actionCard payload，按钮含「去选品」「忽略」「加
watchlist」，动作携带结构化参数（action/topic/keyword）。
卡片动作分发 SHALL 支持 mock 全链路：去选品记录带入
事件、忽略记录忽略事件、加 watchlist 真实写入
watchlist_items；未知动作 SHALL 拒绝并报错。

#### Scenario: 飞书卡片含三按钮

- **WHEN** 为热点构造飞书卡片 payload
- **THEN** payload 为 interactive 卡片且含三个带 value 的按钮

#### Scenario: mock 点击加 watchlist

- **WHEN** 以卡片动作参数分发 add_watchlist
- **THEN** watchlist 中出现该词且动作事件落库

#### Scenario: 未知动作拒绝

- **WHEN** 分发未知 action
- **THEN** 返回错误，不产生事件记录

### Requirement: 利润偏差四因素归因

系统 SHALL 以确定性公式拆解预测利润与实际利润的偏差：
单位利润 = 价格×(1−平台扣点−广告占比−退货率×退货损失
率)−单位成本−运费，总利润 = 销量×单位利润；用链式
替代法依次替代价格、销量、退货、广告四因素，贡献之和
SHALL 恒等于总偏差（成本/运费/扣点差异单列
other_residual 并计入恒等式）。预测参数 SHALL 可登记；
实际值由销售记录聚合（销量、均价、退款率、单位成本），
广告实际支出可登记。关键数据缺失时 SHALL 返回
computable=false 与 missing 清单，不给归因结论。

#### Scenario: 四因素贡献恒等

- **WHEN** 给定完整预测与实际参数做归因
- **THEN** 价格+销量+退货+广告+other_residual 之和等于总偏差（容差 0.01）

#### Scenario: 数据不足明示缺项

- **WHEN** 商品无销售记录或无预测登记时请求归因
- **THEN** computable=false 且 missing 列明缺项

#### Scenario: 主导因素识别

- **WHEN** 退货率实际远高于预测
- **THEN** 归因标注 dominant_factor=return 且其贡献为负

### Requirement: 类目维度复盘

系统 SHALL 按类目聚合：销量、金额、退款率、毛利与
毛利率（无成本数据明示不可算）、结论命中率（go 案例
经 outcome 关联商品映射到销售类目，映射不到的案例数
明示）、预测偏差（该类目有预测登记时给出偏差率）。
类目强弱标注 SHALL 给出规则口径（毛利率与命中率）。

#### Scenario: 类目聚合含命中率

- **WHEN** 某类目有已回填 go 案例且毛利为正
- **THEN** 该类目 hit_rate 计入该案例

#### Scenario: 未映射案例明示

- **WHEN** go 案例的关联商品在销售记录中找不到类目
- **THEN** 响应 unmapped_cases 计数包含该案例

### Requirement: 复盘结论沉淀 playbook

系统 SHALL 由归因与类目复盘规则生成带证据数字的结论
草稿；结论经批准（approved=true）后 SHALL 调用现有
knowledge 写入接口写入 playbook 并记录沉淀状态与
playbook id；未批准 SHALL 拒绝写入。沉淀记录 SHALL
可查询，选品侧引用通路 SHALL 能按关键词检索到已沉淀
playbook（数据通路与记录，不改选品实现）。沉淀审批是知识
治理动作：批准/驳回入口 SHALL 位于管理后台知识库管理，
批准接口 admin-only；运营端经营复盘 SHALL 只读展示结论
草稿并提示审批位置，MUST NOT 提供批准按钮。

#### Scenario: 未批准拒绝写入
- **WHEN** 以 approved=false 提交结论沉淀
- **THEN** 返回拒绝且 playbook 库无新增

#### Scenario: 批准后写入并可引用
- **WHEN** 以 approved=true 提交结论
- **THEN** playbook 落库、沉淀记录含 playbook id，且按关键词引用检索可命中

#### Scenario: 审批入口在管理后台
- **WHEN** operator 在经营复盘查看结论草稿
- **THEN** 只看到草稿预览与「沉淀审批在管理后台」提示，批准动作只能在管理后台知识库管理完成

### Requirement: 周复盘报告与推送

系统 SHALL 生成周复盘 Markdown 报告（窗口、命中率、
归因摘要、类目强弱、客服周报、沉淀记录），样本口径
SHALL 明示。推送尝试 SHALL 经现有连接器发送；连接器
未配置时 SHALL 如实返回 needs_config 与缺失 env，
不伪造送达成功。

#### Scenario: 周报生成

- **WHEN** 请求周复盘报告
- **THEN** 返回含归因与类目章节的 Markdown 与结构化摘要

#### Scenario: 未配置连接器推送

- **WHEN** 无任何连接器配置时尝试推送周报
- **THEN** 返回 needs_config 状态与缺失 env 清单

### Requirement: 深度接口面

系统 SHALL 提供 /api/hotspots/deep/* 与 /api/review/deep/*
接口（解释后热点、选题、带入、卡片 payload 与动作、
预测登记、归因、类目复盘、结论草稿与批准、引用检索、
周报与推送），由 review_deep_router 独立挂载，不改动
既有接口行为。

#### Scenario: 既有接口不受影响

- **WHEN** 调用既有 /api/review/report 与 /api/review/hotspot-daily
- **THEN** 响应结构与深化前兼容（仅新增字段）
