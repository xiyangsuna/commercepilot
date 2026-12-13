# business-review Specification

## Purpose

经营复盘与热点商家化：销售数据导入、选品结论事后验证（outcome
回填与命中率）、品类毛利排行与客服周报、watchlist 驱动的热点
日报过滤与可靠推送，补齐单商家「结论→上架→销售→复盘」闭环。

## ADDED Requirements

### Requirement: 销售 CSV 导入与列名映射

系统 SHALL 支持商家订单/销售 CSV 导入，内置淘宝与拼多多商家后台
常见导出列名的映射配置（日期、商品名称、品类、销量、金额、退款
金额、成本可选），并允许调用方传入自定义列名映射覆盖；导入结果
SHALL 落库 sales_records 并返回导入报告（总行数、成功、去重跳过、
失败行及原因）。金额与数量字段 SHALL 做数值清洗（货币符号、千分
位、空值），无法解析的行 SHALL 计入失败并给出原因，不静默丢弃。

#### Scenario: 淘宝导出列名导入
- **WHEN** 导入含「订单创建时间/宝贝标题/购买数量/实付金额」列的 CSV
- **THEN** 行被映射为 sales_records（日期/商品/销量/金额）并返回成功计数

#### Scenario: 自定义映射覆盖
- **WHEN** 导入时传入自定义映射 {"product": "SKU名称"}
- **THEN** 商品字段取「SKU名称」列，内置别名不再抢占该字段

#### Scenario: 坏行报告
- **WHEN** CSV 中某行金额不可解析
- **THEN** 该行计入失败清单并标注行号与原因，其余行正常导入

### Requirement: 导入去重

系统 SHALL 以内容哈希（日期+商品+销量+金额+退款+订单号如有）对
sales_records 去重：重复导入同一文件或重叠区间数据时，已存在记录
SHALL 跳过并计入报告的去重计数，不产生重复行。

#### Scenario: 重复导入同一文件
- **WHEN** 同一 CSV 连续导入两次
- **THEN** 第二次报告成功数为 0、去重跳过数等于文件行数，库内行数不变

### Requirement: 结论 outcome 回填

系统 SHALL 允许为已沉淀的选品案例回填事后结果：是否上架、上架
日期、关联商品名、实际销量、实际毛利、备注；回填 SHALL 持久化
并可查询，未回填案例的 outcome SHALL 为空（语义：尚无结果）；
回填时若给出关联商品，系统 SHALL 附带该商品在 sales_records
中的汇总销量与金额供核对。

#### Scenario: 回填上架结果
- **WHEN** 对 go 结论案例回填 listed=true、实际毛利 3200
- **THEN** 案例 outcome 落库，复盘命中率统计纳入该案例

#### Scenario: 回填不存在的案例
- **WHEN** 对不存在的 case_id 回填
- **THEN** 返回 not_found 错误，不产生孤儿数据

### Requirement: 复盘报表

系统 SHALL 提供复盘报表：选品结论命中率（verdict=go 且已回填
outcome 的案例中，实际毛利为正的比例，并给出样本量；无样本时
明示样本不足而非编造数字）、品类毛利排行（按品类聚合销量、
金额、退款率与毛利，毛利在有成本数据时按金额-成本-退款计算，
无成本时标注毛利不可算）、客服周报（近 7 天工单总量、分类
分布、平均首次响应分钟、超时数）。

#### Scenario: 命中率计算
- **WHEN** 4 个 go 案例已回填，其中 3 个实际毛利为正
- **THEN** 命中率为 0.75 且样本量为 4

#### Scenario: 无回填样本
- **WHEN** 尚无任何案例回填 outcome
- **THEN** 命中率返回 null 并标注样本不足，不返回 0 冒充结论

### Requirement: watchlist 配置

系统 SHALL 提供商家 watchlist 配置：关注类目、关键词、竞品词
三类条目的增删查，条目去重（同类型同词不重复），配置持久化
并供热点日报过滤使用。

#### Scenario: 添加关注词
- **WHEN** 添加关键词「车载香氛」与竞品词「某某香氛」
- **THEN** watchlist 查询返回两条并区分类型

### Requirement: 热点日报商家化过滤

热点日报 SHALL 按 watchlist 相关性过滤排序：命中类目/关键词/
竞品词的条目 SHALL 排在未命中条目之前并标注命中词与命中类型，
命中条目内部按相关性与热度排序；未命中条目 SHALL 降权保留而非
丢弃。每条日报条目 SHALL 附带一键选品分析参数（关键词与市场），
供前端直接发起分析。watchlist 为空时 SHALL 退回全网热度排序并
标注未配置 watchlist。

#### Scenario: 命中条目优先
- **WHEN** watchlist 含「宠物」且热点含宠物相关与无关条目
- **THEN** 宠物条目排在无关条目之前并标注命中词「宠物」

#### Scenario: 一键分析参数
- **WHEN** 生成商家化日报
- **THEN** 每条含 analysis_params（keyword 与 market 字段）

### Requirement: 推送重试与状态可见

热点日报推送 SHALL 在失败时指数退避重试至多 3 次（1s/2s/4s）；
每次推送的最终结果（成功/失败、尝试次数、时间、错误摘要）SHALL
持久化并可经状态接口查询；重试耗尽仍失败时状态 SHALL 明示
failed，不静默吞掉。

#### Scenario: 推送两次失败后成功
- **WHEN** 推送通道前两次抛错、第三次成功
- **THEN** 推送结果为 success 且尝试次数为 3，状态接口可见

#### Scenario: 推送持续失败
- **WHEN** 推送通道三次均失败
- **THEN** 状态为 failed 并记录最后错误，日报任务日志可见失败

### Requirement: 热点聚合源借用整服务

系统 SHALL 以独立整服务方式借用成熟热点聚合项目，不并入其代码：
RSSHub（AGPL，独立服务 HTTP 调用）作为路由接入，默认自托管
（docker-compose 内置 rsshub 服务），亦可配置公共实例；TrendRadar
（GPL，独立部署）作为可选聚合源接入数据源注册表，未部署时状态
为 needs_config 且现有公开源照常工作；抖音数据可选
Evil0ctal/Douyin_TikTok_Download_API 整服务（Apache-2.0），
默认关并标注公开数据采集的平台条款灰区。Spider_XHS 无开源
许可证，SHALL 仅作可选外部工具的导入兼容，不并入代码，并在
文档与注册表中标注授权风险。所有聚合源的条目 SHALL 先汇入
统一证据池去重聚合，再统一做 watchlist 过滤排序。

#### Scenario: RSSHub 自托管接入
- **WHEN** compose 启动 rsshub 服务且后端配置 RSSHUB_BASE_URL
- **THEN** 微博热搜/知乎热榜/36氪热榜等路由条目进入证据池，
  注册表状态为 connected

#### Scenario: TrendRadar 未部署
- **WHEN** 未配置 TRENDRADAR_FEED_URL
- **THEN** 注册表显示 needs_config，现有公开源刷新与日报照常

#### Scenario: 聚合后统一过滤
- **WHEN** 同一话题同时来自 RSSHub 与直连源
- **THEN** 聚合去重后只保留一条（合并来源标注），watchlist
  过滤在聚合结果上统一执行
