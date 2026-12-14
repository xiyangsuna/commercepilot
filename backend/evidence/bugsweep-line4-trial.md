# CommercePilot Bug 扫荡【线4：试用栈复验】报告

- 日期：2026-12-14（Asia/Shanghai）
- 范围：独立端口 18002 + 独立 DB 的隔离后端复验；试用栈（commercpilot-backend:8000 / frontend:4173 / tunnel）未重启、未改动，复验后只读探活确认其 /api/health 仍 200
- 方法：三阶段隔离实例 —— A 规则模式（无 LLM key）、B Muse 桥接模式（MUSE_BRIDGE=1 + 临时队列 /tmp/cp-bridge-4 + 测试工作者）、C 多租户模式（COMMERCEPILOT_MULTI_TENANT=1）；测试账号 bs_admin/bs_owner/bs_user1/bs_lock 为临时 env 自生成，未使用试用栈真实凭据
- 结果：**22/22 通过，0 失败**；另有 5 条非失败观察项（见文末，含 2 条低严重度一致性缺陷）
- 脚本：/tmp/cp_bugsweep4.py、/tmp/cp_bugsweep4_expert.py；原始结果：/tmp/cp-bugsweep4-results.json、/tmp/cp-bugsweep4-expert.json；隔离 DB：/tmp/cp-bugsweep-4.db、/tmp/cp-bugsweep-4-bridge.db（保留于 /tmp 可复查）

## 汇总

| 编号 | 验证项 | 结果 |
|---|---|---|
| L4-01 | 存活探针 /api/health | ✅ 通过 |
| L4-02 | 就绪探针 /api/health/ready 五分项 | ✅ 通过 |
| L4-03 | admin 登录 | ✅ 通过 |
| L4-04 | owner 登录（role=owner） | ✅ 通过 |
| L4-05 | 普通用户注册（开关/成功/重名/弱密码） | ✅ 通过 |
| L4-06 | 普通用户登录 | ✅ 通过 |
| L4-07 | 改密码（错原密/同密/弱密/成功/旧密失效/新密可用） | ✅ 通过 |
| L4-08 | 会话列表（本人多会话） | ✅ 通过 |
| L4-09 | 会话撤销（当前会话保护/踢出其他/被踢失效/revoke-others） | ✅ 通过 |
| L4-10 | 登出使会话失效 | ✅ 通过 |
| L4-11 | 登录锁定（5 次错密→锁定，正确密码亦拒） | ✅ 通过 |
| L4-12 | 深度分析真跑（自主循环·规则路径） | ✅ 通过 |
| L4-13 | 深度分析全记录落库（计划→取证→结论） | ✅ 通过 |
| L4-14 | 六阶段深度分析链（计划确认→取证→专家→Critic→结论落库） | ✅ 通过 |
| L4-15 | 用户管理权限矩阵（operator 拒 / admin 可见） | ✅ 通过 |
| L4-16 | 桥接模式健康明示 | ✅ 通过 |
| L4-17 | 桥接守卫①：非 owner（operator）触发 LLM 被拒且不入队 | ✅ 通过 |
| L4-18 | 桥接守卫①b：非 owner 的 admin 触发 LLM 同样被拒 | ✅ 通过 |
| L4-19 | 桥接守卫①c：后台异步触发的 actor 传播（防 system 绕过） | ✅ 通过 |
| L4-20 | 桥接守卫②：owner 触发 LLM 入队并完成 | ✅ 通过 |
| L4-21 | 桥接守卫③：多租户部署桥接禁用（owner 亦拒） | ✅ 通过 |
| L4-22 | 桥接守卫②b：owner LLM 专家阶段全链（补充验证） | ✅ 通过 |

## 逐项记录

### L4-01 存活探针 /api/health —— ✅ 通过
- 步骤：GET /api/health（未登录）
- 期望：200, status=ok, engine_mode=rules（无 LLM key 规则模式）, executor=rule, knowledge.playbook_count>0
- 实际：HTTP 200, status=ok, engine_mode=rules, executor=rule, version=0.2.0, playbook_count=32, llm_enabled=False

### L4-02 就绪探针 /api/health/ready 五分项 —— ✅ 通过
- 步骤：轮询 GET /api/health/ready 直至 200（上限 150s）
- 期望：200 ready=true，database/migration/scheduler/queue/config 五分项 ok=true
- 实际：ready=True after 8.7s; database=ok(数据库连接正常); migration=ok(数据准备完成); scheduler=ok(后台调度运行正常); queue=ok(任务队列运行正常); config=ok(关键配置齐备)

### L4-03 admin 登录 —— ✅ 通过
- 步骤：POST /api/auth/login bs_admin → GET /api/auth/me
- 期望：200 role=admin frontends=[ops,admin]；me 一致；Set-Cookie 含 cp_session
- 实际：login HTTP 200 role=admin frontends=['ops', 'admin'] cookie=True; me={'username': 'bs_admin', 'role': 'admin', 'frontends': ['ops', 'admin']}

### L4-04 owner 登录（role=owner） —— ✅ 通过
- 步骤：POST /api/auth/login bs_owner（OWNER env 引导）→ GET /api/auth/me
- 期望：200 role=owner frontends=[ops,admin]；me 一致
- 实际：login HTTP 200 role=owner frontends=['ops', 'admin']; me={'username': 'bs_owner', 'role': 'owner', 'frontends': ['ops', 'admin']}

### L4-05 普通用户注册（开关/成功/重名/弱密码） —— ✅ 通过
- 步骤：GET register/status → POST register bs_user1 → 重复注册 → 弱密码(纯字母)注册
- 期望：status enabled=true；注册 201 role=operator；重名 409；弱密码 422
- 实际：status={'enabled': True, 'message': '开放注册中'}; reg HTTP 201 {'id': 3, 'username': 'bs_user1', 'role': 'operator', 'message': '注册成功，请使用新账号登录'}; dup HTTP 409 {'code': 'conflict', 'message': '用户名已存在，请换一个或直接登录'}; weak HTTP 422 {'code': 'validation_error', 'message': '密码需同时包含字母和数字'}

### L4-06 普通用户登录 —— ✅ 通过
- 步骤：POST /api/auth/login bs_user1 → GET /api/auth/me
- 期望：200 role=operator frontends=[ops]；me 一致
- 实际：login HTTP 200 role=operator frontends=['ops']; me={'username': 'bs_user1', 'role': 'operator', 'frontends': ['ops']}

### L4-07 改密码（错原密/同密/弱密/成功/旧密失效/新密可用） —— ✅ 通过
- 步骤：POST /api/auth/change-password 四种情形 → 旧密码登录 → 新密码登录
- 期望：错原密 401；同密 422；弱密 422；成功 200 changed=true；旧密 401；新密 200
- 实际：wrong=401 same=422 weak=422 ok=200 {'changed': True, 'revoked_other_sessions': 0}; old_login=401; new_login=200

### L4-08 会话列表（本人多会话） —— ✅ 通过
- 步骤：同一用户两次登录后 GET /api/accounts/sessions
- 期望：200 total>=2，恰 1 个 is_current=true，含 session_id/created_at/expires_at
- 实际：HTTP 200 total=3 current_count=1 current_session_id=c926f87b70319456 ids=['e89182d157893164', 'c926f87b70319456', 'ff8cf7d4373fc624']

### L4-09 会话撤销（当前会话保护/踢出其他/被踢失效/revoke-others） —— ✅ 通过
- 步骤：DELETE 当前会话 → DELETE 其他会话 → 被踢会话 GET me → POST revoke-others → 再查列表
- 期望：踢当前 409；踢其他 200 revoked=true；被踢 cookie 401；revoke-others 200；列表仅剩当前
- 实际：del_current=409; del_other=200 {'revoked': True, 'session_id': 'e89182d157893164'}; revoked_me=401; revoke_others=200 {'revoked': 1}; after_total=1

### L4-10 登出使会话失效 —— ✅ 通过
- 步骤：POST /api/auth/logout → GET /api/auth/me（同 cookie）
- 期望：logout 200 logged_out=true；me 401（服务端会话已删）
- 实际：logout HTTP 200 {'logged_out': True}; me HTTP 401

### L4-11 登录锁定（5 次错密→锁定，正确密码亦拒） —— ✅ 通过
- 步骤：bs_lock 连续 5 次错密登录 → 第 6 次用正确密码 → admin 登录对照 → 查 login_lockouts 表
- 期望：前 5 次 401；第 6 次 429 rate_limited 含 retry_after_seconds 与 Retry-After 头；admin 不受影响 200；DB failures>=5 且 locked_until 在未来
- 实际：fail_codes=[401, 401, 401, 401, 401]; 6th(correct pw) HTTP 429 err={'code': 'rate_limited', 'message': '登录失败次数过多，账号已临时锁定，请约 5 分钟后再试', 'retry_after_seconds': 300} Retry-After=300; admin=200; db={'failures': 5, 'locked_until': '2026-12-14T08:08:33.116262+00:00'}

### L4-12 深度分析真跑（自主循环·规则路径） —— ✅ 通过
- 步骤：POST /api/loop/analysis/start mode=rule wait=true（operator 登录态）
- 期望：200；status∈{completed,blocked_by_critic}（终态非 failed）；mode=rule degraded=false；rounds>=1 且每轮含 plan/tool_results/reflection；evidence>=1；conclusion 含 verdict/confidence/loop；gate 存在
- 实际：HTTP 200 dur=89.5s run=loop-1a097af70e84 status=blocked_by_critic mode=rule steps=7 stop=sufficient rounds=7 rounds_ok=True evidence=44 verdict=insufficient_evidence confidence=0.902 gate_passed=False degraded=False err=None

### L4-13 深度分析全记录落库（计划→取证→结论） —— ✅ 通过
- 步骤：GET /api/loop/runs/{id} + /replay；直查 DB loop_runs 与 trace_events
- 期望：详情与 start 返回一致；DB rounds/evidence/conclusion/gate_json 均非空；trace 含 loop_start/loop_round/loop_stop/critic_gate/loop_conclusion；replay 200
- 实际：detail HTTP 200 status=blocked_by_critic rounds=7; replay HTTP 200 keys=['run_id', 'task_kind', 'status', 'mode', 'stop_reason', 'trace_id', 'rounds', 'rounds_from_store']; db status=blocked_by_critic rounds_len=8385 evidence_len=24301 concl_len=30297 gate_len=272; traces=['trace_start', 'loop_start', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'span', 'loop_round', 'span', 'loop_stop', 'span', 'critic_gate', 'loop_conclusion', 'trace_end']

### L4-14 六阶段深度分析链（计划确认→取证→专家→Critic→结论落库） —— ✅ 通过
- 步骤：POST chain/plan → 以返回 sub_questions POST chain/start wait=true → GET chain/{id} → 直查 analysis_chain_runs/analysis_stages
- 期望：plan 200 且 sub_questions>=1；start 200 终态；stages 覆盖 plan/gather/experts/critic/conclude 等阶段且各有 status；evidence>=1；conclusion 非空；DB plan/conclusion_json 非空且 stages 行数>=5
- 实际：plan HTTP 200 subs=6; start HTTP 200 dur=52.0s run=chain-2e3fe2f8d6b0 status=completed; get HTTP 200 status=completed stages=['understand', 'plan', 'gather', 'experts', 'critic', 'synthesize'] stage_status=['completed', 'completed', 'completed', 'completed', 'completed', 'completed'] evidence=45 findings=12 verdict=insufficient_evidence; db stages_rows=6 plan_len=3664 concl_len=25652

### L4-15 用户管理权限矩阵（operator 拒 / admin 可见） —— ✅ 通过
- 步骤：operator GET /api/auth/users；admin GET /api/auth/users
- 期望：operator 403；admin 200 且列表含 bs_admin/bs_owner/bs_user1
- 实际：operator HTTP 403; admin HTTP 200 users=['bs_admin', 'bs_owner', 'bs_user1', 'bs_lock']

### L4-16 桥接模式健康明示 —— ✅ 通过
- 步骤：MUSE_BRIDGE=1 启动后 GET /api/health
- 期望：executor_detail.provider=muse_bridge 且 llm_enabled=true
- 实际：HTTP 200 engine_mode=llm executor_detail={'executor': 'llm', 'model': 'muse-spark-1.3-bridge', 'provider': 'muse_bridge', 'mode_label': 'Muse 临时桥接（异步）', 'llm_enabled': True}

### L4-17 桥接守卫①：非 owner（operator）触发 LLM 被拒且不入队 —— ✅ 通过
- 步骤：operator POST /api/loop/analysis/start mode=llm wait=true；对比桥接队列目录前后
- 期望：队列 req/resp/done 无新增文件；运行降级规则：degraded=true mode=rule，degrade_reason 明示桥接仅限所有者
- 实际：HTTP 200 status=blocked_by_critic mode=rule degraded=True reason=LLM 全部 provider 失败：muse_bridge: Muse 桥接仅限所有者账号使用（当前账号 bs_user1 非所有者）；需配置自己的模型密钥（如 DeepSeek/百炼 API key）后重试; queue before={'req': [], 'resp': [], 'done': []} after={'req': [], 'resp': [], 'done': []}

### L4-18 桥接守卫①b：非 owner 的 admin 触发 LLM 同样被拒 —— ✅ 通过
- 步骤：admin（非 owner）POST /api/loop/analysis/start mode=llm wait=true；对比队列
- 期望：队列无新增；degraded=true mode=rule；reason 明示仅所有者（admin 不兼容放行）
- 实际：HTTP 200 status=blocked_by_critic mode=rule degraded=True reason=LLM 全部 provider 失败：muse_bridge: Muse 桥接仅限所有者账号使用（当前账号 bs_admin 非所有者）；需配置自己的模型密钥（如 DeepSeek/百炼 API key）后重试; queue_unchanged=True

### L4-19 桥接守卫①c：后台异步触发的 actor 传播（防 system 绕过） —— ✅ 通过
- 步骤：operator POST loop/analysis/start mode=llm wait=false → 轮询至终态；对比队列
- 期望：队列无新增；终态 degraded=true 且 reason 为所有者守卫（后台线程继承发起者身份，未以 system 放行）
- 实际：start HTTP 200 run=loop-d7a6f84cdb76; final status=blocked_by_critic mode=rule degraded=True reason=LLM 全部 provider 失败：muse_bridge: Muse 桥接仅限所有者账号使用（当前账号 bs_user1 非所有者）；需配置自己的模型密钥（如 DeepSeek/百炼 API key）后重试; queue_unchanged=True

### L4-20 桥接守卫②：owner 触发 LLM 入队并完成 —— ✅ 通过
- 步骤：启动测试工作者（轮询 req/ 并写 resp/）→ owner POST loop/analysis/start mode=llm wait=true
- 期望：请求文件入队且 actor=bs_owner；工作者响应后运行 mode=llm degraded=false steps>=1；done/ 留 req+resp 归档
- 实际：HTTP 200 dur=37.4s status=blocked_by_critic mode=llm degraded=False steps=1 stop=planner_finish; handled=[('c1ae1db9c71449f8', 'bs_owner', False), ('9bd3d891476f4a57', 'bs_owner', True), ('35d18a05dec44037', 'bs_owner', False), ('45210374ebee4fb9', 'bs_owner', False), ('828fbd96fdd74180', 'bs_owner', False), ('dfa3240b06d64dd4', 'bs_owner', False)]; queue before={'req': [], 'resp': [], 'done': []} after={'req': [], 'resp': [], 'done': ['35d18a05dec44037.req.json', '35d18a05dec44037.resp.json', '45210374ebee4fb9.req.json', '45210374ebee4fb9.resp.json', '828fbd96fdd74180.req.json', '828fbd96fdd74180.resp.json', '9bd3d891476f4a57.req.json', '9bd3d891476f4a57.resp.json', 'c1ae1db9c71449f8.req.json', 'c1ae1db9c71449f8.resp.json', 'dfa3240b06d64dd4.req.json', 'dfa3240b06d64dd4.resp.json']}

### L4-21 桥接守卫③：多租户部署桥接禁用（owner 亦拒） —— ✅ 通过
- 步骤：COMMERCEPILOT_MULTI_TENANT=1 + MUSE_BRIDGE=1 启动 → owner 触发 mode=llm；对比队列
- 期望：队列无新增；degraded=true mode=rule；reason 明示共享/多租户部署已禁用
- 实际：HTTP 200 status=blocked_by_critic mode=rule degraded=True reason=LLM 全部 provider 失败：muse_bridge: Muse 桥接仅限所有者本人单机使用，共享/多租户部署已禁用；请配置 DeepSeek/百炼等 API key; queue_unchanged=True

### L4-22 桥接守卫②b：owner LLM 专家阶段全链（补充验证） —— ✅ 通过
- 步骤：智能测试工作者（按提示词区分规划器/专家请求，专家请求返回 findings 形 JSON 并引用真实证据 id）→ owner POST loop/analysis/start mode=llm wait=true
- 期望：规划器 2 次桥接请求（工具轮+结束）+ 4 位专家各 1 次，actor 均为 bs_owner；结论 expert_mode=llm，findings caliber=llm
- 实际：HTTP 200 dur=41.6s run=loop-e343ad284d40 status=blocked_by_critic mode=llm expert_mode=llm（LLM 专家（引用经校验））findings=4 calibers=['llm']；桥接请求 6 次：[('planner_tool', 'bs_owner'), ('planner_finish', 'bs_owner'), ('expert', 'bs_owner'), ('expert', 'bs_owner'), ('expert', 'bs_owner'), ('expert', 'bs_owner')]

## 观察项（非失败，供修复排期）

### OBS-1【低】结论被拦截时 missing_items 为空，「缺什么」无据可依
- 现象：L4-12/L4-14 两次深度分析结论 verdict=insufficient_evidence、gate.reasons=["选品候选判定为数据不足（insufficient_data）"]，但 missing_items=[]，next_actions 却写「按缺失项补证…」。
- 根因：选品层已算出缺失信号（本例为「拿货价」：候选 cost=None → verdict=insufficient_data，services/selection.py:343-355），并写入 ctx["selection_missing"]（agents/loop_engine.py:496、agents/analysis_chain.py:501）；但合成层 synthesize()（agents/analysis_chain.py:1317-1355）组装 missing_items 时只读 ctx["missing_evidence"]，且在 cand_verdict==insufficient_data 分支只追加 gate_reasons、未追加对应 missing_items。
- 影响：运营端「证据不足」结论无法告诉商家补什么（本应明示：补拿货价/商家成本配置）。建议：synthesize 把 selection_missing 并入 missing_items，insufficient_data 分支同步追加缺失项。

### OBS-2【低】两条深度分析路径终态语义不一致
- 现象：同一门禁失败结果，自主循环 status=blocked_by_critic（L4-12），六阶段链 status=completed（L4-14，verdict 同为 insufficient_evidence、gate.passed=false）。
- 根因：agents/analysis_chain.py:1541 阶段跑完后无条件 _run_write(status="completed")；agents/loop_engine.py _conclude_analysis 按 gate.passed 映射 blocked_by_critic。
- 影响：按 status 过滤/统计「成功分析」的消费方会把链条的拦截结论误计为成功。建议：链条终态与循环对齐（gate 未过 → blocked_by_critic 或新增 insufficient_evidence 终态）。

### OBS-3【信息】置信度口径需配合校准分阅读
- 现象：verdict=insufficient_evidence 时 confidence.score=0.902、level=高，calibrated_score=0.88，calibration_note 明示「原始分 0.902 为证据强度」。
- 评估：后端口径自洽（高分=「证据不足」判断本身把握高），前端 LoopRoundsView.tsx:215-216 已同时展示校准分；仅当其他消费方只取 score/level 时易误读。无需修复，记录口径。

### OBS-4【信息】桥接拒绝以「降级规则」形态返回，而非 HTTP 错误
- 现象：L4-17/18/19/21 非 owner 与多租户触发 LLM 时，HTTP 均为 200，运行以规则模式完成，conclusion.loop.degraded=true 且 degrade_reason 明示守卫原因（「Muse 桥接仅限所有者账号使用…」「共享/多租户部署已禁用…」），队列零新增。
- 评估：符合设计（agents/loop_engine.py PlannerDegraded → RulePlanner 回退；agents/muse_bridge.py _guard_owner_only 在 submit 前抛 BridgeForbidden，agents/llm_client.py 转 LLMUnavailable）。守卫本身有效且留痕明确；API 消费方须以 degraded 标志识别「未用上 LLM」，不能只看 HTTP 200。

### OBS-5【信息】深度分析耗时与新装默认成本覆盖
- 耗时：规则循环真跑 89.5s（7 轮、44 条证据）、六阶段链 52.0s、桥接 owner 全链 37.4s（测试工作者即时响应；真实 Muse 工作者另加 1-3 分钟/轮等待）。耗时主要来自真实外部源检索（苏宁等），非本地计算。
- 默认成本：隔离新 DB 上「宠物用品」候选因拿货价缺失被判 insufficient_data（种子默认成本集未覆盖该品类簇，services/selection.py cost=None 分支）。试用栈同理：商家未在管理后台确认真实成本前，多数品类深度分析将以「证据不足」收尾——属诚实降级设计，但与 OBS-1 叠加时用户看不到缺口原因，修复 OBS-1 后体验闭环。

## 结论

试用栈核心链路（就绪探针、admin/owner/普通用户账号体系、改密与会话管理、登录锁定、Muse 桥接所有者守卫三测含后台 actor 传播、深度分析计划→取证→结论全记录落库）在隔离复验中全部通过，未发现阻断性缺陷。建议优先修复 OBS-1（missing_items 透传），其次 OBS-2（终态语义对齐）；OBS-3/4/5 为口径与体验说明，无需代码修复。
