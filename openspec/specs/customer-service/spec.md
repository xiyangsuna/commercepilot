# customer-service Specification

## Purpose

客户中心客服处理：工单五类分流、政策知识库引用（运营端与草稿只
显示政策名，编号不外露）、回复草稿人工审批后发送、发送回执与客户
回复回流会话时间线、买家画像聚合（等级/历史订单/最近咨询/风险
标注，缺失明示）、SLA 统计与超时升级。工作台为三栏（会话队列
计数条+对话草稿审批+买家画像侧栏）；发送为商家粘贴到渠道后台后
回系统确认，不接真实渠道直发。

## Requirements

### Requirement: 工单分流五类
`POST /api/support/triage {text, order_hint?}` SHALL 把工单分到
查单（order_status）、退货（return）、改地址（address_change）、
投诉（complaint）、售前咨询（pre_sale）五类之一，返回类别、置信依据
（命中关键词/规则）、政策引用与回复草稿。

#### Scenario: 查单工单
- **WHEN** 文本含「包裹到哪了」
- **THEN** 类别为 order_status 且草稿含物流查询话术

#### Scenario: 投诉工单升级
- **WHEN** 文本含强烈负面词与投诉意图
- **THEN** 类别为 complaint 且优先级为 high

### Requirement: 政策引用

回复草稿 SHALL 引用政策知识库条目（退货时限、改地址条件、物流时效
等），引用 SHALL 以政策名（如「七天无理由退货」）呈现给商家与买家；
政策编号（POL-*）MUST NOT 出现在运营端界面与草稿正文中。工单响应
SHALL 提供 policy_names（政策名列表）供前端展示；无匹配政策时草稿
SHALL 明示「无匹配政策，转人工」。

#### Scenario: 退货引用政策
- **WHEN** 分流退货类工单
- **THEN** 草稿引用退货政策名（如「七天无理由退货」），草稿正文不含
  POL 编号

#### Scenario: 政策变更后草稿同步新名
- **WHEN** 政策标题被管理员更新后新建同类工单
- **THEN** 新工单草稿引用更新后的政策名与文本

### Requirement: 审批后发送
工单 SHALL 经批准后进入 `pending_send`（待发送）状态而非直接视为已
发送；批准记录含操作者与时间，可附最终回复文本覆盖草稿；未批准工单
MUST NOT 进入待发送或已发送统计；重复批准/对已发送工单批准 SHALL
返回冲突。

#### Scenario: 批准工单
- **WHEN** 对 pending 工单调用 approve
- **THEN** 状态转 pending_send 且记录批准时间

#### Scenario: 批准工单进入待发送
- **WHEN** 对 pending_approval 工单调用 approve
- **THEN** 状态转 pending_send 且记录批准人与批准时间

#### Scenario: 重复批准冲突
- **WHEN** 对 pending_send 工单再次调用 approve
- **THEN** 返回冲突错误且状态不变

### Requirement: 工单列表与 SLA
`GET /api/support/tickets` SHALL 返回工单列表（类别、状态、优先级、
创建时间、真实响应时长），并提供按真实时间戳计算的 SLA 统计（平均
首次响应、超时数、平均解决时长）；种子演示工单（is_demo）SHALL 不
计入真实统计，单独口径呈现。

#### Scenario: SLA 统计存在
- **WHEN** 请求工单列表
- **THEN** 响应含 sla 汇总字段

#### Scenario: SLA 按真实时间计算
- **WHEN** 工单在创建后 30 分钟确认发送
- **THEN** SLA 平均首响按 30 分钟计入，超时数按阈值判定

#### Scenario: 演示工单不污染真实统计
- **WHEN** 列表含 is_demo 种子工单
- **THEN** 真实 SLA 仅统计非演示工单，演示口径单独给出

### Requirement: 发送闭环与渠道适配器
系统 SHALL 提供 ChannelAdapter 抽象（send(ticket) -> result）；默认
实现为复制工作流：待发送工单 SHALL 可获取一键复制回复文本，商家在
平台后台发送后 SHALL 可回填确认（记录 sent_at、发送人、渠道），工单
转 sent 并写入 first_response_at；已发送工单 SHALL 可标记 resolved
并写入 resolved_at；每次状态流转 SHALL 追加 status_history。

#### Scenario: 复制发送全链路
- **WHEN** 待发送工单获取复制文本并回填发送确认
- **THEN** 工单转 sent，sent_at/发送人/first_response_at 均落库

#### Scenario: 未批准不可发送
- **WHEN** 对 pending_approval 工单请求复制文本或确认发送
- **THEN** 返回冲突错误，不产生发送记录

### Requirement: 批量导入工单
系统 SHALL 支持批量粘贴导入买家消息（多行文本或 CSV，订单号可选），
逐条分类生成草稿进入待审批队列，并返回导入报告（成功条数、失败行
及原因）；单条失败 MUST NOT 阻断整批导入。

#### Scenario: 多行文本导入
- **WHEN** 粘贴 3 行买家消息导入
- **THEN** 生成 3 张 pending_approval 工单并返回各自类别

#### Scenario: CSV 含坏行
- **WHEN** CSV 中一行缺失消息内容
- **THEN** 该行计入失败报告并给出原因，其余行正常导入

### Requirement: 草稿生成与护栏
回复草稿 SHALL 优先由可用 LLM 执行器生成并经内容护栏校验（超政策
承诺/敏感词/编造订单号触发降级）；LLM 不可用或输出不合规时 SHALL
降级模板草稿并标注草稿来源（draft_source），不阻塞工单创建。

#### Scenario: LLM 草稿被护栏拦截
- **WHEN** LLM 草稿含超政策承诺
- **THEN** 草稿降级为模板文本且 guardrail_tripped 为真

#### Scenario: 无 LLM 时模板兜底
- **WHEN** 未配置任何 LLM 执行器创建工单
- **THEN** 草稿为模板文本且 draft_source 标注 template

### Requirement: 政策库与版本追溯
系统 SHALL 将客服政策落库为可编辑条目（id、分类、标题、文本、
版本号、更新人、更新时间），管理端 SHALL 可新增、修改、停用
（删除）政策；每次修改 SHALL 递增版本号并写入版本历史
（版本、文本、修改人、时间、变更说明）；政策写接口 SHALL
仅 admin 可调用，operator 调用 SHALL 返回 403。工单创建时
草稿 SHALL 按当前政策版本渲染，工单 SHALL 记录所引政策的
版本（policy_version 与逐条 policy_refs），政策后续变更
MUST NOT 改写已创建工单的版本记录。

#### Scenario: 修改政策后新工单引用新版本
- **WHEN** admin 修改退货政策文本后新建退货工单
- **THEN** 新工单 policy_version 为递增后的版本，草稿含新政策文本

#### Scenario: operator 不能改政策
- **WHEN** operator 调用政策新增或修改接口
- **THEN** 返回 403 且政策库不变

#### Scenario: 版本历史可查
- **WHEN** 查询某政策的版本历史
- **THEN** 返回各版本文本、修改人与时间，含种子 v1

### Requirement: 相似工单复用推荐
系统 SHALL 以字符 ngram TF-IDF 余弦相似度检索历史已批准或
已发送工单的回复，相似度达到阈值（默认 0.35）时 SHALL 给出
复用推荐，推荐 SHALL 引用原工单 id、相似度与原回复文本；
低于阈值 MUST NOT 给出推荐。运营 SHALL 可一键采用推荐回复
为当前待审批工单草稿，采用 SHALL 经内容护栏并记录复用来源。

#### Scenario: 相似问题给出复用推荐
- **WHEN** 新工单与某已发送工单文本高度相似
- **THEN** 推荐列表含该工单 id 与 ≥ 阈值的相似度及其回复

#### Scenario: 无相似历史不推荐
- **WHEN** 历史回复与当前工单相似度均低于阈值
- **THEN** 推荐列表为空并给出最高相似度供参考

### Requirement: 批量审批
系统 SHALL 提供批量批准/驳回接口，对工单 id 列表逐个执行
现有状态机流转并返回逐个结果（成功状态或失败原因）；单条
冲突（如已批准）MUST NOT 阻断其余工单；审批人 SHALL 绑定
登录态。

#### Scenario: 批量批准混合结果
- **WHEN** 批量批准包含一张已批准工单与两张待审批工单
- **THEN** 两张转 pending_send，一张返回冲突，汇总计数正确

### Requirement: SLA 超时升级
系统 SHALL 可扫描 pending（待审批/待发送）且等待时长超过
首响阈值的工单，为每张生成升级事件并在工单上标记升级级别
与时间；升级 SHALL 尝试经已配置连接器 notify 推送，未配置
连接器时事件 SHALL 如实记录 needs_config；同一工单同一
升级级别 MUST NOT 重复生成事件；已发送/已解决/已驳回工单
MUST NOT 被升级。

#### Scenario: 超时工单生成升级事件
- **WHEN** 待审批工单等待超过阈值后执行升级扫描
- **THEN** 生成升级事件，工单带升级标记，事件含连接器推送结果

#### Scenario: 重复扫描不重复升级
- **WHEN** 对同一超时工单再次执行扫描
- **THEN** 不产生新的同级升级事件

### Requirement: 分类回填统计
运营 SHALL 可人工改类或确认工单分类；系统 SHALL 记录
original（系统预测）→ corrected（人工结论）回填，改类后
工单分类与政策引用 SHALL 更新；统计接口 SHALL 按每张工单
最新一次回填输出分类准确率、回填总数与混淆对
（original→corrected 计数）。

#### Scenario: 改类后统计更新
- **WHEN** 把一张 order_status 工单改类为 complaint
- **THEN** 统计中混淆对出现 order_status→complaint，准确率相应下降

#### Scenario: 确认分类计入准确
- **WHEN** 运营确认某工单分类无误
- **THEN** 该工单计入已复核且计为预测正确

### Requirement: 买家画像聚合

系统 SHALL 提供 GET /api/support/deep/tickets/{id}/buyer-profile：
经工单关联订单解析买家，聚合该买家历史订单数与金额、最近订单、
最近咨询（同买家/同订单其他工单）、风险标注（退款中订单、投诉
工单、超时未处理等确定性规则）与买家等级（新客/复购客户/高价值
客户，按订单数与金额确定性分档并标注口径）。无法识别买家（工单
未关联订单且无联系人）SHALL 明示 identified=false 与缺失原因，
MUST NOT 编造买家数据。演示工单默认不计入画像统计并明示排除数。

#### Scenario: 已识别买家画像
- **WHEN** 打开一张关联了订单的工单的买家画像
- **THEN** 返回该买家历史订单数、累计金额、最近咨询与风险标注

#### Scenario: 未识别买家如实明示
- **WHEN** 打开一张未关联订单的工单的买家画像
- **THEN** 返回 identified=false 并说明缺失原因，不编造订单数据

### Requirement: 会话时间线与发送回流

系统 SHALL 提供 GET /api/support/deep/tickets/{id}/timeline：按时间
顺序返回工单事件流（创建、分类、审批、发送回执含渠道与发送人、
解决、升级、复用采用、改类回填）与客户后续回复（同订单/同买家
在发送之后新建的工单消息以「客户回复」事件回流）。客服处理页 SHALL
以该时间线呈现发送后回执与客户回复闭环。

#### Scenario: 发送回执进时间线
- **WHEN** 工单批准并确认发送后查询时间线
- **THEN** 时间线含发送回执事件（时间、发送人、渠道）

#### Scenario: 客户回复回流
- **WHEN** 已发送工单的同一订单之后新建了一张工单
- **THEN** 原工单时间线出现「客户回复」事件引用新工单消息

### Requirement: 客服三栏工作台计数条

客服深化总览 SHALL 返回计数条字段：待批准数、超时数、已发送数
（真实工单口径，演示工单单独计数并标注「示例工单（演示数据）」），
供客服页左栏队列计数条使用，替代 KPI 卡墙。运营端文案 MUST NOT
出现「种子工单」等内部语言。

#### Scenario: 计数条口径
- **WHEN** 查询客服深化总览
- **THEN** 返回待批准/超时/已发送计数，演示工单不计入真实计数
