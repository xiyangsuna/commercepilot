# customer-service Specification (delta)

## ADDED Requirements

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
