# 工具健康体系：盘点、活体冒烟、错误回喂与健康面板方案

> 背景：用户指令（2026-12-17 18:46）「工具保证测试是正常的」+ 18:47
> 「整个思考链条等等，从任务执行到结束要可以丝滑的结束」。
> 本文档为 C 线交付：工具盘点、冒烟套件与 CI 契约、失败修复记录、
> 工具错误回喂差距（含思考链呈现专节，作为 D 线 Codex 对标输入）、
> 管理端工具健康面板方案。实现：`backend/app/tool_health.py`、
> `backend/scripts/tool_smoke.py`、`backend/tests/test_tool_smoke.py`。

## 1. 工具盘点（50 个可执行工具）

注册面由三层构成（`build_robust_specs()` 40 + 动态注册 10）：

| 层 | 工具 | 数 | 数据源/配置依赖 |
|---|---|---|---|
| 本地静态（agents/tools_registry） | search_hotspots、get_brand、list_brands、calc_profit、triage_ticket、analyze_selection、list_data_sources、sorftime_call | 8 | 站内服务；sorftime_call 需 SORFTIME_KEY；analyze_selection 走选品数据源链 |
| 办公（services/office_registry 运行时合并） | office_generate_report、office_qa、office_extract_minutes、office_analyze_sheet、office_data_snapshot | 5 | 站内数据，无外部配置 |
| 连接器（connectors/mcp_tools） | send_dingtalk_card、send_feishu_card、send_wecom_message、send_webhook_message、request_approval、query_connector_status、query_weather、query_amap_poi、query_express | 9 | 发送类需各平台 Webhook；query_weather 走 Open-Meteo 免密钥；query_amap_poi 需 AMAP_MAPS_API_KEY；query_express 需 KUAIDI100_API_KEY |
| Freefall 连接器 | freefall.health/observe/preview/decide/tasks/task_status/stop（读）、freefall.act/point/run_task/set_mode（commit，审批门） | 11 | 需本机安装 Freefall（用户 Mac 侧解锁） |
| 浏览器（browser_tools） | browser.open_page/snapshot/preview/plan（读）、browser.click/fill/loop（commit，审批门） | 7 | 需 Playwright + BROWSER_ALLOWLIST_DOMAINS + 商家登录态 |
| 双闭环（agent_loops 动态注册） | orders.anomaly_scan、inventory.low_stock、inventory.overview、selection.analyze、selection.calc_profit、orders.create_anomaly_ticket、support.create_ticket、listing.deliver_draft、station.write_draft | 9 | 站内确定性服务 |
| 分析图动态注册 | domestic_price.search | 1 | 国内价格源回退链（Shopme/苏宁公开源） |

每工具的类别（perception/execution/collaboration）、副作用
（read/draft/commit）、审批要求、权限域、能力分组与替代工具见
`tool_health.tool_inventory()` 与管理端 `GET /api/admin/tool-health`。
既有测试覆盖：全部工具均有专项测试文件引用（test_tools_robust、
test_connectors_mcp、test_browser_tools、test_freefall_connector、
test_office_pack 等），但此前没有「每工具活体调用一次」的统一冒烟层
——本轮补齐（见 §2）。

## 2. 活体冒烟套件与 CI 契约

### 2.1 口径：诚实分级，不把「未配置」误报为「坏」

每工具经统一网关 `execute_tool` 真实调用一次（最小合法参数，
关缓存兜底 `use_cache_fallback=False` 测真活体），断言结果结构
（字段/类型/非空）。状态分级：

| 状态 | 含义 | 健康口径 |
|---|---|---|
| pass | 真实调用成功且结构断言通过 | 健康 |
| needs_config | 诚实返回未配置（缺 key/白名单/登录态），非崩溃 | 健康（配置缺口单列） |
| gate_ok | commit 写工具未批准被审批门正确拦截 | 健康 |
| network_degraded | 网络类失败（连接/超时），环境问题 | 降级 |
| degraded | 失败后降级缓存/演示兜底 | 降级 |
| fail | 代码异常/结构漂移/无冒烟用例 | 坏工具，CI 拦截 |
| skipped_write | 写工具未授权真实执行时跳过 | 不计样本 |

写工具（office_generate_report、request_approval、
support.create_ticket 等）默认不真实执行：脚本需 `--allow-writes`
（隔离库），pytest 在隔离库真实执行。发送类工具只做审批门验证，
绝不真实发送（配置了 Webhook 时也不误发）。

### 2.2 覆盖守卫（契约核心）

`tool_health.missing_smoke_cases()` 断言「已注册工具 ⊆ 有冒烟用例」。
新工具注册而无用例 → pytest 红 + 冒烟 fail（`no_smoke_case`）。
用例指向未注册工具同样红。工具注册表与冒烟套件从此同生共死。

### 2.3 CI 接入（已落地）

- `backend/tests/test_tool_smoke.py` 随 backend 全量测试运行：
  覆盖守卫 + 全量活体冒烟（写工具隔离库真执行）+ 结构化错误断言
  + 落库/健康聚合/管理端接口断言。
- CI 新增独立步骤 `Tool live smoke (health contract)`：
  `python backend/scripts/tool_smoke.py --ci`（不带 --allow-writes，
  避免污染后续测试库），有 fail 即红；结果落库验证健康面板口径。
- 试用栈/运维：`python backend/scripts/tool_smoke.py` 随时可跑，
  结果落 `tool_smoke_results` 供面板；管理端亦可
  `POST /api/admin/tool-health/smoke/run` 手动触发。

网络口径：query_weather、analyze_selection、selection.analyze、
domestic_price.search 等外网依赖工具在 CI 无外网时按
network_degraded 分级（结构或诚实降级二选一断言），不误红；
确定性工具（利润测算/分流/库存/办公等）严格 pass。

## 3. 冒烟结果与修复记录（2026-12-17 首轮）

隔离库全量（--allow-writes）：50 工具，**24 pass / 12 gate_ok /
14 needs_config / 0 fail**，健康率 100%。
试用栈真实环境（无写授权）：**21 pass / 12 gate_ok /
14 needs_config / 3 skipped_write / 0 fail**。

首轮暴露并已修复的问题（均为真问题，非冒烟误报）：

1. **办公只读工具副作用误标**（office_qa、office_analyze_sheet、
   office_data_snapshot）：`idempotent=True` 在 tools_robust 约定中
   表示写工具，被推导为 commit → 派生幂等键跨运行去重（返回旧
   快照）、超时判 outcome_unknown。已改 False（read），并加回归测试。
2. **本地工具参数校验空转**：13 个本地工具的 ToolSpec 未带
   input_schema，网关 schema 校验一直跳过，参数错误只能靠函数抛
   TypeError 并被分类为 tool_exception。已在 build_robust_specs
   传入 TOOL_PARAM_SCHEMAS（与模型可见 schema 同源）。
3. **Sorftime needs_key 嵌套形态未被识别**：返回值
   `{"error": {"code": "needs_key"}}` 时分类器返回空，推理层会把
   不可用当正常结果。classify_value_status 已覆盖嵌套 error.code。
4. **循环引擎未知工具回填崩溃**：LLM 请求未知工具时 tool_results
   条目缺 summary 等键，observe_tool_results 回填 KeyError 崩轮次；
   且失败时 error 根本不回喂模型（只回 summary），模型无从改参。
   已补齐键 + 结构化 error_detail 回填（见 §4）。
5. 冒烟用例自身参数契约漂移（Freefall 四工具缺必填 app）由网关
   schema 校验当场抓住并已修正用例——证明契约校验在工作。

### 下线候选与替代路线覆盖

本轮无工具需要下线：50 个工具全部 pass / gate_ok / 诚实
needs_config。needs_config 的 14 个均为用户侧解锁项（SORFTIME_KEY、
AMAP/KUAIDI100 key、Freefall 安装、浏览器白名单+登录态、发送类
Webhook），且每个都有替代路线覆盖其能力：

| 未配置工具 | 替代路线（已注册 fallback / 路线引擎） |
|---|---|
| sorftime_call | selection.analyze（国内源+公开抽取）+ search_hotspots |
| query_amap_poi / query_express | 无同能力内部替代；非核心链路工具，缺失时行动卡提示配置，不阻断五大核心闭环 |
| freefall.*（11） | browser.*（商家后台白名单操作）+ 站内工具；桌面操作能力待用户装 Freefall 后解锁 |
| browser.*（7） | Crawl4AI 公开抽取路线 + 联盟 API；商家后台操作待白名单/登录态配置 |
| send_*（4） | 站内审批/工单回执（request_approval、support.create_ticket）；站外触达待 Webhook 配置 |

若未来某工具连续冒烟 fail 且根因在用户侧解锁无替代，按本节格式
登记下线：从注册表移除（或 tool_weights=0 停用路线）+ 在此表
写明替代路线覆盖，并由覆盖守卫保证冒烟用例同步移除。

## 4. 工具错误回喂：差距与改造

### 4.1 Codex 的做法（对标基线，见 research-codex-smoothness.md §8）

- 错误类型化：`CodexErrorInfo` 枚举（ContextWindowExceeded、
  Unauthorized、HttpConnectionFailed…），前端按类型映射可行动文案。
- 工具输出回喂：每个已落盘的工具调用必有配对输出（失败/中断也有
  合成输出文本，如 `aborted by user after Ns`），模型在下一轮采样
  时看到完整失败上下文，据此改参或换路；悬空调用不变量保证历史
  永远可推理。
- 重试分层且可见：请求/流/连接三层计数 + 退避 + `Reconnecting…`
  事件，瞬时故障在 turn 内吸收。

### 4.2 本轮前现状与差距

| 维度 | 改造前 | 差距 |
|---|---|---|
| 错误形态 | ToolResult.error 纯文本（"TypeError: …" 或前缀码），无分类字段 | 模型只能读文本猜原因；前端只能原样展示 |
| 可重试性 | 无字段；网关内部重试后失败即终局 | 模型不知道同参重试是否有意义，易重复失败调用或过早放弃 |
| 替代动作 | 路由元数据有 fallback_tools，但失败结果不携带 | 换工具要靠路线引擎事后推断，模型本轮无从决策 |
| 值内不可用 | needs_key 等状态藏在 value 里，ok=True | 模型可能把不可用结果当证据引用 |
| 循环回填 | observe 只回 summary+evidence，**error 不回填**；未知工具条目缺键崩溃 | 模型看不到失败原因（最痛差距） |
| 事件呈现 | tool.failed 只有 error 文本 + 人话摘要 | 前端无法按类型给可行动提示 |

### 4.3 本轮已落地改造（小改，向后兼容）

1. `tools_robust.classify_error()`：12 类 error_kind
   （schema_invalid / permission_denied / approval_required /
   budget_exceeded / outcome_unknown / timeout / needs_config /
   network / not_found / blocked / tool_exception / unknown_tool）
   + retryable + suggested_action + fallback_tools（同能力替代）。
2. ToolResult 新增 error_kind/retryable/suggested_action/
   fallback_tools 与 error_detail()；网关全部失败路径填充；
   值内 needs_config（含嵌套 error.code）亦结构化标出。
3. 循环引擎：ToolOutcome 透传分类；回填模型时失败条目带
   error_detail（分类+原失败参数+建议+替代工具）；未知工具与
   decider 拦截条目补齐结构化字段；tool.failed 事件带分类字段。
4. Supervisor 工具终态事件同步带 error_kind 等字段（前端/审计
   可按类型呈现；字段为增量添加，旧消费方不受影响）。

### 4.4 待协调线确认的系统性改造（D 线候选）

- **错误分类进路线引擎打分**：route 打分目前按 gap 分类；可让
  error_kind 直接驱动路线选择（如 schema_invalid → 参数修复路线，
  needs_config → 换源路线），减少一层推断。
- **参数修复回路结构化**：agent_tool_routing.repair_args 已有
  model_fixer 回喂校验错误；可统一到 error_detail 口径并给
  schema_invalid 附字段级错误（哪个参数、期望类型）。
- **悬空调用不变量审计**：Codex 保证每调用必有输出；本项目
  tool_executions 已有 unknown 落账，可加一致性检查（started 无
  终态的 tool_call_id 扫描）进健康面板。
- **重试可见性分层**：网关 tool.retry 已有；模型请求层重试
  （首 token 前/流中断）尚无独立事件，建议按 Codex 双计数补齐。

## 5. 思考链呈现差距（D 线输入专节）

用户追加要求：思考链条从任务执行到结束要丝滑。对标 Codex 三点：

### 5.1 Reasoning summary（推理摘要呈现）

- **Codex**：reasoning 是独立 item，`item/reasoning/summaryTextDelta`
  流式增量下发，`summaryPartAdded` 标段边界；用户在模型思考时
  就能逐字看到可读推理摘要，思考结束 item/completed 落权威全文。
- **本项目现状**：有 plan.phase 里程碑（context_ready/model_calling/
  response_received/validating/repairing/plan_ready）+ plan.preview
  骨架 + plan.step_added 增量，规划等待期不空白；但**推理摘要本身
  不流式**：plan.round 的 rationale 是整轮模型响应解析完后一次性
  给出的一句话理由，reflection.round 的 note 同理。正式计划生成
  33–112s（Qoder 非流式调用）期间用户看到的是里程碑而非推理内容。
- **差距与补齐**：① 模型层支持流式时，把 reasoning/rationale 文本
  做 delta 下发（新增 `reasoning.delta` 事件，item_id 关联轮次，
  completed 落权威）；② 非流式模型下，把 plan.phase 里程碑细化为
  带内容的阶段摘要（如「已读 3 条证据，正在比对价格带」由确定性
  状态生成，不编造推理）；③ 前端推理区按 Codex 双区渲染
  （稳定前缀锁定、尾部可变），避免跳变。

### 5.2 计划修订可见性

- **Codex**：`turn/plan/updated` 在每次计划变更时下发结构化
  `[{step, status}]`（pending/inProgress/completed），计划卡原地
  更新每步状态；计划文本另有 item/plan/delta 流式。
- **本项目现状**：plan.revised 已实现版本化重规划并带 diff
  （added/rerun 步、plan_version+1），plan.preview/step_added 增量
  上屏，step.blocked/skipped 有事件；但 plan.revised 未登记进
  EVENT_CONTRACT_ALL 契约表（前端注册表对齐靠人工），且**步骤级
  状态流转没有统一的 plan.updated 聚合事件**——前端要靠多类事件
  自行拼计划全貌，修订时「哪步变了、为什么变」需读 diff 字段
  自行渲染。
- **差距与补齐**：① plan.revised 登记进事件契约并补字段保证集
  （plan_version、added_steps、rerun_steps、reason、human_summary）；
  ② 新增聚合事件 `plan.updated`：每次计划/步骤状态变更下发完整
  步骤状态表（step_id/title/status），前端计划卡只消费这一条
  通道原地更新（Codex turn/plan/updated 同构）；③ 修订原因人话化
  （human_summary：如「成本假设被新证据推翻，研究步重跑」）。

### 5.3 工具结果回喂下一步推理的呈现

- **Codex**：工具 item 与 reasoning item 在同一时间线顺序排列，
  工具 completed 的权威输出紧跟其后的 reasoning 摘要自然引用；
  引用关系靠时间线邻接 + item 终态权威，无需额外引用 UI。
- **本项目现状**：证据引用体系更强但更「账本化」：evidence.added
  逐条入账，conclusion.delta 每条 claim 带 evidence_ids 且经
  Critic 逐条放行，requery.started 带 gap+origin 关联触发它的
  缺口——结论层引用完备。差距在**中途推理的引用呈现**：
  reflection.round 只给 present/missing kinds 与计数，plan.round
  rationale 不结构化标注「基于哪几条证据决定调这个工具」；用户
  看得到结论引用了什么，看不到中途每一步为什么这么走。
- **差距与补齐**：① plan.round/reflection.round 增
  `based_on_evidence_ids` + `tool_result_refs`（tool_call_id→
  evidence_ids 映射），前端在推理行内渲染证据角标（点开即证据
  卡）；② tool.completed 的 human_summary 已陈述产出计数，
  下一轮 plan.round 的 rationale 生成时强制引用上轮工具产出
  （规则引擎路径可确定性拼接，LLM 路径在 prompt 中要求引用
  evidence id 并校验）；③ 失败回喂已在本轮结构化（§4.3），
  前端工具卡可按 error_kind 渲染「已自动换路线/改参重试」状态，
  与 route.* 事件联动呈现思考链不断档。

### 5.4 丝滑度影响声明（本轮改造）

本轮 C 线改动对流式路径的影响：**无回退**。理由：① 网关分类是
失败路径上的纯函数计算（微秒级），不新增事件、不改变事件顺序；
② tool.failed 载荷仅增字段（前端忽略未知字段，seq/帧不变）；
③ 冒烟与健康聚合不在任务执行热路径上（独立脚本/管理端接口）；
④ 本地工具新增 input_schema 校验只会让参数错误更早失败（省掉
一次注定失败的 fn 执行与重试），对首内容事件与最大静默无负面
影响。首内容事件与最大静默的既有指标（0.22–0.30s / ~4.1s）
不因本轮改动变化；§5.1–5.3 的补齐项落地时需按丝滑度轮口径
复测（事件注册表完整性 + 最大静默）。

## 6. 管理端工具健康面板方案

### 6.1 数据模型（已落地后端数据层）

表 `tool_smoke_results`（db._create_schema + tool_health 懒建表，
PG/SQLite 同口径）：

| 字段 | 含义 |
|---|---|
| id / run_id | 自增主键 / 冒烟轮次 id（smoke-xxxx） |
| tool_name | 工具名（注册表口径） |
| status | pass/needs_config/gate_ok/network_degraded/degraded/fail/skipped_write |
| ok | 是否健康（HEALTHY_STATUSES） |
| latency_ms | 本次调用延迟 |
| error_kind / error_summary | 结构化错误分类与摘要（fail 时） |
| detail | 断言详情/状态说明 |
| source | script / ci / pytest / admin |
| created_at | 冒烟时间（UTC ISO） |

保留策略：面板只读最近窗口（默认每工具 50 条）；历史行可按月
归档清理（量级：50 工具 × 每日数轮 ≈ 可忽略）。后续可加
tool_health_daily 日聚合表支撑趋势图，非本阶段必需。

### 6.2 接口（已落地）

- `GET /api/admin/tool-health?window=50`：每工具
  {name, description, category, side_effect, approval_required,
  capability, fallback_tools, health（healthy/needs_config/
  failing/degraded/unknown）, last_status, last_checked_at,
  success_rate（健康数/样本数，带 samples 分母；无样本为 null
  诚实空状态）, consecutive_failures, avg_latency_ms, last_error}
  + 全局 health_counts。与现有管理端治理页同鉴权（_require_admin）。
- `POST /api/admin/tool-health/smoke/run`：手动触发一轮冒烟落库
  （可指定 tools 子集；allow_writes 默认关），审计留痕。

### 6.3 面板字段与页面衔接（前端待协调线确认后动工）

落点建议：管理端「运行治理 → 执行韧性」同级新增「工具健康」
页签（与韧性指标/路线策略/绕路审计并列，治理语义一致），或
工具治理页（/api/admin/tools/governance 已有）内嵌健康列。
推荐前者：韧性管「失败后怎么绕」，工具健康管「工具本身活不活」。

面板字段（每工具一行）：
- 工具名 + 域（类别/能力分组）+ 副作用/审批徽标；
- 状态徽标：健康（绿）/ 未配置（黄，附缺什么）/ 降级（橙）/
  失败（红）/ 无样本（灰）；
- 最近冒烟时间（相对时间 + 绝对时间悬浮）；
- 成功率（窗口内，带分母如 48/50）+ 连续失败数（≥3 红色强调）；
- 平均延迟；最近错误摘要（error_kind + 一句话）；
- 替代工具（fallback_tools，失败时「已由 X 覆盖」提示）；
- 操作：「立即冒烟」按钮（单工具/全量）、历史展开（最近 10 条
  冒烟记录）。

顶部汇总条：工具总数、健康/未配置/失败计数、最近一轮冒烟时间
与健康率。空状态：从未冒烟时显示「暂无冒烟样本，点立即冒烟
生成首轮结果」，不伪装 0%。

前端动工前须按既有规矩先出页面截图给用户验收；本阶段只交付
后端数据层与接口（已完成），前端等协调线确认。

## 7. 本轮改动文件清单

- `backend/app/tools_robust.py`：结构化错误分类 + ToolResult 字段
  + 路由元数据补齐（domestic_price/连接器查询/办公快照）。
- `backend/app/tool_health.py`（新）：冒烟用例注册表、运行器、
  落库、健康聚合、盘点。
- `backend/app/db.py`：tool_smoke_results 表。
- `backend/app/agents/tools_registry.py`：本地工具 input_schema
  进网关 + 办公工具路由元数据。
- `backend/app/services/office_registry.py`：三只读工具副作用修正。
- `backend/app/agents/loop_engine.py`：错误回喂结构化 + 未知工具修复。
- `backend/app/agent_supervisor.py`：工具终态事件带结构化错误字段。
- `backend/app/platform_admin_router.py`：工具健康两个管理端接口。
- `backend/scripts/tool_smoke.py`（新）、
  `backend/tests/test_tool_smoke.py`（新）、`.github/workflows/ci.yml`
  冒烟步骤、本文档。
