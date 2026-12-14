# CommercePilot Bug 扫荡报告

- 日期：2026-12-14
- 范围：后端全部 API 路由（FastAPI OpenAPI 枚举）
- 方法：独立实例（端口 18001 + 临时 DB `/tmp/cp-bugsweep-1.db`，规则引擎模式，无 LLM key，MUSE_BRIDGE=0），未触碰用户在用的 8000 端口服务
- 探活脚本：`/tmp/cp_probe.py`（全量三阶段）、`/tmp/cp_analyze.py`、`/tmp/cp_round2.py`、`/tmp/cp_round3.py`；原始结果 `/tmp/cp-results.json`、`/tmp/cp-unauth.json`、`/tmp/cp-round2.json`、`/tmp/cp-round3.json`；服务端日志 `/tmp/cp-bugsweep-1.log`

## 0. 汇总

| 指标 | 数值 |
|---|---|
| 端点总数 | **527**（GET 262 / POST 213 / PUT 30 / DELETE 17 / PATCH 5） |
| 未登录探活 | 受保护端点 513 个全部 401 ✓；公开端点 14 个行为正常 |
| admin 全量探活 | 200×233、202×1、预期内 4xx×265（404 不存在 id 159 / 422 校验 86 / 409 二次确认门 5 / 400 业务拒绝 12 / 401 凭据类自测 3）、429×15（探活突发触发限流，已逐个复测）、**500×6、超时×6** |
| operator 全量探活 | 200×160、**403×158（admin-only 拦截全部正确）**、预期内 4xx×169、429×24、**500×9、超时×2** |
| 边界探活 | 58 项（空/超长/错类型/负数/注入/穿越/畸形 JSON 等），500×1（与 F1 同根） |
| 核心动线真跑 | 选品 ✓ / 深度分析 ✗ / 物料 △ / 客服 ✓ / 复盘 △ / 热点 ✗（详见 §4） |
| 失败项（去重后独立问题） | **20 项**：崩溃/数据错 5、功能失效 6、体验瑕疵 9 |

失败项按严重度：**崩溃/数据错 5 项（F1–F5）、功能失效 6 项（F6–F11 中 F6–F10 及 F2 附带）、体验瑕疵 9 项**（编号见 §2，分类以每项标注为准）。

---

## 1. 端点清单（527）

按域计数：governance 42、taskcenter 38、platform 35、inventory 29、support 28、office 26、gap 22、orders 21、products 21、analysis 20、team 19、marketing 17、pm 16、review 16、admin 12、notify 12、versioning 12、automation 10、auth 9、hotspots 9、listing 9、customers 8、accounts 7、connectors 7、eval 7、selection 7、loop 6、hypotheses 5、pipeline 5、reviews 5、alerts 4、merchant 4、aftersale 3、health 3、integrations 3、knowledge 3、llm 3、sales 3、skills 3、sources 3、watchlist 3、brands 2、overview 2、reports 2、audit 1、cases 1、dashboard 1、exports 1、live 1、/app-shell 1。

完整方法+路径清单见文末附录 A。

---

## 2. 失败项明细

### F1热点 `_heat` 类型崩溃级联打挂 11+ 端点（含登录首屏）

- **端点**：`GET /api/hotspots`、`GET /api/hotspots/deep/card-payload`、`GET /api/hotspots/deep/explained`、`GET /api/dashboard/summary`、`GET /api/overview/bootstrap`、`GET /app-shell`（已登录）、`GET /api/reports/daily`、`GET /api/review/hotspot-daily`、`POST /api/team/run`、`POST /api/analysis/start`、`POST /api/analysis/deep/start`，及异步分析任务（见 F2）
- **复现**：先让数据源刷新拉到真实知乎热榜（`POST /api/sources/refresh`，admin），之后任意调用：
```bash
curl -b <admin-cookie> http://127.0.0.1:18001/api/hotspots
curl -b <admin-cookie> http://127.0.0.1:18001/app-shell
```
- **实际响应**：全部 `500 Internal Server Error`（纯文本）。服务端堆栈：`services/hotspots.py:34 in _heat → TypeError: can only concatenate str (not "int") to str`，经 `list_hotspots:57 ← top_hotspots:70` 传播；`analysis/start` 经 `agents/analysis_graph.py:132 _match_hotspots` 命中同一处；`/app-shell` 因内嵌 `overview_bootstrap("")`（main.py:519）同步崩溃。
- **根因**：`_heat()` 做 `(rec.get('likes') or 10) + 1`，无类型强制转换。真实知乎源把 `likes` 存为字符串 `"144 万热度"`（已在临时 DB `evidence` 表核实，非探活污染数据）。一条真实记录即可让热点、今日运营驾驶舱、登录首屏、日报、深度分析、团队运行全部 500。
- **期望**：`likes` 做数值解析/容错（字符串提取数字或回退默认值），且单条坏记录不应打挂整个列表（逐条 try）。
- **严重度**：崩溃（最高）。真实数据一刷新即触发，核心动线 ④热点日报、⑤复盘（热点部分）、②深度分析与首屏全灭。

### F2异步分析任务失败后状态永久卡在 `queued`

- **端点**：`POST /api/analysis/async` → `GET /api/analysis/async/{aid}/status`、`GET /api/analysis/{aid}`
- **复现**：`POST /api/analysis/async {"question":"车载收纳盒值得做吗"}` 得 `ana-ba87e053e6`，数分钟后查状态。
- **实际响应**：`queue.status="failed"`，`queue.error="TypeError: can only concatenate str (not \"int\") to str"`（原始异常类名直达客户端），但顶层 `status` 与 `GET /api/analysis/{aid}` 的 `status` 永久停在 `"queued"`。
- **期望**：任务失败时分析记录同步落 `failed` 终态并给出用户可读的失败原因；前端轮询能终止。
- **根因猜测**：任务队列失败回调未回写 analysis 记录状态（`analysis_async.py` / `task_queue.py` 衔接处）。
- **严重度**：功能失效（与 F1 同触发源，但状态机缺陷独立存在：任何任务异常都会卡死）。

### F3库存扣减 `items` 传字符串数组 → 500

- **端点**：`POST /api/inventory/deduct-by-order`
- **复现**：`{"order_id":"x","shipment_id":"y","items":["abc"],"dry_run":true}`（admin/operator 均可复现）
- **实际响应**：`500 Internal Server Error`；堆栈 `services/inventory_router.py:274 in inventory_deduct → ValueError: dictionary update sequence element #0 has length 1; 2 is required`。
- **期望**：422 校验错误（items 应为对象数组）。`items:[{}]` 返回 200 并把空对象计入 unmatched，属可接受容错；字符串元素应被 schema 拒绝。
- **根因猜测**：请求模型 `items` 未声明元素类型（`list` 裸用），业务代码对元素做 `dict(...)` 转换时崩溃。
- **严重度**：崩溃（单端点，畸形输入触发）。

### F4评估未知 suite 名 → 500 KeyError

- **端点**：`POST /api/eval/run`、`POST /api/eval/release-check`
- **复现**：`{"suites":["nonexistent-suite"],"modules":[],"repeats":1}`（admin）
- **实际响应**：`500 Internal Server Error`；堆栈 `eval/runner.py:141 in load_suite → KeyError: 'nonexistent-suite'`（经 run_suite:695 ← run_eval:775）。合法 suite（`selection`）返回 200 正常。
- **期望**：422，提示未知 suite 及可用列表。
- **严重度**：崩溃（单端点，admin 面）。

### F5天气连接器上游异常未捕获 → 500

- **端点**：`GET /api/connectors/weather`（admin）
- **实际响应**：`500 Internal Server Error`；堆栈 `connectors/weather.py:36 in _get_json → httpx.HTTPStatusError: 429`（open-meteo 上游限流），经 router.py:125 未捕获。
- **期望**：上游失败降级为结构化错误（如 502 + `connector_error`）或缓存兜底，不得裸 500。
- **严重度**：崩溃（单端点，但上游 429/超时是常态，实际可用性差）。

### F6同步长耗时端点阻塞 10–57 秒

- **端点与实测**（规则模式、本机）：`POST /api/pipeline/start` **57.0s**、`POST /api/selection/analyze` **36.7s**、`POST /api/selection/deep/bundle` 10.9s、`POST /api/analysis/start` 27.7s 后 500（F1）、`POST /api/analysis/deep/start` 12.5s 后 500（F1）。
- **实际表现**：同步 HTTP 请求内完成多源外部抓取+分析；30s 客户端超时下直接表现为超时失败（首轮探活 6 个超时中 5 个属此类）。已有异步变体（`/api/analysis/async`、`/api/analysis/chain/start` 0.02s 返回、loop 系列），但同步入口仍在且前端若走同步路径必然踩超时（代理/隧道首字节更差）。
- **期望**：同步入口要么下线/重定向到异步任务，要么设硬超时并返回任务 id；至少前端调用方全部改异步。
- **严重度**：功能失效（体验上等同不可用）。

### F7operator 可创建 API 令牌

- **端点**：`POST /api/gap/tokens`、`GET /api/gap/tokens`、`POST /api/gap/tokens/verify`
- **复现**：operator 登录后 `POST /api/gap/tokens {"name":"oper-token-test"}` → **200**，返回明文令牌（报告中脱敏）；`verify` 返回 `{"valid":true,"created_by":"bsoperator","scopes":"read"}`。
- **对照**：同一 `gap_router.py` 内 backups/settings 均有 `_is_admin` 守卫（operator 实测 403 ✓），唯独 tokens 的 create/list/revoke 无 admin 校验（`_guard` 只是异常包装）。
- **影响边界**：该令牌不能作为 API Bearer 使用（实测 `/api/auth/me`、`/api/products` 均 401），当前仅 verify 端点生态内有效；但令牌的定位是"自有脚本/ERP 对接"凭据，发放权应属 admin。
- **期望**：tokens 增删查限 admin（或至少 create/revoke 限 admin）。
- **严重度**：功能失效（权限面缺口，影响面受限于令牌当前无 API 鉴权用途）。

### F8500 响应为纯文本，无全局异常处理

- **现象**：全部 500 返回 `Internal Server Error` 纯文本（`text/plain`），与其余错误统一的 JSON 结构不一致。运营端前端的统一错误映射（友好中文文案+恢复动作）拿到非 JSON 时大概率只能兜底成未知错误甚至裸露。
- **期望**：加全局 `Exception` handler，500 也返回 `{"error":{"code":"internal_error","message":"…友好文案…"}}` 并带 request_id。
- **严重度**：功能失效（所有崩溃的错误呈现层放大器）。

### F9登录限流锁死合法管理员（同 IP 连带锁定）

- **复现**：对 `bsadmin` 连发错误密码：第 1–4 次 401，第 5 次起 429；随后用**正确密码**登录仍 429，且 ≥5 分钟后复测仍 429（08:11 触发，08:15 仍锁定；owner 账号同 IP 登录正常，说明锁定维度为 IP+用户）。
- **期望**：锁定窗口与解锁路径明确（如指数退避上限、成功登录清零、或验证码解锁）；共享出口 IP（公司/家庭 NAT）下不应让攻击者一键锁死管理员。
- **严重度**：功能失效（可用性；防爆破本身有效，属权衡瑕疵）。

### F10规则模式下上架物料生成返回全空结果

- **端点**：`POST /api/listing/materials`
- **实际响应**：200，`status:"needs_llm"`，`title_cn/title_en/selling_points/detail_sections/pricing_script/search_keywords` 全为空，`llm_status.mode_label:"规则模式（未配置 LLM）"`。
- **判断**：诚实标注 ✓，但核心动线 ②「上架物料（ready-to-use listing copy）」在无 key 时产出为零；若产品预期规则模式也应有模板兜底文案，则属功能缺口。交协调者定性（有意设计 or 待补模板引擎）。
- **严重度**：功能失效（待定性）。

### F11错误格式双轨：67 个端点用 `{"detail":…}`

- 平台统一格式为 `{"error":{"code","message"}}`，但 67 个端点（集中在 products/orders/inventory/marketing/customers/watchlist 等域，源于 `raise HTTPException` 共 108 处）返回 FastAPI 默认 `{"detail":"…"}`；未知路由/方法返回英文 `{"detail":"Not Found"}` / `"Method Not Allowed"`，与全站中文文案不一致。前端需双轨解析。
- 完整 67 端点清单见附录 B。严重度：体验瑕疵（一致性）。

### F12校验错误 message 泄漏 pydantic 原始 repr

- 例：`POST /api/selection/profit {}` → `message:"[{'type': 'missing', 'loc': ('body', 'price_cny'), 'msg': 'Field required', 'input': {}}]"`——英文 Python dict 字符串直达用户，且回显输入内容。`main.py` 的 `validation_handler` 直接 `str(exc.errors()[:2])`。
- 期望：映射为中文友好文案（字段名+原因），不回显原始输入。严重度：体验瑕疵（兼轻微信息泄漏）。

### F13不存在的公开分享链接返回 422 而非 404

- `GET /api/governance/published/no-such-slug` → 422 `validation_error`「分享链接不存在或已被删除」。语义应为 404 `not_found`。

### F14不存在的 run_id 成本查询返回 200 全零

- `GET /api/llm/costs/no-such-run` → 200，`total` 全零、`entries:[]`。与其它详情端点 404 语义不一致，拼错 id 时静默误导。

### F15写接口限流 60/分钟对批量运营动作偏紧

- 探活突发下 admin 15 个、operator 24 个写请求被 429（`rate_limited`，结构化错误 ✓，逐个复测均恢复正常）。批量导入/批量改价等运营批量动作若逐条调写接口易撞限。建议批量端点单独配额或前端合并请求。严重度：体验瑕疵（观察项）。

### F16治理端点先校验 body 后查权限

- operator 对治理写端点发畸形 body → 422（泄漏 schema 字段要求），发合法 body → 403（守卫有效，已逐项验证：security/policy、org/roles、terminals/kick、usage/quotas、webhooks/delete、publish、employees/toggle、assets/status 均 403 ✓）。仅顺序问题，信息泄漏面小。

### F17未知 JSON 字段被静默忽略

- 例：`POST /api/marketing/promo/calc` 传不存在的 `discount_rate` 字段仍 200 且结果不含该参数影响——拼写错误的参数被静默吞掉，前端联调易踩。建议关键写端点 `extra="forbid"` 或回显未识别字段。

### F18数值字段无上限

- 库存数量 `1e15`、商品售价 `1e12`、利润测算 `price_cny=1e15` 均 200 入库/出数。负数与零的下限校验齐全 ✓（售价>0、库存≥0、数量>0、price_cny>0 均 422）。建议加合理上限防脏数据污染经营分析。

### F19`/api/hotspots/deep/card-action` GET 需带 action+topic

- GET 语义为"执行卡片动作"（与 POST 并存），缺参 422。设计怪异但可用；且该端点当前被 F1 级联 500 掩盖，F1 修复后需复测其参数校验（负数 limit/page_size 的真实校验行为本轮无法隔离验证：`GET /api/hotspots?limit=-1`、`page_size=-5` 均因 F1 返回 500）。

### F20`GET /api/live/events` 为 SSE 长连接

- 探活表现为读超时（连接保持），属设计行为；仅记录，前端断线重连策略不在本线范围。

---

## 3. 权限专项结果

### 3.1 未登录（401 面）——全部通过

513 个受保护端点未登录调用全部返回 401 `{"error":{"code":"unauthorized",…}}`，无一漏网。公开端点 14 个行为核对：health/ready 200、login 401（错密）、logout 200、register 422（弱密码）/201、register/status 200、erp/health 200、erp/order-event 422（自带校验）、connectors/callback 404（未知平台）、connectors/approve 401（未配置审批密钥时禁用 ✓）、notify/callback 404、pm/webhook 404、governance/published 422（见 F13）、/app-shell 200（未登录返回登录页壳 ✓）。

### 3.2 operator vs admin-only——拦截全部正确，1 处缺口（F7）

- `auth.py` 的 `ADMIN_ONLY` 中间件矩阵：operator 全量探活 158 次 403，逐项抽查（sources/refresh、merchant/costs 读写、llm/status、platform/agents、audit/logs、admin/backups、admin/backups/restore、admin/model-providers/config、versioning/rollback、support/policies、notify/platforms 配置、pm/configs、connectors/status、auth/users 创建、accounts/settings/registration、accounts/users 改角色、eval/run 类、review/conclusions/approve、skills/eval、knowledge/import、automation/run）**全部 403** ✓。提权尝试（operator 建 admin 用户、改自己角色为 admin）均 403 ✓。
- 治理域路由器守卫（`governance_router._guard` 权限点）：overview、users/detail、brand 改、security/policy、org/roles、terminals/kick、usage/quotas、webhooks/delete、publish、employees/toggle、assets/status——合法 body 下全部 403 ✓（畸形 body 先 422，见 F16）。品牌只读、本人偏好放行符合设计 ✓。
- **缺口**：F7（gap/tokens）。
- **设计确认项（operator 可达、疑似运营端有意开放，请协调者确认）**：taskcenter 全域（建定时任务 200、套件/技能导入/任务决策可达）、gap 的 exports 创建/下载、imports、notifications、settings 只读、activity；office 全域（报告生成 200）；eval 只读（report/ab/trends/candidates 200，run/release-check 403 ✓ 分层合理）；automation 只读（logs/proposals/reports 200，run 403 ✓）；`/api/llm/costs` 只读放行符合 `OPERATOR_READONLY` 设计 ✓；`/api/platform/limits`、`/api/skills` 只读 200。

### 3.3 登录安全

- SQL 注入用户名 → 401 ✓；超长用户名（5000 字符）→ 422 长度上限 ✓；伪造 Bearer → 401 ✓；弱密码注册 → 422（8–128 位）✓；重名注册 → 409 ✓；改密错旧密码 → 401、短新密码 → 422 ✓；爆破 5 次触发 429 ✓（连带锁定见 F9）；登出后旧会话失效（`me_after_logout` 复测见原始结果）✓。

---

## 4. 核心动线真跑结果（规则引擎路径）

| 动线 | 结果 | 证据 |
|---|---|---|
| ① 选品决策 | ✓ 通过（慢） | profit 正常出数（单件利润 41.9、毛利率 0.6995），负价/零价 422 ✓；analyze 200 出候选（36.7s，F6）；deep/bundle 200 且诚实列 missing_items 与各源 needs_key 说明 ✓ |
| ② 上架物料 | △ 部分 | materials 200 但规则模式全空（F10）；quality/evaluate 200 出分 ✓；rules/check 200 命中规则 ✓；被 429 掩盖的 listing 写端点复测均正常 |
| ③ 客服处理 | ✓ 通过 | triage 200（分类 return、命中退货政策、生成草稿）→ approve 200 → confirm-sent 200 → resolve 200；重复 approve/resolve/confirm 均 409 冲突拦截 ✓；不存在工单 404 ✓ |
| ④ 热点日报 | ✗ 失败 | hotspots/hotspot-daily/reports/daily 全 500（F1）；loop/hotspot 能跑但止于 blocked_by_critic |
| ⑤ 经营复盘 | △ 部分 | review/report 200（命中率样本不足时诚实返回 null+说明 ✓）、cases/weekly 200 ✓；hotspot-daily 500（F1） |
| 深度分析（跨动线） | ✗ 失败 | 同步 start 500（F1）、async 卡 queued（F2）；chain/start→completed ✓（链路路径不经 _heat）；loop/analysis 止于 blocked_by_critic（Critic 门在规则模式证据不足时拦截，属门禁生效，但无结论产出） |
| 团队运行 | ✗ 失败 | team/run 500（F1 经 scout 工具）；supervisor/today 200 ✓ 能生成待办 |

---

## 5. 通过项汇总

- **鉴权面**：513/513 未登录 401；158 次 operator 403 全部命中预期；治理权限点守卫 11 项合法-body 复测全 403；二次确认门（confirm_required 409）5 项生效 ✓。
- **admin 全量**：233 个端点 200 直达；159 个带 id 端点对不存在 id 正确 404；86 个 422 校验拒绝正确；12 个 400 业务拒绝文案友好（office 域尤佳）；5 个 409 确认门正确。
- **边界**：畸形 JSON 422 ✓；超长字符串被平台字段上限拦截（keyword 100 / message 10000 / question 2000，错误含 limit/actual ✓）；负价/零价/负库存/零数量全部 422 ✓；路径穿越（exports 下载 `../`）404 ✓；知识搜索注入串安全返回空 ✓；垃圾导入数据逐行报错不崩（support/import 200 含 failures 明细 ✓）。
- **数据诚实性**：deep/bundle 缺数据时列 missing_items 而非编造 ✓；复盘命中率样本不足返回 null+说明 ✓；promo/calc 缺拿货价时 `insufficient_data` 拒绝给毛利结论 ✓（符合"缺数据拒绝结论"产品铁律）。
- **限流**：结构化 429 + tiers 可见（general 300 / write 60 / login 20 每分钟）✓。

---

## 附录 A：端点清单（527，方法+路径）

```
GET /api/accounts/sessions
POST /api/accounts/sessions/revoke-others
DELETE /api/accounts/sessions/{session_id}
GET /api/accounts/settings/registration
PUT /api/accounts/settings/registration
PATCH /api/accounts/users/{user_id}
POST /api/accounts/users/{user_id}/reset-password
GET /api/admin/backups
POST /api/admin/backups
POST /api/admin/backups/restore
POST /api/admin/model-providers/config
DELETE /api/admin/model-providers/config/{provider}
GET /api/admin/model-providers/costs
GET /api/admin/model-providers/presets
GET /api/admin/model-providers/routes
PUT /api/admin/model-providers/routes
GET /api/admin/model-providers/status
POST /api/admin/model-providers/test
GET /api/admin/scheduler
GET /api/aftersale
GET /api/aftersale/{case_id}
POST /api/aftersale/{case_id}/decide
GET /api/alerts
POST /api/alerts/scan
PUT /api/alerts/{alert_id}/ack
POST /api/alerts/{alert_id}/to-todo
POST /api/analysis/async
GET /api/analysis/async/{aid}/status
POST /api/analysis/chain/plan
GET /api/analysis/chain/runs
POST /api/analysis/chain/start
GET /api/analysis/chain/{run_id}
POST /api/analysis/deep/start
GET /api/analysis/deep/templates
GET /api/analysis/deep/templates/{template_id}
POST /api/analysis/deep/templates/{template_id}/apply
GET /api/analysis/deep/{aid}/evidence-chain
GET /api/analysis/deep/{aid}/export
GET /api/analysis/deep/{aid}/sensitivity-chart
POST /api/analysis/start
GET /api/analysis/{aid}
GET /api/analysis/{aid}/events
POST /api/analysis/{aid}/followup
GET /api/analysis/{aid}/metrics
GET /api/analysis/{aid}/replay
GET /api/analysis/{aid}/trace
GET /api/audit/logs
POST /api/auth/change-password
POST /api/auth/login
POST /api/auth/logout
GET /api/auth/me
POST /api/auth/register
GET /api/auth/register/status
GET /api/auth/users
POST /api/auth/users
PATCH /api/auth/users/{user_id}
GET /api/automation/drift
GET /api/automation/logs
GET /api/automation/proposals
GET /api/automation/proposals/gate-stats
POST /api/automation/proposals/{pid}/decide
GET /api/automation/push-status
POST /api/automation/report/{aid}
GET /api/automation/reports
GET /api/automation/reports/{rid}/export
POST /api/automation/run/{task}
GET /api/brands
GET /api/brands/{name}
POST /api/cases/{case_id}/outcome
POST /api/connectors/approvals
GET /api/connectors/approvals
GET /api/connectors/approve/{token}
POST /api/connectors/callback/{platform}
GET /api/connectors/status
GET /api/connectors/weather
POST /api/connectors/{platform}/test
GET /api/customers
POST /api/customers/exports
GET /api/customers/exports
GET /api/customers/unlinked-consultations
GET /api/customers/{key}
POST /api/customers/{key}/notes
POST /api/customers/{key}/tags
DELETE /api/customers/{key}/tags
GET /api/dashboard/summary
GET /api/eval/ab
GET /api/eval/candidates
POST /api/eval/candidates/{candidate_id}/review
POST /api/eval/release-check
GET /api/eval/report
POST /api/eval/run
GET /api/eval/trends
GET /api/exports/{export_id}/download
GET /api/gap/activity
GET /api/gap/backups
POST /api/gap/backups
POST /api/gap/backups/restore
GET /api/gap/exports
POST /api/gap/exports
DELETE /api/gap/exports/{job_id}
GET /api/gap/exports/{job_id}/download
GET /api/gap/imports/batches
POST /api/gap/imports/commit
POST /api/gap/imports/preview
GET /api/gap/integrations/status
GET /api/gap/notifications
POST /api/gap/notifications/read-all
GET /api/gap/notifications/unread-count
POST /api/gap/notifications/{notification_id}/read
GET /api/gap/settings
PUT /api/gap/settings
GET /api/gap/tokens
POST /api/gap/tokens
POST /api/gap/tokens/verify
DELETE /api/gap/tokens/{token_id}
GET /api/governance/assets
POST /api/governance/assets/{asset_key}/status
GET /api/governance/audit/export.csv
GET /api/governance/audit/search
GET /api/governance/brand
PUT /api/governance/brand
GET /api/governance/employees
POST /api/governance/employees/{agent_id}/toggle
GET /api/governance/integrations
GET /api/governance/openplatform
GET /api/governance/org
POST /api/governance/org/departments
DELETE /api/governance/org/departments/{dept_id}
PUT /api/governance/org/members/{user_id}
POST /api/governance/org/roles
PUT /api/governance/org/roles/{role_id}
DELETE /api/governance/org/roles/{role_id}
GET /api/governance/overview
GET /api/governance/prefs
PUT /api/governance/prefs
GET /api/governance/publish
POST /api/governance/publish
POST /api/governance/publish/{pub_id}/status
GET /api/governance/published/{slug}
GET /api/governance/security/alerts
GET /api/governance/security/policy
PUT /api/governance/security/policy
GET /api/governance/stats
GET /api/governance/stats/report.csv
GET /api/governance/terminals
POST /api/governance/terminals/{session_id}/flag
POST /api/governance/terminals/{session_id}/kick
GET /api/governance/usage/quotas
PUT /api/governance/usage/quotas
DELETE /api/governance/usage/quotas
GET /api/governance/usage/report.csv
GET /api/governance/usage/summary
GET /api/governance/users/{user_id}/detail
POST /api/governance/webhooks
POST /api/governance/webhooks/{wid}/delete
POST /api/governance/webhooks/{wid}/test
POST /api/governance/webhooks/{wid}/toggle
GET /api/health
GET /api/health/detail
GET /api/health/ready
GET /api/hotspots
GET /api/hotspots/deep/action-events
POST /api/hotspots/deep/card-action
GET /api/hotspots/deep/card-action
GET /api/hotspots/deep/card-payload
GET /api/hotspots/deep/explained
POST /api/hotspots/deep/seed
GET /api/hotspots/deep/seed-events
POST /api/hotspots/deep/topics
POST /api/hypotheses
GET /api/hypotheses
POST /api/hypotheses/sync-conclusions
PUT /api/hypotheses/{hypothesis_id}/expectations
POST /api/hypotheses/{hypothesis_id}/verify
GET /api/integrations/erp/health
POST /api/integrations/erp/order-event
POST /api/integrations/erp/push-conclusion
GET /api/inventory
POST /api/inventory
GET /api/inventory/alerts
POST /api/inventory/bulk-threshold
POST /api/inventory/deduct-by-order
POST /api/inventory/exports
GET /api/inventory/exports
GET /api/inventory/forecast
POST /api/inventory/forecast/purchase-draft
POST /api/inventory/import
GET /api/inventory/purchases
POST /api/inventory/purchases
PUT /api/inventory/purchases/{purchase_id}
POST /api/inventory/purchases/{purchase_id}/receive
GET /api/inventory/shipments
GET /api/inventory/stocktakes
POST /api/inventory/stocktakes
GET /api/inventory/stocktakes/{stocktake_id}
POST /api/inventory/stocktakes/{stocktake_id}/complete
PUT /api/inventory/stocktakes/{stocktake_id}/counted
GET /api/inventory/suppliers
POST /api/inventory/suppliers
PUT /api/inventory/suppliers/{supplier_id}
DELETE /api/inventory/suppliers/{supplier_id}
GET /api/inventory/transfers
POST /api/inventory/transfers
PUT /api/inventory/{sku_id}
GET /api/inventory/{sku_id}/detail
GET /api/inventory/{sku_id}/logs
POST /api/knowledge/import
GET /api/knowledge/playbooks
GET /api/knowledge/search
POST /api/listing/materials
POST /api/listing/materials/from-selection
GET /api/listing/materials/{material_id}
PUT /api/listing/materials/{material_id}
GET /api/listing/materials/{material_id}/export
GET /api/listing/materials/{material_id}/quality
POST /api/listing/materials/{material_id}/versions
POST /api/listing/quality/evaluate
POST /api/listing/rules/check
GET /api/live/events
GET /api/llm/costs
GET /api/llm/costs/{run_id}
GET /api/llm/status
POST /api/loop/analysis/start
POST /api/loop/hotspot/start
GET /api/loop/runs
GET /api/loop/runs/{run_id}
GET /api/loop/runs/{run_id}/replay
POST /api/loop/support/start
GET /api/marketing/ads/diagnosis
POST /api/marketing/ads/import
GET /api/marketing/ads/rows
GET /api/marketing/campaigns
POST /api/marketing/campaigns
GET /api/marketing/campaigns/{campaign_id}
PUT /api/marketing/campaigns/{campaign_id}
DELETE /api/marketing/campaigns/{campaign_id}
GET /api/marketing/campaigns/{campaign_id}/effect-review
GET /api/marketing/campaigns/{campaign_id}/review-data
POST /api/marketing/pricing/suggest
POST /api/marketing/promo/calc
POST /api/marketing/promo/plans
GET /api/marketing/promo/plans
GET /api/marketing/promo/plans/{plan_id}
DELETE /api/marketing/promo/plans/{plan_id}
GET /api/marketing/reference-calendar
GET /api/merchant/costs
POST /api/merchant/costs
POST /api/merchant/costs/import
DELETE /api/merchant/costs/{config_id}
GET /api/notify/callback/{platform_id}
POST /api/notify/callback/{platform_id}
GET /api/notify/deliveries
POST /api/notify/deliveries/{delivery_id}/retry
POST /api/notify/events/{kind}
GET /api/notify/inbound
GET /api/notify/platforms
PUT /api/notify/platforms/{platform_id}/config
POST /api/notify/platforms/{platform_id}/test
POST /api/notify/retries/run
GET /api/notify/rules
PUT /api/notify/rules
GET /api/office/actions
POST /api/office/actions/{action_id}/done
GET /api/office/connectors
GET /api/office/connectors/workbuddy/mcp-template
POST /api/office/connectors/{connector_id}/probe
POST /api/office/decks
GET /api/office/decks/{deck_id}/download
POST /api/office/minutes
POST /api/office/minutes/upload
POST /api/office/minutes/{minutes_id}/confirm-actions
GET /api/office/outputs
POST /api/office/outputs/{output_id}/decide
GET /api/office/outputs/{output_id}/publish-payload
GET /api/office/overview
POST /api/office/qa
GET /api/office/registry
GET /api/office/reports
POST /api/office/reports
GET /api/office/reports/{report_id}
GET /api/office/reports/{report_id}/download
POST /api/office/reports/{report_id}/outline
POST /api/office/sheets
POST /api/office/sheets/text
GET /api/office/sheets/{sheet_id}
POST /api/office/sheets/{sheet_id}/backfill
POST /api/office/tasks
GET /api/orders
POST /api/orders
GET /api/orders/adapters
POST /api/orders/anomaly-scan
POST /api/orders/batch-archive
POST /api/orders/batch-ship
POST /api/orders/export
GET /api/orders/export/history
GET /api/orders/export/{export_id}/download
POST /api/orders/import
GET /api/orders/reason-dictionary
POST /api/orders/reason-dictionary
PUT /api/orders/reason-dictionary/{code}
GET /api/orders/reason-stats
GET /api/orders/shipments
GET /api/orders/{order_id}
POST /api/orders/{order_id}/anomaly-ticket
POST /api/orders/{order_id}/notes
PUT /api/orders/{order_id}/reason
POST /api/orders/{order_id}/ship
PUT /api/orders/{order_id}/status
GET /api/overview/bootstrap
GET /api/overview/status
POST /api/pipeline/start
GET /api/pipeline/{pid}
POST /api/pipeline/{pid}/advance
POST /api/pipeline/{pid}/approve
GET /api/pipeline/{pid}/export
GET /api/platform/agents
GET /api/platform/agents/{agent_id}
PUT /api/platform/agents/{agent_id}/config
GET /api/platform/agents/{agent_id}/runs
POST /api/platform/agents/{agent_id}/try
GET /api/platform/agents/{agent_id}/versions
GET /api/platform/config-status
GET /api/platform/limits
GET /api/platform/mcp/servers
POST /api/platform/mcp/servers
GET /api/platform/mcp/servers/{server_id}
POST /api/platform/mcp/servers/{server_id}/toggle
GET /api/platform/mcp/servers/{server_id}/tools
POST /api/platform/mcp/servers/{server_id}/tools/{tool_name}/toggle
POST /api/platform/mcp/servers/{server_id}/tools/{tool_name}/try
GET /api/platform/prompts
POST /api/platform/prompts
PUT /api/platform/prompts/{prompt_id}
GET /api/platform/prompts/{prompt_id}
POST /api/platform/prompts/{prompt_id}/preview
GET /api/platform/skills
POST /api/platform/skills/import
POST /api/platform/skills/import/preview
GET /api/platform/skills/{name}
GET /api/platform/skills/{name}/logs
POST /api/platform/skills/{name}/toggle
POST /api/platform/skills/{name}/try
GET /api/platform/tools
GET /api/platform/tools/{tool_id}
GET /api/platform/tools/{tool_id}/calls
POST /api/platform/tools/{tool_id}/try
GET /api/platform/usage
GET /api/platform/workflows
GET /api/platform/workflows/{workflow_id}
POST /api/platform/workflows/{workflow_id}/trigger
GET /api/pm/action-queue
GET /api/pm/configs
PUT /api/pm/configs/{platform}
POST /api/pm/configs/{platform}/test
GET /api/pm/links
POST /api/pm/links/{link_id}/comment
POST /api/pm/links/{link_id}/station-status
POST /api/pm/links/{link_id}/sync
GET /api/pm/platforms
GET /api/pm/sync-logs
POST /api/pm/tasks/create-from-action
POST /api/pm/webhook/{platform}
GET /api/pm/webhook/{platform}
POST /api/pm/{platform}/poll
GET /api/pm/{platform}/projects
GET /api/pm/{platform}/tasks
GET /api/products
POST /api/products
GET /api/products/adapters
POST /api/products/batch-price
POST /api/products/batch-status
POST /api/products/export
GET /api/products/export/history
GET /api/products/export/{export_id}/download
POST /api/products/from-listing
POST /api/products/from-selection
POST /api/products/import
GET /api/products/price-history
GET /api/products/price-watch/proposals
POST /api/products/price-watch/proposals/{proposal_id}/approve
POST /api/products/price-watch/proposals/{proposal_id}/reject
POST /api/products/price-watch/scan
GET /api/products/{product_id}
PUT /api/products/{product_id}
POST /api/products/{product_id}/notes
POST /api/products/{product_id}/skus
PUT /api/products/{product_id}/skus/{sku_id}
GET /api/reports/daily
GET /api/reports/objects
GET /api/review/cases
POST /api/review/deep/ad-spend
POST /api/review/deep/attribution
GET /api/review/deep/attribution
GET /api/review/deep/category-review
GET /api/review/deep/conclusions
POST /api/review/deep/conclusions/approve
GET /api/review/deep/conclusions/draft
GET /api/review/deep/playbook-refs
POST /api/review/deep/predictions
GET /api/review/deep/predictions
GET /api/review/deep/weekly
POST /api/review/deep/weekly/push
GET /api/review/hit-rate
GET /api/review/hotspot-daily
GET /api/review/report
GET /api/reviews
POST /api/reviews/import
GET /api/reviews/improvements
PUT /api/reviews/{review_id}
POST /api/reviews/{review_id}/improve-suggestion
POST /api/sales/import
GET /api/sales/records
GET /api/sales/summary
POST /api/selection/analyze
POST /api/selection/deep/bundle
POST /api/selection/deep/compare
POST /api/selection/deep/distribution
GET /api/selection/deep/history
POST /api/selection/deep/sensitivity
POST /api/selection/profit
GET /api/skills
GET /api/skills/{name}
POST /api/skills/{name}/eval
GET /api/sources
POST /api/sources/import
POST /api/sources/refresh
GET /api/support/channels
POST /api/support/deep/batch-decide
GET /api/support/deep/category-stats
GET /api/support/deep/escalations
POST /api/support/deep/escalations/scan
GET /api/support/deep/overview
POST /api/support/deep/similar
GET /api/support/deep/tickets/{tid}
GET /api/support/deep/tickets/{tid}/buyer-profile
POST /api/support/deep/tickets/{tid}/recategorize
POST /api/support/deep/tickets/{tid}/reuse
GET /api/support/deep/tickets/{tid}/similar
GET /api/support/deep/tickets/{tid}/timeline
POST /api/support/import
GET /api/support/policies
POST /api/support/policies
GET /api/support/policies/{policy_id}
PUT /api/support/policies/{policy_id}
DELETE /api/support/policies/{policy_id}
GET /api/support/policies/{policy_id}/versions
GET /api/support/sla
GET /api/support/tickets
POST /api/support/tickets/{tid}/approve
POST /api/support/tickets/{tid}/confirm-sent
GET /api/support/tickets/{tid}/copy-text
POST /api/support/tickets/{tid}/reject
POST /api/support/tickets/{tid}/resolve
POST /api/support/triage
GET /api/taskcenter/connectors
POST /api/taskcenter/connectors/{kind}/{connector_id}/test
GET /api/taskcenter/events
GET /api/taskcenter/im/bindings
POST /api/taskcenter/im/bindings
PATCH /api/taskcenter/im/bindings/{binding_id}
DELETE /api/taskcenter/im/bindings/{binding_id}
POST /api/taskcenter/im/callback/{platform}
GET /api/taskcenter/im/events
GET /api/taskcenter/im/outbox
GET /api/taskcenter/im/platforms
POST /api/taskcenter/im/simulate
GET /api/taskcenter/overview
POST /api/taskcenter/route-preview
GET /api/taskcenter/schedules
POST /api/taskcenter/schedules
GET /api/taskcenter/schedules/runs/{run_id}/replay
PATCH /api/taskcenter/schedules/{schedule_id}
DELETE /api/taskcenter/schedules/{schedule_id}
POST /api/taskcenter/schedules/{schedule_id}/run-now
GET /api/taskcenter/schedules/{schedule_id}/runs
POST /api/taskcenter/schedules/{schedule_id}/toggle
GET /api/taskcenter/skills
POST /api/taskcenter/skills/import
GET /api/taskcenter/skills/imports
POST /api/taskcenter/skills/imports/{import_id}/decide
POST /api/taskcenter/skills/{name}/toggle
POST /api/taskcenter/skills/{name}/trial
GET /api/taskcenter/suites
POST /api/taskcenter/suites
PATCH /api/taskcenter/suites/{suite_id}
DELETE /api/taskcenter/suites/{suite_id}
POST /api/taskcenter/suites/{suite_id}/toggle
GET /api/taskcenter/tasks
POST /api/taskcenter/tasks
GET /api/taskcenter/tasks/{task_id}
POST /api/taskcenter/tasks/{task_id}/decide
GET /api/taskcenter/templates
GET /api/team/agents/{agent_id}/workbench
GET /api/team/approvals
POST /api/team/approvals/batch-decide
GET /api/team/channels
GET /api/team/graph
GET /api/team/overview
GET /api/team/pipelines
POST /api/team/proposals/{proposal_id}/ignore
GET /api/team/resident/{domain}
POST /api/team/run
GET /api/team/running
GET /api/team/runs
GET /api/team/runs/{run_id}
GET /api/team/runs/{run_id}/replay
POST /api/team/runs/{run_id}/resume
POST /api/team/supervisor/today
GET /api/team/supervisor/todos
POST /api/team/supervisor/todos/{todo_id}/approve
POST /api/team/supervisor/todos/{todo_id}/reject
GET /api/versioning/approvals
POST /api/versioning/approvals/{approval_id}/decide
GET /api/versioning/assets
GET /api/versioning/assets/{asset_type}/{asset_id}
POST /api/versioning/assets/{asset_type}/{asset_id}/rollback
POST /api/versioning/assets/{asset_type}/{asset_id}/versions
GET /api/versioning/diff
GET /api/versioning/runs/{run_id}/versions
POST /api/versioning/sync
GET /api/versioning/types
PUT /api/versioning/versions/{version_id}
POST /api/versioning/versions/{version_id}/submit
GET /api/watchlist
POST /api/watchlist
DELETE /api/watchlist/{item_id}
GET /app-shell
```

## 附录 B：`{"detail":…}` 格式端点（67，见 F11）

```
DELETE /api/customers/{key}/tags
DELETE /api/marketing/campaigns/{campaign_id}
DELETE /api/marketing/promo/plans/{plan_id}
DELETE /api/watchlist/{item_id}
GET /api/automation/push-status
GET /api/customers/{key}
GET /api/exports/{export_id}/download
GET /api/hotspots/deep/card-action
GET /api/inventory/stocktakes/{stocktake_id}
GET /api/inventory/{sku_id}/detail
GET /api/inventory/{sku_id}/logs
GET /api/marketing/campaigns/{campaign_id}
GET /api/marketing/campaigns/{campaign_id}/effect-review
GET /api/marketing/campaigns/{campaign_id}/review-data
GET /api/marketing/promo/plans/{plan_id}
GET /api/orders/export/{export_id}/download
GET /api/orders/{order_id}
GET /api/products/export/{export_id}/download
GET /api/products/{product_id}
GET /api/selection/deep/history
POST /api/admin/model-providers/test
POST /api/alerts/{alert_id}/to-todo
POST /api/cases/{case_id}/outcome
POST /api/customers/{key}/notes
POST /api/customers/{key}/tags
POST /api/hotspots/deep/card-action
POST /api/hypotheses
POST /api/hypotheses/{hypothesis_id}/verify
POST /api/integrations/erp/push-conclusion
POST /api/inventory/bulk-threshold
POST /api/inventory/forecast/purchase-draft
POST /api/inventory/purchases
POST /api/inventory/transfers
POST /api/marketing/ads/import
POST /api/marketing/campaigns
POST /api/marketing/pricing/suggest
POST /api/marketing/promo/plans
POST /api/orders/batch-archive
POST /api/orders/batch-ship
POST /api/orders/{order_id}/anomaly-ticket
POST /api/orders/{order_id}/notes
POST /api/orders/{order_id}/ship
POST /api/products
POST /api/products/batch-price
POST /api/products/from-listing
POST /api/products/from-selection
POST /api/products/import
POST /api/products/price-watch/proposals/{proposal_id}/approve
POST /api/products/price-watch/proposals/{proposal_id}/reject
POST /api/products/{product_id}/notes
POST /api/products/{product_id}/skus
POST /api/review/deep/conclusions/approve
POST /api/reviews/import
POST /api/reviews/{review_id}/improve-suggestion
POST /api/selection/deep/compare
POST /api/team/approvals/batch-decide
POST /api/watchlist
PUT /api/alerts/{alert_id}/ack
PUT /api/hypotheses/{hypothesis_id}/expectations
PUT /api/inventory/purchases/{purchase_id}
PUT /api/marketing/campaigns/{campaign_id}
PUT /api/orders/reason-dictionary/{code}
PUT /api/orders/{order_id}/reason
PUT /api/orders/{order_id}/status
PUT /api/products/{product_id}
PUT /api/products/{product_id}/skus/{sku_id}
PUT /api/reviews/{review_id}
```

## 附录 C：复现环境

- 启动：`COMMERCEPILOT_DB_PATH=/tmp/cp-bugsweep-1.db ADMIN_USERNAME/ADMIN_PASSWORD/OWNER_USERNAME/OWNER_PASSWORD/JWT_SECRET=<探活专用> MUSE_BRIDGE=0 .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18001`（cwd=backend/）
- 账号：探活专用 admin/owner/operator（口令未写入本报告）；operator 由 admin 经 `POST /api/auth/users` 创建
- 探活后实例保留运行于 18001 供协调者复现，临时 DB 与日志在 /tmp（cp-bugsweep-1.db / cp-bugsweep-1.log）；复现 F1 需先以 admin 调 `POST /api/sources/refresh` 拉真实源（或直接查 DB evidence 表 likes 字段类型）
- 本线未修改任何仓库代码（仅新增本报告文件），未触碰 README、observability/Langfuse、前端
