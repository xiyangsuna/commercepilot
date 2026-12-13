# Design: v0.2 深度分析架构

## 定位

CommercePilot 是多 Agent 分析系统：用户给分析问题，团队产出可审计的
置信结论。前端是观察窗口（分析现场），不是产品本体。所有「平台式」
页面（选品实验室、客服台、数据源）降为分析的取证与执行面。

## 深度分析图（LangGraph 外层）

```
plan（Supervisor 产调查计划）
  → gather（Scout 按计划取证：Shopme/热点源/知识库）
  → analyze_trend / analyze_brand / analyze_selector（并行专家）
  → critic（质疑：证据不足/口径不一致/幸存者偏差/价格带误读）
  → [证据不足且轮次<2] → gather 补查
  → synthesize（Reporter：结论+置信度+证据链+反方+敏感度+下一步）
```

- 调查计划结构：子问题列表、每子问题所需证据类型与来源、证据标准
  （如「价格带需 ≥20 个真实商品样本」）、停止条件。
- 证据条目统一结构：{id, kind(product/price/hotspot/playbook/review),
  title, value, source, platform, url, fetched_at, is_demo}。分析结论
  的每条断言引用证据 id 列表；护栏校验引用存在性，无引用断言拦截
  并降级为「推测（无证据）」标注。
- Critic 输出结构化质疑：{target_claim, issue_type, severity, detail,
  suggested_evidence}。Supervisor 据质疑决定补查（生成新取证任务）或
  在报告中列为反方证据/局限。迭代上限 2 轮，轨迹中明示轮次。
- 置信度计算（规则，确定性）：证据量、来源多样性、真实数据占比、
  Critic 未决质疑数、样本量达标率加权 → 0-1 分并分档（高/中/低），
  报告给出构成明细，禁止 LLM 自报置信度。
- 敏感度分析：利润模型对售价、广告费率、退货率三变量做区间扫描
  （纯 Python），输出盈亏平衡点与敏感区间图数据。
- 推理轨迹：每节点写入 trace_events（plan/tool_call/judgment/
  critic_challenge/response/decision），前端时间线实时呈现（轮询）。

## 分析深化（规则引擎也要真分析）

- 竞品拆解：Shopme 搜索结果集上算价格带分布（分位/直方）、头部
  卖家集中度（Top3 份额）、卖点词频（标题分词统计）；商品详情/评价
  可得时做 VOC 痛点聚类（关键词聚类+频次），不可得时字段标
  `unavailable` 并在报告明示。
- 趋势判断：速度（vs 基线）+ 佐证源数 + 生命周期阶段推断
  （萌芽/上升/高峰/衰退，依据速度变化率与源扩散，给出依据文本）。
- 风险分析：价格战信号（价格带下沿占比与低价密度）、季节性
  （类目词季节标记）、合规提示（知识库 playbook 引用）、退货风险
  （类目经验值标注为估计）。
- 机会评分解释：五维每项给分项证据（样本量、价格带、趋势分位等）
  与一句话理由，UI 可展开。

## 真实数据

- Shopme：审查其客户端源码后实现直连 HTTPS 客户端（协议以审查
  结论为准，见 docs/shopme-review.md）。2026-12-13 实测其商品接口
  已需官方 API Key（401，仅淘宝/天猫/小红书），故客户端按
  needs_key 模式落地（SHOPME_API_KEY 注入，header 名可配置）。
  商品数据经 DomesticPriceProvider 接口抽象，替代免登录公开路线
  以 docs/v02-domestic-price-probe.md 真验证结论接入。缓存表
  product_cache（keyword+platform 键，TTL 6h）；限流：串行+间隔+
  429 退避；失败回退演示并标 `fallback_demo=true` 与 data_status。
- Sorftime：MCP JSON-RPC 客户端骨架（initialize/tools/list/tools/call），
  健康检查产出 needs_key/unreachable/ok；SORFTIME_KEY 配置后启用
  数据工具。v0.2 不以跨境深度数据为完成条件，跨境结论明示覆盖有限。
- 公开源：逐个真验证后接入，registry 记录每源 TTL（热点 10min、
  RSS 60min 等）与最近成功时间/条数；refresh 按 TTL 判断是否真请求。

## Pipeline 决策链

Pipeline 图与分析图共用取证与证据层。阶段：选品分析（复用深度分析
子图产出选品报告）→ 货源确认（1688 真实报价）→ 利润复核（敏感度）
→ Listing 策略（Listing Agent 生成标题/卖点/详情结构/英文版，护栏
拦夸大与侵权词）→ 开店可行性（Launch Agent 平台对比与推荐、SKU
计划、定价策略、上架检查表、客服话术初始化、30 天日历）。
三审批门：选品 Go、Listing 定稿、开店计划。产物 artifacts 落库，
导出 Markdown 开店包。开店注册不代办，UI 明示。

## 知识库（Agent 经验记忆）

playbooks 表：{scene, title, steps, source_url, source_type, market,
evidence, origin(fetched/curated/imported)}。摄入：定时/手动从已验证
来源抽取（规则式：标题+要点抽取+关键词打标）；用户粘贴 URL/文本
导入抽取。检索：按 scene+market+关键词匹配，分析节点把命中 playbook
作为证据条目（kind=playbook）引用。种子 ≥20 条带真实出处。

## 前端

- React.lazy 按页签分包（总览/分析现场/决策链/选品/品牌/热点/客服/
  知识库/数据源/运行记录），Recharts 独立 chunk；报告优化前后体积。
- 分析现场：问题输入 → 调查计划卡 → 轨迹时间线（节点点亮+事件流）
  → 专家结论卡 → Critic 质疑卡 → 报告区（置信度仪表、证据链可展开
  外链、反方证据、敏感度图、下一步清单）。静态演示模式内置一条
  完整分析轨迹样本并标注演示。
- provenance 徽章：真实（绿）/演示（灰）/回退演示（橙）全站统一。

## 风险与取舍

- Shopme 为第三方免费服务，稳定性与口径（1688 工厂价）须在 UI 与
  报告中标注；缓存降低依赖。
- 无 LLM key 时叙事为模板拼接，但所有数字、证据、质疑均由规则与
  真实数据产生，不伪装 LLM 推理。
- 深度分析耗时：取证串行限流可能慢，轨迹实时呈现进度，前端不阻塞。
