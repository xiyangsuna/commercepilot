# deep2-taskcenter 实测证据摘要（临时 DB，run_evidence.py 可复现）

## 1. 新任务
- 路由规则：选品关键词→selection（rule_keyword）；客服关键词→support；CSV 附件→office（rule_attachment）；模板→content；无命中兜底→office（confidence=low）；无 LLM key 时 llm_used=false 明示。
- 办公全链路：status=completed，approval=pending，verdict=draft_ready，loop=loop-cb5991e18de6，证据 4 条；批准后 approval=approved。
- 附件：sales.csv 2 行，金额合计 2985.0，sha256 落受控目录；stock.xlsx 经 openpyxl 解析 1 行。
- 选品任务：status=completed，verdict=insufficient_evidence（临时 DB 无真实带价样本，循环如实拒绝结论并进待批准）；客服任务：ticket=TKT-d6f560f1，verdict=draft_ready。

## 2. 专家套件
- 预置 5 套；停用数据分析套件后显式提交返回 422（套件「数据分析套件」已停用，无法承接新任务；请先启用或改选其他套件）；自定义套件 suite-f30ad58f 建成且任务 status=completed。

## 3. 技能
- 同源技能 4 个；selection-scoring 试运行 3/3 通过（pass_rate=1.0）；导入 weekly-digest 审查 valid=True，批准后 status=approved。

## 4. 连接器目录
- IM 状态：[('dingtalk', 'needs_config', 'real'), ('feishu', 'needs_config', 'real'), ('wecom', 'needs_config', 'real'), ('generic_webhook', 'needs_config', 'real'), ('slack', 'adapter_pending', 'mock'), ('telegram', 'adapter_pending', 'mock'), ('mock', 'connected', 'mock')]；数据源 32 个。测试：dingtalk=needs_config（如实 needs_config），mock ok=True，slack=adapter_pending。

## 5. 定时任务
- 创建：sync registered=True，job=taskcenter-sched-417aea5698，next=2026-12-14T02:08:02.395840+00:00。
- 真实触发：run_count=1，last_status=success，success=1；回放 rounds=3（回放数据来自 LoopEngine trace（与运行回放页同源））。

## 6. IM 频道
- mock 全链路：accepted=True，task=completed，adapter=mock，回推 kind=approval_card status=sent_mock；卡片批准 accepted=True，final_approval=approved。
- 越权：accepted=False，reason=权限拒绝：非所有者且不在授权成员名单（已审计），审计条数=1。

## 借用清单（铁律核查，2026-12-14）
- APScheduler（MIT）：已集成于 foundation，Q 线复用其 BackgroundScheduler+SQLAlchemyJobStore 与 Interval/Cron Trigger 注册定时任务。
- Plombery（MIT，lucafaggianelli/plombery）：调度可视化已核查——管理代码定义 pipeline、自带独立 UI/DB，无法表达 NL 任务↔套件↔待批准绑定，不嵌入，只借交互形态；ScheduleManager-UI（Flask 专用/长期未更新）、z4j（需独立服务端）、Flower（BSD-3，仅 Celery）均不适用。结论：无成熟项目覆盖本场景，自研薄 UI 架在 APScheduler 之上。
- IM：复用既有 Connector 框架（钉钉/飞书/企业微信/通用 Webhook，卡片+回调）；入站归一化对齐 octop-gateway（MIT，TencentCloud，PyPI 1.0.4）InboundMessage 形态，推荐 M 线以其或官方 SDK（slack-sdk MIT、lark-oapi MIT、python-telegram-bot LGPL-3.0、dingtalk-stream）扩 Slack/Telegram；AstrBot（AGPL-3.0 整平台）、fusion-channel（v0.1.7 早期）不采用。频道绑定/权限门禁/事件路由为业务薄层，无现成项目覆盖。
- 套件/循环：LangGraph（MIT）已集成作骨架，LoopEngine 既有；Dify/Coze Studio 整平台不可嵌入，CrewAI/AutoGen 替换运行时与定版冲突。套件为配置包薄层。
- 技能：同源 skills_registry + run_skill_eval 复用；Dify/Coze 插件市场平台绑定不可嵌入。Q 线只加启停叠加与导入审查。
- 附件解析：CSV 标准库、XLSX openpyxl（环境已有 3.1.5）。
- 连接器目录：聚合既有 connectors/sources 注册表；通用通知扩平台候选 Apprise（BSD-2）留 M 线评估。
