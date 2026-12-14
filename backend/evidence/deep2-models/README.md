# deep2-models（L 线）验收证据

核实日期：2026-12-14。所有数字为实测；未使用任何真实 API Key（探活与截图均用假 key）。

## 1. 桥接真调用（bridge-real-call.json）
- 路径：LLMClient(provider=muse_bridge) → muse_bridge 文件队列 req/ → 工作者写 resp/ → done/ 归档 → LLMClient 解析返回。
- 结果：content=`{"ok": true, "scene": "model-providers-evidence"}`，gateway=muse-bridge，calls=1，latency_ms=2015，cost 0（桥接不计费）。
- 诚实说明：本次回环中工作者一侧由执行者本人按桥接协议写回 resp 文件（生产环境该角色由 Muse 定时工作者承担）；队列提交/等待/归档/解析均为真实代码路径，非 mock 传输。

## 2. 真实探活失败分类（probe-real-failure.json）
每家至多 1 次失败探活（假 key `sk-invalid-probe-key-0000`）：
- DeepSeek：HTTP 401 → `auth_invalid`（密钥无效），7862ms。
- OpenAI：HTTP 401 → `auth_invalid`（密钥无效），13486ms。
- Ollama（本地未启动）：Connection refused → `network`（网络不通）。
- 探活详情中的 key 片段为服务商自身脱敏回显（`****0000`），完整假 key 已被 scrub 脱敏，不落证据。
- 探活传输修复记录：环境 NO_PROXY 含 `[::1]` 导致 httpx 构造即抛 InvalidURL，已在 test_connection 内回退为显式代理 + SSL_CERT_FILE 校验（见 model_providers.py 注释）。

## 3. 密钥安全（实测 2026-12-14）
- 保存假 key `sk-evidence-fake-9999` 后：状态接口仅回显 `••••9999`；配置文件 `model_providers.json` 权限 600；文件内为 `fernet:` 密文，grep 明文串为空。
- 仓库/证据 grep：`sk-testkey-7777`、`sk-invalid-probe-key-0000`、`sk-screenshot-demo-1234` 在 backend/app、frontend/src、docs、backend/evidence/deep2-models 中均无命中（测试文件内仅有 sk-testkey-7777 假串，属测试夹具）。
- 加密：Fernet（cryptography 51.0.1）；密钥文件 `.model_providers.key` 权限 600 或 env `MODEL_CONFIG_ENCRYPTION_KEY`；cryptography 不可用时降级 base64 并在状态中明示。

## 4. 测试
- `tests/test_model_providers.py`：25 passed（预设完整性 26 家/72 模型、LiteLLM 前缀映射、脱敏、加密落盘+600、env 优先、mock 探活成功/模型不在目录、7 类错误分类、场景路由解析、llm_config(scene)+LLMClient(scene)、成本归集、路由端点权限）。
- 回归：`tests/test_enterprise_llm_listing.py` + `tests/test_analysis.py`：34 passed。
- 前端：`npx tsc -b` exit 0。

## 5. 截图
- `docs/screenshots/v13-model-providers.png`：模型配置页（26 预设、生效模式、场景路由、成本归集；DeepSeek 已配置脱敏 `••••1234`）。
- `docs/screenshots/v13-model-test.png`：一键连接测试真实结果——DeepSeek 假 key → 「连接失败：密钥无效（5047ms）」+ 中文恢复动作 + 脱敏详情。
- 拍摄方式：8001 临时后端（实际使用 18099，因 8001/8002 被并行实例占用）+ 临时 DB + /tmp 包装脚本 include model_providers_router（未改 main.py）；前端经 /tmp harness 挂载 ModelProvidersAdmin（导航未合并前临时挂载，样式管线复用仓库 tailwind/postcss 配置）。

## 6. 遗留/诚实标注
- 云凭证类（Bedrock/Vertex）探活只做凭证存在性检查，不发真实请求；无云凭证环境时状态显示未配置。
- Claude Code CLI 桥接默认关；本机未装 `claude` CLI 时连接测试返回「未配置」指引（未做真实 CLI 调用验证，属可选路径）。
- 部分厂商计费细节为二手整理页来源，已在 docs/model-providers.md 逐家标注；混元精确模型 ID、LM Studio 结构化全量支持标「未核实」。
