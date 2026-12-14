# Change: 第二轮深度优化 Q 线 — 千问办公式任务中心（新任务/专家套件/技能/连接器/定时任务/IM 频道）

## Why

千问办公把「新任务、专家套件、技能、连接器、定时任务、IM 频道」做成办公 Agent 的统一入口：用户一句话交代任务，系统自动路由到合适的专家组合执行，产出待批准；定时任务与 IM 群聊成为任务的另两个入口。CommercePilot 已有 LoopEngine 自主循环、Skill 注册表、MCP 工具注册表、APScheduler 落库调度、连接器框架（钉钉/飞书/企业微信/通用 Webhook）与待批准集合，但缺少这一统一任务层：商家仍需到各业务域页面分别发起分析，专家组合、技能启停、定时与 IM 下任务均无运营端入口。本变更在运营端「Agent 团队中心/办公」区域新增任务中心六页，把上述底座收敛为一句话任务入口，数字与状态全部来自站内真实运行。

## What Changes

- 新任务：统一任务入口（一句话→规则分类优先路由到专家套件→LoopEngine 循环执行→产出待批准），支持附件（表格/文档/图片，存服务端受控目录并做摘要取证）与预置任务模板（选品调查、竞品分析、周报生成、客服批量处理、热点简报、数据核对）；有 LLM 时可辅助分类并在路由结果中明示 route_source 与 llm_used。
- 专家套件：预置五套（电商选品、内容运营、客服、数据分析、办公），每套含 Agent 组合+技能+工具权限+默认模型路由+循环类型，可一键启用/停用；可自定义套件（增删 Agent 与技能、改工具与模型路由）。
- 技能：技能市场式管理——已装技能列表（同源 skills_registry）、版本、启停（状态叠加层，不改注册表核心）、样例试运行（复用技能自带评估用例确定性执行）、从文件导入审查（manifest 校验→待审查→批准/驳回，批准后进入可用技能列表并标注来源）。
- 连接器目录：IM 平台连接器与数据源连接器统一目录（状态、配置入口、连接测试），运营端只读状态并跳转管理后台配置（配置不在运营端修改）。
- 定时任务：可视化管理（新建：任务内容+周期每天/每周/间隔+执行套件+结果推送渠道；列表含上次/下次运行、成功失败计数、启停），底层复用 APScheduler 落库调度器注册 job，运行记录可经 loop trace 回放。
- IM 频道：频道层（入站回调→事件总线→站内任务事件→执行→结果经连接器推送接口回推原会话），支持群内 @机器人 触发与审批卡片（平台不支持卡片审批时降级链接跳转并明示）；频道绑定管理（群/频道↔套件与授权成员），仅所有者/授权成员可下任务，越权拒绝并审计；M 线适配器未就绪平台用 mock 适配器验证全链路并明示 adapter=mock。
- 集成口径：办公能力平面=能力包作为 Agent 团队技能集挂在循环引擎上（套件决定工具集与循环类型）；连接器平面=统一 Connector 框架+事件总线（站内事件→路由规则→平台推送；入站回调→事件总线→站内状态机）。

## 借用决策（铁律：有现成实现直接集成，自研只写薄适配；核查日期 2026-12-14）

- 调度引擎：APScheduler（MIT，已在 foundation 集成，SQLAlchemyJobStore 落库）——Q 线直接复用其 BackgroundScheduler 与 Interval/Cron Trigger 注册定时任务，不自研调度。
- 调度可视化：Plombery（MIT，lucafaggianelli/plombery，FastAPI+React+APScheduler，约 645 stars）已核查——其管理对象是代码定义的 Python pipeline，自带独立 UI/DB/进程，无法表达「用户自然语言任务↔专家套件↔待批准↔推送渠道」绑定，嵌入会形成第二套调度运行时，故不嵌入、只借其交互形态（上次/下次运行、手动运行、运行记录检视）；ScheduleManager-UI 为 Flask 专用且长期未更新，z4j 需独立服务端，Flower（BSD-3）仅适用 Celery（本项目无 Celery broker），均不适用。结论：无成熟项目覆盖本场景，自研薄 UI 层架在 APScheduler jobstore 之上。
- IM 频道：复用仓库既有 Connector 框架（钉钉/飞书/企业微信/通用 Webhook，含审批卡片与回调验签）作为推送/卡片适配层，Q 线只写频道绑定、权限门禁与事件路由薄层；入站归一化模型对齐 octop-gateway（MIT，TencentCloud，PyPI 1.0.4，Python 3.12+，10 平台统一 InboundMessage）——推荐 M 线以其或官方 SDK（slack-sdk MIT、lark-oapi MIT、python-telegram-bot LGPL-3.0、dingtalk-stream）扩 Slack/Telegram 等平台，Q 线预留适配器接缝；AstrBot（AGPL-3.0，整平台）与 fusion-channel（v0.1.7 早期）不采用。
- 专家套件与循环执行：LangGraph（MIT）已集成作编排骨架，LoopEngine 为既有推理引擎；套件是架在其上的配置包（Agent 组合+技能+工具权限+模型路由），Dify/Coze Studio 为整平台不可嵌入、CrewAI/AutoGen 替换运行时与架构定版冲突——无成熟项目覆盖「既有花名册+技能注册表+循环类型」上的套件配置层，自研薄配置层。
- 技能管理：同源复用既有 skills_registry（manifest+自带评估用例）与 run_skill_eval 试运行；Dify/Coze 插件市场为平台绑定不可嵌入。Q 线只加启停叠加状态与导入审查薄层，不改注册表核心。
- 连接器目录：聚合既有 connectors 注册表与 sources 注册表状态，薄聚合层；通用通知扩平台候选 Apprise（BSD-2）留待 M 线评估，不与既有连接器框架重复建设。
- 附件解析：CSV 用标准库、XLSX 用 openpyxl（已在环境中），不自研解析器。

## Impact

- Affected specs: task-center（新）
- Affected code: backend/app/services/task_center.py（新）、backend/app/task_center_router.py（新，注册到 main.py 由协调者合并）、backend/tests/test_task_center_*.py（新）、frontend/src/components/taskcenter/（新六页，导航接入由协调者合并）、docs/screenshots/v13-q-*.png、backend/evidence/deep2-taskcenter/
- 约束：试用后端 8000 不重启；IM 下任务仅所有者/授权成员，越权拒绝并审计；附件只存服务端受控目录；零异常外抛；数字只写实测；不推送 GitHub；禁止改 main.py、LoopEngine、skills_registry.py 核心、其他业务模块、README。
