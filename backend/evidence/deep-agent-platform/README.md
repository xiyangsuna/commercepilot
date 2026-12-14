# deep-agent-platform 验收证据

生成方式：临时库启动真实 FastAPI app，经 /api/platform/ 接口真实调用（证据脚本输出 evidence.json）。

## MCP 一致性对照（端点工具清单 vs 后端注册表）
- 内置工具服务：端点 7 个工具 vs LOCAL_TOOLS 7 个，一致：True
- 连接器工具服务：端点 9 个 vs MCP_TOOL_DESCRIPTORS 9 个，一致：True
- 国内 MCP 注册表：open-meteo-weather 一致=True; amap-maps-mcp 一致=True; kuaidi100-mcp 一致=True; qweather 一致=True
- 服务器总数：9（状态见 evidence.json，未配置密钥的诚实为 needs_key/needs_config）

## 工具试调用（真实执行）
- calc_profit(100/40) 毛利率：0.32
- triage_ticket 退货文本分类：return
- search_hotspots 返回：3 条
- 高德 maps_text_search（无 key）：接口状态 needs_config，本地执行器诚实返回 needs_key

## Skill 试运行（真实执行）
- support-returns 评估：3/3 通过（通过率 1.0）
- selection-scoring 单样例毛利率：0.33
- 执行日志：2 条，事件类型 ['skill_run', 'tool_audit']

## 工具目录真实统计
- 工具总数：26
- 有调用记录的工具：{"search_hotspots": {"call_count": 1, "error_rate": 0.0, "avg_latency_ms": 5.0, "health": "healthy"}, "calc_profit": {"call_count": 2, "error_rate": 0.0, "avg_latency_ms": 2.5, "health": "healthy"}, "triage_ticket": {"call_count": 1, "error_rate": 0.0, "avg_latency_ms": 2.0, "health": "healthy"}, "query_connector_status": {"call_count": 1, "error_rate": 0.0, "avg_latency_ms": 3.0, "health": "healthy"}, "query_amap_poi": {"call_count": 1, "error_rate": 0.0, "avg_latency_ms": 4.0, "health": "healthy"}}
- calc_profit 调用审计：2 条，结果 ['ok', 'ok']
- 无记录工具标 0 并注明「暂无调用记录」：21 个

## Agent 团队
- 名册：Supervisor, Scout, Trend, Brand, Selector, Support, Reporter, Listing, Launch, Critic, Knowledge
- Selector 配置后白名单：['calc_profit', 'analyze_selection']
- Supervisor 运行记录：8 条（来自 trace_events）

## Prompt 预览
- 渲染片段：你是选品分析专家。针对关键词「宠物用品」（市场：both，预算 ¥10000），基于五维评分（需求/竞争/利润/趋势/风险）给出 Go/Watch/No-Go 结论：利润必须用确定性模型计算，样本不足时下调置信度并明示缺口，不许口头估算毛利
- LLM 试运行：False（LLM 未配置：仅渲染预览，未试运行（配置 LLM 后可试运行））

## 工作流触发
- 客服闭环巡检：{'status': 'success', 'pending_approval': 10}
- 热点日报：{'status': 'success', 'log_id': 2}

## 自定义 MCP 与 Skill 导入
- 自定义服务器：evidence-custom-mcp（密钥字段只保存 env 变量名（env_names），密钥值由部署环境注入，不落库、不回显）
- 导入技能试运行：3/3 通过
