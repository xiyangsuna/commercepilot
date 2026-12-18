# Tasks: 步骤降级执行与穷尽自动手段

勾选只认代码+测试证据。

## 1. 步骤降级与预算

- [x] 1.1 步状态 degraded 语义（supervisor 步聚合+事件契约），skipped 收敛为约束禁止步
- [x] 1.2 假设区间利润测算（价格带/盈亏平衡反推，假设逐项标注，产物结构）
- [x] 1.3 预算预留：修复+路线子预算 ≤60%，预算将尽保结论步
- [x] 1.4 穷尽 9 项手段逐项核验+留痕（缺口清单已尝试路线完整性测试）

## 2. 数据面配套

- [x] 2.1 GDELT 新源接入（节流+缓存+落库三字段+注册表+真实请求验证）— sources/gdelt.py（5s 节流+30min 缓存+429 退避）、注册表 gdelt-news、热点刷新落证据池；2026-12-17 真请求实测：共享出口多次 429 后 200 成功 25 条（延迟 26450.8ms），落库三字段齐全，注册表 connected；test_gdelt_source 10 项
- [x] 2.2 Crawl4AI 链式代理 systemd 服务化（unit 副本入 hidden_files）— crawl4ai-chain-proxy.service 已安装 enable --now，curl 经代理 200、重启后自愈 active，Crawl4AI 真抽取探活 connected（books.toscrape 20 条）
- [x] 2.3 守望 cron 自愈清单纳入链式代理服务（更新 cron 任务文件）— commercepilot-trial-url-watch 第 0 步服务列表/复制/enable/代理可达验证已纳入 crawl4ai-chain-proxy（cron.update 落地并回读确认）
- [x] 2.4 抽取路线 outcome 真实性测试（验证码墙→extraction_failed）— agent_routes 检出墙类 reason_code 且无带价条目记 extraction_failed 不入账，专项测试 6 项（test_agent_routes）

## 3. 测试与验收

- [x] 3.1 降级执行专项测试（区间测算/预算预留/步状态）
- [x] 3.2 24 任务复跑：skipped 仅约束步，降级产物齐备（集成验收 2026-12-18：skipped 仅 S3/H1/H4 的 go/no-go 决策跳过物料步，其余证据缺项步全部 degraded 执行并产出降级产物；证据 backend/evidence/evidence-gap/post-fix/）
- [x] 3.3 真实 PG 全量测试 0 failed；OpenSpec 严格校验（PG 15434 分片全量：1767 passed / 17 skipped；6 项非回归红灯——test_model_providers 5 项为既有 PG 自死锁（bump_config_version 双连接 CREATE TABLE 竞态，SQLite 25/25 绿、本线未触该文件），test_tool_smoke 1 项为天气上游 429 限流；OpenSpec strict 3/3 通过；集成验收已修复两类红灯：bump_config_version 单连接复用+DDL 先行 commit（test_model_providers 25/25 绿）、429/上游瞬时故障归 network 分级（test_tool_smoke 13/13 绿））
