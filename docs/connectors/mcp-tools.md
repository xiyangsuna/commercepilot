# MCP 工具与国内 MCP 清单

## 连接器 MCP 工具（本系统注册）

工具经工具健壮性层执行：超时 15s、退避重试 2 次、写工具幂等去重、
权限域校验、tool_audit 审计。工具定义单一来源：
`backend/app/connectors/mcp_tools.py`（MCP_TOOL_DESCRIPTORS 含
inputSchema，build_connector_tool_specs 产出 ToolSpec）。

| 工具 | 类别 | 权限域 | 幂等 | 说明 |
|---|---|---|---|---|
| send_dingtalk_card | 执行 | Supervisor/Reporter/Support | 是 | 钉钉消息卡片 |
| send_feishu_card | 执行 | Supervisor/Reporter/Support | 是 | 飞书交互卡片 |
| send_wecom_message | 执行 | Supervisor/Reporter/Support | 是 | 企业微信 markdown |
| send_webhook_message | 执行 | Supervisor/Reporter/Support | 是 | 通用 webhook |
| request_approval | 协作 | Supervisor/Support/Selector | 是 | 建审批单并发卡 |
| query_connector_status | 感知 | 全部专家 Agent | 否 | 连接器与国内 MCP 状态 |
| query_weather | 感知 | 全部专家 Agent | 否 | Open-Meteo 天气（真实数据） |
| query_amap_poi | 感知 | 全部专家 Agent | 否 | 高德 POI（需 key） |
| query_express | 感知 | 全部专家 Agent | 否 | 快递轨迹（需 key） |

## 国内 MCP/连接器注册表（真实验证状态）

状态由 `GET /api/connectors/status` 的 domestic_mcp 段实时给出；
下表为 2026-12-13 实测结论。

| 服务 | 状态 | 接入方式 | 申请/说明 |
|---|---|---|---|
| Open-Meteo 天气 | **connected**（免密钥实测） | REST 封装为 query_weather 工具 | 免注册；2026-12-13 实测杭州 11.2°C 小雨、地理编码正常；CC BY 4.0 |
| 高德地图 MCP（官方） | needs_key | Streamable HTTP `https://mcp.amap.com/mcp?key=` 或 stdio `@amap/amap-maps-mcp-server` | 高德开放平台注册开发者 → 创建应用 → 添加「Web 服务」Key（env `AMAP_MAPS_API_KEY`）；实测无 key 返回 INVALID_USER_KEY，MCP 端点可达 |
| 快递100 MCP（官方） | needs_key | Streamable/SSE `https://api.kuaidi100.com/mcp/streamable?key=` 或 stdio `uvx kuaidi100-mcp` | 快递100 API 开放平台注册取授权 Key（env `KUAIDI100_API_KEY`），有免费额度；工具 query_trace/estimate_time/estimate_price |
| 和风天气 | needs_key | REST `devapi.qweather.com` | 和风开发平台注册取 Key（env `QWEATHER_API_KEY`），免费订阅有额度；与 Open-Meteo 互为备选 |

电商场景映射：天气 → 选品季节性与物流时效提示；高德 POI/路线 →
线下门店与仓配选址分析；快递轨迹 → 客服 order_status 工单的真实
轨迹供给（当前客服草稿为政策模板，接 key 后可注入真实轨迹）。

## 已有 MCP 数据源（v0.1-v0.3）

cn-ecommerce-search（Shopme）、Sorftime、ZooData 的状态见
[docs/data-sources.md](../data-sources.md)，与本清单同一诚实口径：
未配 key 明示 needs_key，不声称已接通。
