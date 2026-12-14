# Change: 第二轮深度优化 N 线 — 内置办公能力包（对接千问办公/豆包工作/WorkBuddy 能力）

## Why

千问办公、豆包工作、WorkBuddy 已把「一句话交付可编辑 Office 文件」做成办公 Agent 的标配：文档/报告、表格分析、PPT、会议纪要、知识库问答、自主任务执行。CommercePilot 已有九域真实数据、知识库 RAG、自主循环引擎与待批准集合，但缺少把这些数据一键变成可交付办公文件、并把外部表格/会议文本回流站内的办公层。商家做周报、选品汇报、复盘仍需手工搬数据。本变更在站内内置「办公能力包」，与电商域打通，数字全部溯源站内真实数据；无 LLM key 时规则版诚实标注边界。

## What Changes

- 调研：三者能力清单逐项核实官方页面/文档，落 docs/office-capabilities.md（核实日期 2026-12-14，查不到标未核实）；借用决策每项一行（采用方案/仓库链接/许可证/结论）。
- 报告生成：经营周报、选品分析报告、复盘报告一键生成 Markdown/Word/PDF 可下载文件，数字来自站内真实数据（销售/订单/商品/库存/客户/复盘），报告内注明数据来源与生成时间；Word 借 python-docx、PDF 借 reportlab，不自研渲染。
- 表格分析：上传订单/库存/竞品 CSV/XLSX（openpyxl 读 XLSX）→ 清洗（去空行、数值清洗、重复标注）、透视汇总、异常标注、图表建议；回填走现有导入路径（订单 import_orders_csv、库存 import_inventory_csv、销售 import 销售记录）且须人工确认后才执行。
- PPT 生成：报告大纲先确认（可编辑）→ 生成 .pptx（python-pptx），含标题页、要点页与数据页。
- 会议纪要：粘贴/上传文本 → 规则提取决议、待办、负责人、截止时间；待办经人工确认转站内行动队列（office_actions 表，状态 pending→done）。
- 办公问答助手：基于站内知识库（knowledge.search 多路检索）+ 站内数据快照问答，回答引用来源（playbook 标题/来源、数据口径）；无命中时明示无依据，不编造。
- 任务执行：办公类任务（整理资料/生成文案/数据核对）复用 LoopEngine 的 run_loop_custom 只读入口（自定义工具集），产出进待批准集合（office_outputs pending，人工批准/驳回）。
- 外部对接：三者有官方 API/MCP 的做连接器配置（needs_config 明示，配置即用）；无官方接口的只做能力对齐不爬取，并写明结论。
- 前端 OfficePack.tsx：六项能力工作台（报告/表格/PPT/纪要/问答/任务+待批准+连接器状态），导航接入由协调者合并。
- 验收：每项能力用临时 DB 种子数据真实跑通，生成文件可打开、数字与站内一致；截图 v13-office.png、v13-office-report.png（8001 临时实例）。

## Impact

- Affected specs: office-pack（新）
- Affected code: backend/app/services/office_*.py（新）、backend/app/office_router.py（新，注册由协调者合并）、backend/tests/test_office_*.py（新）、frontend/src/components/OfficePack.tsx（新）、docs/office-capabilities.md（新）、docs/screenshots/v13-office*.png、backend/evidence/deep2-office/、backend/requirements.txt（新增 python-docx/python-pptx/reportlab/openpyxl）
- 约束：试用 8000 不重启；零异常外抛（中文友好文案）；数字只写实测；不推送 GitHub；禁止改 main.py、LoopEngine、其他业务模块、README。
