# Change: CommercePilot MVP — 多 Agent 电商运营团队

## Why

中小电商卖家与跨境卖家每天被三件事淹没：盯热点与品牌动向、做选品决策、
处理查单/退货/改地址类客服工单。现有工具要么是单点爬虫，要么是单 Agent
聊天机器人，没有一个系统把「抓数据 → 析热点 → 看品牌 → 选品算账 → 客服
分流 → 出报告」串成带证据、可审批、可回放的团队协作。

CommercePilot 用 Supervisor + 6 个专家 Agent 的团队形态解决它：用户一句话
交代目标（如「帮我看看宠物用品在跨境和国内哪个更值得做」），总控拆解调度，
每个专家产出带证据引用的结论，高风险动作（客服发送、选品下单建议）经人工
审批门。它同时是求职旗舰演示：多 Agent 编排、数据工程分级、审批审计、
动态可视化都在一个项目里可验证。

「真的好用」测试：受益人是月订单几百到几千单的中小/跨境卖家（选品省调研
时间、客服省人力、热点不错过）与面试官（看编排与数据层设计）。演示数据
全程明示 `is_demo=true`，真实公开源真请求验证后才标「已接入」。

## What Changes

- 新增 Agent Team：Supervisor 总控 + Scout 数据抓取 + Trend 热点分析 +
  Brand 品牌分析 + Selector 选品分析 + Support 客服 + Reporter 报告，
  LangGraph Supervisor 模式编排（typed state、checkpoint、interrupt 审批语义）
- 新增数据层分级：A 层公开免登录真请求、B 层用户授权适配器（MediaCrawler /
  Spider_XHS / MarketSpider，默认关，只做导入兼容）、MCP 数据源骨架
  （cn-ecommerce-search / Sorftime / ZooData，默认关）、C 层 CSV/JSON 导入
- 新增热点分析：跨源聚类、热度速度（vs 7 日基线）、佐证评分、证据链
- 新增品牌分析：声量份额 SOV、情感分布、竞品矩阵、品牌-热点关联
- 新增选品分析：跨境/国内双市场五维评分（需求/竞争/毛利/趋势/风险，权重
  可调）、利润测算（货源+运费+平台费+广告+退货损耗→毛利率/回本单量）、
  Go/No-Go 结论
- 新增客服模块：五类工单分流、政策知识库引用、回复草稿、人工审批后发送
  （MVP 发送=标记已批准并记录，不接真实渠道）、SLA 统计
- 新增动态前端：Agent 节点图运行动画、KPI 滚动、热点排行、趋势折线、
  SOV 环图、选品雷达图、利润滑杆实时算、客服审批台、数据源矩阵
- 默认无密钥确定性模式（规则引擎，不编造 LLM 输出）；可选 BYOK
  （DeepSeek/Ollama 环境变量），未配置时 UI 明示「规则引擎模式」

## Impact

- Affected specs: agent-team, data-ingestion, hotspot-analysis,
  brand-analysis, product-selection, customer-service, dashboard-ui（均新增）
- Affected code: backend/（FastAPI + LangGraph）、frontend/（Vite+React+TS）、
  docs/、.github/workflows/
- 开发流程：OpenSpec 规格先行，validate --strict 通过后实现，任务勾选只认
  代码+测试证据，完成后归档
