# Freefall 连接器（桌面电脑操作）

把 [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall)
（MIT，Skydive 开源平替：语音+屏幕电脑操作 Agent）以 MCP 协议接入
CommercePilot 工具注册表：Agent 可经同一工具网关看屏幕、在授权
应用内点击/输入/滚动/按键，写动作一律经人工审批并留截图证据。

集成方式为**协议接入**：CommercePilot 只做 MCP 客户端
（`backend/app/connectors/freefall_connector.py`），不复制 Freefall
源码、不运行其安装脚本/桌面二进制。Freefall 由你在自己的 Mac 上
自行安装与启动。

## 安装与启动（用户自行操作）

Freefall 是 macOS 14+ 桌面应用。官方安装方式（二选一）：

1. Homebrew：`brew install --cask walidboulanouar/freefall/freefall`
2. 从源码构建：克隆 GitHub 仓库 `walidboulanouar/freefall`，按其
   README 构建（需 Command Line Tools，应用未签名/未公证）。

装好后：

1. 打开 Freefall 应用，授予**屏幕录制**与**辅助功能**权限；
2. 在 Freefall 内配置模型 provider（或在 CommercePilot 管理端用
   planner/decider 映射，见下）；
3. 启动 MCP server（二选一）：
   - **stdio**（CommercePilot 后端与 Freefall 同机时）：管理端填启动
     命令 `freefall mcp`，连接器以子进程方式拉起（无 shell）；
   - **HTTP**：先生成令牌 `openssl rand -hex 32`，以环境变量
     `FREEFALL_MCP_TOKEN=<令牌>` 启动
     `freefall mcp --http 127.0.0.1:8766`；CommercePilot 后端环境
     设置同名 `FREEFALL_MCP_TOKEN`，管理端填地址
     `http://127.0.0.1:8766/mcp`。HTTP 只允许本机回环地址。

## 管理端配置

管理后台 → Agent 平台 → 运行治理 → **Freefall 连接器**：

| 配置 | 说明 |
|---|---|
| 启用开关 | 关闭后连接器状态为 disabled，工具返回 needs_config |
| 传输方式 | stdio（启动命令）/ HTTP（本机地址 + 令牌） |
| 启动命令 / MCP 地址 | stdio 默认 `freefall mcp`；含 shell 元字符或安装类命令会被拒绝 |
| 默认模式 / 允许模式 | dry-run / background / drive / guide；drive 须同时开启「允许 drive」且 Freefall 应用端同意 |
| 授权应用白名单 | 仅这些应用可被桌面写动作操作；为空时写动作全部拒绝 |
| 域名白名单 | 浏览器类应用须声明目标域名且在白名单内 |
| 规划/决策模型 | 映射 Freefall 的 provider（planner）/ decider（`vendor:model`），留空用 Freefall 自身配置 |
| 风险地板 | 桌面写动作的风险下限（只升不降） |
| 超时 | 单次 MCP 请求超时 2–120s |

配置落库带版本与历史（`admin_governance_config` 的
`freefall_connector` 键），变更只影响新运行。保存后点「测试连接」
真实探活（initialize + tools/list）。

等价环境变量（管理端未保存时生效）：`FREEFALL_ENABLED`、
`FREEFALL_TRANSPORT`、`FREEFALL_MCP_COMMAND`、`FREEFALL_MCP_URL`、
`FREEFALL_MCP_TOKEN`（仅 env，不落库）、`FREEFALL_DEFAULT_MODE`、
`FREEFALL_ALLOWED_MODES`、`FREEFALL_ALLOW_DRIVE`、
`FREEFALL_APP_ALLOWLIST`、`FREEFALL_DOMAIN_ALLOWLIST`、
`FREEFALL_PLANNER_MODEL`、`FREEFALL_DECIDER_MODEL`、
`FREEFALL_RISK_FLOOR`、`FREEFALL_TIMEOUT_S`、`FREEFALL_EVIDENCE_DIR`。

## 工具面

| 工具 | 分级 | 映射的 Freefall MCP 工具 |
|---|---|---|
| `freefall.health` | read | 健康检查（initialize + tools/list） |
| `freefall.observe` | read | `freefall_observe`（帧+mode/label/任务，截图落证据） |
| `freefall.preview` | read | 结构化动作 dry-run 预览（零 act 调用） |
| `freefall.act` | commit·须批准 | `freefall_act`（结构化动作→行命令：click/double_click/move/drag/scroll/type/press/hold/release/wait/元素 #N/open_app/point/inspect） |
| `freefall.point` | commit·须批准 | `freefall_point`（单步鼠标动作交指针车道） |
| `freefall.run_task` | commit·须批准 | `freefall_run_task`（planner/decider 按管理端映射） |
| `freefall.task_status` / `freefall.tasks` | read | `freefall_task_status` / `freefall_tasks` |
| `freefall.decide` | read | `freefall_decide`（predicate/choice/score，只判断不动作） |
| `freefall.stop` | draft·免审批 | `freefall_stop`（安全动作立即执行） |
| `freefall.set_mode` | commit·须批准 | `freefall_set_mode` |

## 安全模型

- **审批不可绕**：`act/run_task/point/set_mode` 为 commit +
  `approval_required`，经 `tools_robust` 网关执行；未批准网关直接
  拒绝。经 CommercePilot MCP server 对外暴露时同样先落待审批。
- **白名单**：写动作须声明目标 `app` 且在应用白名单内；浏览器类
  应用须声明 `domain` 且在域名白名单内；`open_app` 目标必须在
  白名单内；Freefall 当前模式不在允许模式内时拒绝。
- **dry-run 预览**：`freefall.preview` 与 `dry_run=true` 只产计划
  （行命令掩码版 + 预期效果 + 回滚方式 + 动作前帧），零 act 调用；
  type 输入明文不入预览/结果（只记长度）。
- **截图证据必存**：observe 与写动作前后帧落
  `FREEFALL_EVIDENCE_DIR`（默认 `backend/data/freefall_evidence`），
  带 sha256 哈希链与帧序号，关联 run/tool_call。
- **取消**：运行取消令牌触发时 best-effort 调用 `freefall_stop`，
  写动作前复检，迟到不写。
- **无任意命令通道**：工具面仅限 Freefall MCP 暴露的动作，且只
  经结构化白名单动作生成行命令（不生成 say/copy/绘图等动词）；
  启动命令禁止 shell 元字符与安装/下载类命令。
- **双重安全门**：Freefall 自身安全门（发送/删除/付款/密码前
  确认、dry-run 模式）继续生效，与本项目审批门叠加。

## needs_config 诚实态

未安装/未配置/不可达时：`freefall.health` 与
`GET /api/connectors/freefall/status` 返回 `needs_config` /
`unreachable` 并附安装指引；工具调用返回 needs_config 错误，不
假成功。运营端连接器状态总览（`query_connector_status` /
`/api/connectors/status`）同步可见 Freefall 状态。

## 联调与限制

- 真实联调条件：Mac 安装 Freefall 并启动 MCP 后，在管理端填
  `freefall mcp`（同机）或 HTTP 地址 + 令牌，保存后测试连接为
  connected 即可；drive 模式还需 Freefall 应用端同意。
- 自动化测试以协议级假 MCP server 覆盖全链路（注册→健康→配置
  版本→dry-run→审批→执行→证据），见
  `backend/tests/test_freefall_connector.py`。
- Freefall 仅 macOS 14+；CommercePilot 后端不在 Mac 上时用 HTTP
  方式仍需后端能访问 Mac 本机回环（同机部署或隧道），连接器拒绝
  非回环地址。
- 坐标为 Freefall 帧的 JPEG 像素坐标；元素操作（`#N`）依赖
  Freefall 的无障碍元素表，元素变化后应先 `freefall.observe`
  再动作。
- 桌面动作无自动回滚：靠前后帧证据 + 应用内撤销/人工改回对账。
