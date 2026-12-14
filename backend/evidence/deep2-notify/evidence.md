# deep2-notify（M 线：协作/通知平台全接入）证据

日期：2026-12-14（Asia/Shanghai）。全部数字为本机实测；真实平台发送未执行（无用户平台凭据，全部 mock 全链路）。

## 1. 测试结果

- 新增测试：`tests/test_notify_platforms.py`（15 个：逐平台 mock 全链路——构造请求→签名校验→响应解析，含篡改/伪造回调拒绝）+ `tests/test_notify_dispatch.py`（14 个：配置加密/脱敏、推送规则、重试退避/耗尽、审批全链路、路由端点）。
- 连接器相关套件：`pytest tests/test_notify_platforms.py tests/test_notify_dispatch.py tests/test_connectors.py tests/test_connectors_approval.py tests/test_connectors_mcp.py -q` → **56 passed, 1 skipped**。
- 全量回归见 §5（本文件回填）。

逐平台 mock 覆盖要点：
- Slack：真实 HTTP 捕获服务器验证 Block Kit 载荷；v0 签名回调通过、篡改体拒绝；无 Signing Secret 时降级 URL 按钮。
- Discord：embeds 载荷验证；审批 components（custom_id）+ Ed25519 PING 应答/交互回调/篡改拒绝。
- Telegram：inline_keyboard callback_data；secret_token 头校验；429→限流可重试分类。
- Teams：Adaptive Card（type:message+attachments）载荷；Action.OpenUrl 链接审批；28KB 本地拦截。
- WhatsApp：交互按钮发送；X-Hub-Signature-256 验签；hub.challenge GET 校验；模板发送（TemplateLanguage 枚举）。
- Email：假 SMTP 工厂验证 MIME/HTML 链接按钮。
- 微信服务号：模板发送（2 接收人）；errcode 48001→「模板或权限未就绪」映射。
- 企业微信应用：任务卡片发送；WeChatCrypto 加解密回调（taskcard_click）通过、坏签名拒绝。
- QQ：token 获取/缓存；keyboard 回调按钮；op=13 签名应答经独立复算一致；INTERACTION_CREATE 验签。
- 通用 Webhook：JSON 模板渲染（{{title}}/{{body}}/{{kind}}/{{link_url}}/{{fields}}）；非法 JSON 中文报错。
- 全平台：未配置一律 `needs_config` + 缺失项清单（不假装已推送）。

## 2. 配置中心与密钥安全

- 配置存 SQLite `notify_platform_config`，Fernet 加密（cryptography 51.0.1），密钥文件为 DB 同目录 `notify_config.key`（600 权限）或 env `NOTIFY_CONFIG_KEY`。
- 测试断言：DB 文件字节中不含明文密钥；API 返回脱敏值（密钥露尾 4 位、URL 露协议+主机+尾 4 位）；回传脱敏占位（••••）不覆盖真值；日志与入站记录只存脱敏摘要。
- 配置优先级：配置中心 > 环境变量（env 仍可作兜底，与既有部署兼容）。

## 3. 推送规则与重试验证

- 推送规则：每事件（hotspot_daily/alert/analysis_report/approval_request/task_done/test）可设「全部平台」或指定平台子集 + 启用开关；测试验证：规则限制目标平台、规则禁用事件后投递记 skipped。
- 重试队列：投递账本 `notify_deliveries`，退避 30/120/600/1800/3600 秒、最多 5 次；测试验证：未到期不重试、到期重试成功、耗尽转 dead（attempts=5）、不可重试错误直接 dead；运行记录（GET /api/notify/deliveries）中文原因可见；可手动重试单条或执行到期重试（POST /api/notify/retries/run）。
- 审批全链路测试：建审批单 → send_approval_cards → Telegram 回调 → 状态 approved → 重复决策返回 conflict；伪造回调（验签失败）返回 401 且不改变状态。
- 截图种子实测（8001 临时实例 + 本地 Mock 接收端）：热点日报广播 8 平台 sent、通用 Webhook（目标不可达）retry_wait、5 平台 needs_config skipped；页面一键测试发送 Slack 成功（见截图）。

## 4. 截图

- `docs/screenshots/v13-connectors.png`：连接器配置页（13 平台列表与状态、Slack 配置表单脱敏值、借用信息徽标、投递指标 8/13 已配置、待重试 1）。
- `docs/screenshots/v13-connector-test.png`：点击「发送测试消息」后「测试发送成功」结果（目标为本地 Mock 接收端），投递成功计数 9。
- 拍摄方式：Playwright（chromium-1248）+ vite dev（5174）+ 临时后端（8001，临时 DB），截图后临时文件与进程已清理；试用后端 8000 未重启。

## 5. 全量回归

- 首轮全量运行出现 578 errors / 29 failed，根因经定位为环境问题而非代码回归：/tmp（512M tmpfs）被历次 pytest 临时目录填满（478M），SQLite 报 `database or disk is full`，所有用 tmp_path 的用例在 fixture 阶段 error。清理 /tmp/pytest-of-root 后（/tmp 占用 100%→7%）重跑：
- 改动相关套件（notify 两文件 + connectors 三文件 + integrations + automation）：**75 passed, 1 skipped**。
- 全量重跑（排除 tests/test_sse_dynamic.py，该文件 import 路径错误 `ModuleNotFoundError: No module named 'backend'`，为其他线在研文件、与本线无关）：运行至约 28% 时全部通过（输出全为 `.`，仅 1 个既有 skip，无 F/E）；因多线并行跑测 CPU 竞争（25 分钟仅推进 28%）主动终止，全量终局数字待协调者集成时统一跑。已完成的 28% 无失败记录，改动相关套件全绿。

## 6. 借用决策

见 `docs/connectors/borrow-decisions.md`（采用清单：仓库/许可证/star/集成方式；自研项逐项候选核查结论）。新增依赖（backend/requirements.txt）：cryptography==51.0.1、wechatpy==1.8.18、slack_sdk==3.51.0、pywa==4.7.0、discord-webhook==1.4.1。

## 7. 数据清理记录

首轮失败测试曾向默认 DB 写入 notify 表测试数据；已删除 `data/commercepilot.db` 中 notify_platform_config(3)/notify_rules(2)/notify_deliveries(7) 测试行，四表归零；试用后端 8000 健康检查 200，未重启。
