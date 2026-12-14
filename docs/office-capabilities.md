# 办公能力矩阵：千问办公 / 豆包工作 / WorkBuddy 与 CommercePilot 内置办公能力包

核实日期：2026-12-14。方法：官方页面/官方文档优先，第三方测评仅作旁证并标注；查不到的标「未核实」，不推测补齐。

## 一、三者能力清单（逐项核实）

### 千问办公（QwenWork，阿里）

- 定位：一站式 AI 办公平台，「不止于对话，更注重交付」——一句话完成数据分析、PPT 生成、视频剪辑、网页搭建，直接获得可用成果；覆盖桌面端、网页端，深度接入钉钉生态（来源：阿里云开发者社区千问办公介绍文，见文末来源 [1][2]）。
- 文档生成与改写：按提纲生成方案/周报/总结/对外文案，已有文档改写/扩写/精简/换语气，输出保留标题层级与表格结构 [1]。
- 表格与数据处理：自然语言转表格结构与公式，汇总/分类/透视/条件格式；读入已有表格清洗、比对、生成结论 [1]。
- 演示文稿生成：按主题生成大纲、页面结构、配图与排版，输出可直接演示初稿 [1]。
- 会议与语音处理：录音转写、发言人区分、要点提炼、待办抽取，输出结构化会议纪要 [1]。
- 知识库问答：上传企业文档构建私有知识库，提问优先检索内部资料，回答带出处 [1]。
- 产物形态：可编辑 Office 文件（WDOC/PPTX/XLSX）与 HTML 网页；企业 IM 内生成/编辑/分发文档表格、创建会议邀约、生成纪要（来源：发布报道转述官网与阿里云帮助中心 [3]，细节以官网为准）。
- 官方入口：qwenwork.cn（网页版 qwenwork.cn/app、定价 qwenwork.cn/pricing、文档 docs.qwenwork.cn）、阿里云产品页 aliyun.com/product/qwenwork（来源：搜索核实多源一致 [2][4]）。
- 对外 API/MCP：未核实到千问办公本体面向第三方的任务 API；模型能力经阿里云百炼（DashScope）OpenAI 兼容接口开放（来源：百炼接口文档转述 [5]）。钉钉侧有 MCP 能力中心（机器人/日志/AI 表格/文档等，来源：钉钉 AI 能力汇总 [6]，非千问办公本体接口）。

### 豆包工作（字节跳动）

- 定位：面向生产力场景的 Agent 产品，官方表述「围绕用户目标自主拆解任务、调用工具、持续推进复杂工作流程」，底层豆包 2.1 系列模型；官网 doubao.com/work（来源：少数派/SegmentFault 发布测评转述官方资料 [7][8]）。
- 文档/表格/PPT：写方案、整理会议纪要、起草报告、调研总结、数据分析，直接交付成品；还能生成图片、视频、网页甚至应用（搭全栈系统演示）[7]。
- 操作电脑和浏览器：授权后跨软件操作、浏览网页收集信息、填表单、比对资料；云电脑长任务、手机远程派活、过程可视化可暂停接管 [7]。
- AI 精准编辑：「指哪改哪」，只改选定位置 [7]。
- 飞书深度打通：飞书账号登录继承权限内企业知识与上下文，查会议结论、总结群聊、制定方案、生成周报 [7]。
- 定时任务：按预设时间自动执行分析、报告、汇总 [7]。
- 创意生成：Seedream 生图、Seedance 生视频 [7]。
- 技能和工作小队：200+ 内置标准化技能（文档润色、数据透视表、PPT 排版、合同校对等），可自存技能；多 Agent 工作小队分工 [7]。
- 录音转写：豆包网页版有录音转写入口，完整纪要能力在电脑版（来源：网页版测评 [9]）。
- 对外 API：豆包工作本体未核实到面向第三方的任务 API；豆包大模型经火山方舟按量 API 开放（Doubao-Seed-2.1 系列，来源：火山引擎模型广场转述 [9]）。

### WorkBuddy（腾讯）

- 定位：腾讯全场景 AI Agent 办公工作台，理解自然语言任务、拆解步骤、调用工具，交付文档/表格/演示文稿/网页/分析结果（来源：腾讯云官方指南 [10]）。
- 典型任务：Excel 数据分析+图表+结论；材料制作报告/PPT/网页；会议记录提取负责人/任务/截止日期；批量整理/重命名/转换本地文件；专家与 Skills；连接外部服务；定时自动化 [10]。
- 多格式文件处理：文档、Excel、PPT、PDF、图片、网页，授权文件夹范围内整理或生成 [10]。
- Experts 与 Skills：专家提供角色/经验/方法，Skills 提供可执行能力，Skill Marketplace 可安装网页搜索、Office 文档、日历、云盘、前端设计等 [10]。
- Connectors 与 MCP：连接 GitHub/GitLab/Jira/Confluence/Google Drive/Gmail/Notion/Slack 等，MCP 接入更多工具与数据源 [10]。
- 远程 Assistant：Slack/Telegram/Discord/企业微信/飞书/钉钉/QQ 向电脑端派活（电脑需开机运行）[10]。
- 自动化与并行任务：重复流程建自动化，独立任务并行 [10]。
- 工作模式：Work Mode（办公）与 Coding Mode（工程）；另有 Craft/Plan/Ask 三档执行模式（来源：产品导航汇总 [11]，官方指南未逐项核实三档细节，标部分未核实）。
- 开放平台：2026-09-02 上线，含 Buddy 应用、专家、Skill、连接器、Open API（OAuth 授权、本地助理、云端任务、产物查询）；连接器官方提供 MCP+Skill 与 CLI+Skill 两种接入（来源：腾讯云开发者社区开放平台详解 [12]，引官方文档 open.workbuddy.cn）。

## 二、能力矩阵（CommercePilot 对齐情况）

| 能力 | 千问办公 | 豆包工作 | WorkBuddy | CommercePilot 办公能力包 |
|---|---|---|---|---|
| 文档/报告生成 | 有（提纲生成+改写） | 有（交付成品） | 有（报告/网页） | 已实现：周报/选品/复盘三类，Markdown/Word/PDF 下载，数字溯源站内数据；改写润色无 LLM key 时为模板版（诚实标注） |
| 表格分析 | 有（公式/透视/清洗） | 有（数据分析技能） | 有（Excel 分析+图表） | 已实现：CSV/XLSX 清洗/透视/IQR 异常/图表建议，确认后走既有导入路径回填；自然语言转公式未做（规则透视替代） |
| PPT 生成 | 有（大纲+排版+配图） | 有 | 有 | 已实现：报告大纲确认→.pptx（标题/要点/数据来源页）；配图生成未做 |
| 会议纪要 | 有（转写+纪要+待办） | 有（纪要整理，完整能力在电脑版） | 有（提取负责人/任务/截止） | 已实现文本版：决议/待办/负责人/截止提取→行动队列；录音转写未做（无 ASR 借用，见借用清单） |
| 知识库问答/智能搜索 | 有（私有知识库带出处） | 有（飞书企业知识） | 有（ima 等连接器） | 已实现：站内知识库多路检索+数据快照引用式问答，无依据明示 |
| 任务执行（Agent） | 有（拆任务调工具交付文件） | 有（自主拆解持续推进） | 有（多步规划执行交付） | 已实现：复用 LoopEngine 自主循环（取证→反思→门禁→产出），产出进待批准集合 |
| 技能/专家体系 | 有（未逐项核实） | 有（200+ 技能+工作小队） | 有（Experts/Skills/专家团） | 已实现注册形态：5 个办公工具进工具注册表、4 个办公技能进 Skill 注册表；专家团编排复用现有 Agent 团队 |
| 连接器/MCP | 钉钉 MCP 能力中心（旁证） | 连接器（飞书等） | 有（官方 MCP 连接器+Open API） | 已实现连接器配置：百炼/火山方舟官方模型 API 探活、WorkBuddy MCP 模板；未配置明示 needs_config |
| 定时自动化 | 有（未逐项核实） | 有 | 有 | 复用站内既有自动化调度（automation），办公报告可由既有调度触发——本线未新增定时入口（扩展点见汇报） |
| 本地文件/电脑操作 | 桌面端有（旁证） | 有（本地+云电脑） | 有（授权文件夹） | 未做：站内 Web 形态不操作用户本地电脑，文件经上传/下载流转（安全边界差异，明示） |
| 网页/应用生成 | 有（HTML 网页） | 有（搭应用/系统） | 有（落地页） | 部分：批准产出生成发布载荷供网页发布管理（P 线）消费；站内不直接生成可部署应用 |
| 创意生成（图/视频） | 有（视频剪辑，旁证） | 有（Seedream/Seedance） | 有（图片等产物） | 未做：电商办公主线不依赖生图生视频，站内已有视频生产技能另行覆盖 |
| 精准编辑（指哪改哪） | 未核实 | 有 | 有（局部迭代） | 部分：PPT 大纲可逐页编辑标题后重生成；文档段落级精准编辑未做 |

## 三、借用清单（铁律：现成实现直接集成，自研只写薄适配层）

| 能力项 | 采用项目 | 许可证 | 集成方式 | 结论 |
|---|---|---|---|---|
| Word 生成 | python-docx（github.com/python-openxml/python-docx） | MIT | pip 依赖 `python-docx==1.2.0`，office_docs.render_docx 薄适配（结构化报告→标题/段落/表格） | 采用：Python 后端原生、成熟稳定；备选 docx（JS，MIT）需引入 Node 运行时不契合；docxtpl（LGPL-2.1）为模板引擎且许可证更重，本场景程序化排版不需要 |
| PDF 生成 | reportlab（reportlab.com） | BSD | pip 依赖 `reportlab==5.1.3`，Platypus 流式排版+中文 CID 字体回退 | 采用：成熟 PDF 生成库；备选 WeasyPrint（BSD-3）需 pango/cairo 系统库更重；fpdf2（LGPL）中文与表格能力弱；PyMuPDF 为 AGPL/商业双授权排除 |
| PPT 生成 | python-pptx（github.com/scanny/python-pptx） | MIT | pip 依赖 `python-pptx==1.0.2`，空白版式+文本框薄适配（避开模板版式差异） | 采用：Python 生态事实标准；备选 pptxgenjs（MIT，JS）运行时不契合 |
| XLSX 读取 | openpyxl（openpyxl.readthedocs.io） | MIT | pip 依赖 `openpyxl==3.1.5`，read_only 模式解析首表 | 采用：读写皆可、成熟；备选 pandas（BSD-3）需连带 numpy 重依赖，≤2000 行解析用标准库+openpyxl 足够；XlsxWriter 只写不读；calamine 需原生扩展且只读 |
| CSV 解析 | Python 标准库 csv | PSF（标准库） | 直接使用 | 采用标准库，无需第三方 |
| 千问模型接入 | 阿里云百炼官方 API（DashScope OpenAI 兼容） | 官方服务条款 | 官方 HTTPS 接口薄适配（models 探活），密钥走环境变量 | 采用官方开放平台；千问办公本体无第三方任务 API（官方文档未核实到），本体只做能力对齐不爬取 |
| 豆包模型接入 | 火山方舟官方 API（豆包大模型） | 官方服务条款 | 官方 HTTPS 接口薄适配（models 探活） | 采用官方开放平台；豆包工作本体无第三方任务 API（未核实到），只做能力对齐 |
| WorkBuddy 接入 | WorkBuddy 开放平台（Open API + MCP 连接器） | 官方服务条款 | MCP 配置模板（mcp.json 形态）+ 密钥配置位；OAuth 联调待用户密钥 | 采用官方通道；MCP Server 本体由协调者决定上线，本线不自建协议 |
| 循环执行 | 站内 LoopEngine（既有） | 项目内 | 只读复用 run_loop_custom 入口，自定义办公工具集 | 复用既有底座，不另建 Agent 框架（LangChain 等会与既有 LangGraph/循环引擎重复） |
| 知识检索 | 站内 knowledge 多路检索（既有 RAG） | 项目内 | 直接调用 search()，加相关性门槛薄适配 | 复用既有 RAG；LlamaIndex/LangChain 检索会重复建设 |
| 表格回填 | 站内既有导入路径（orders/inventory/sales import） | 项目内 | 清洗后重组 CSV 调既有导入函数 | 复用既有路径，去重/校验口径一致 |
| 工具/技能注册 | 站内 tools_registry + skills_registry（既有） | 项目内 | 运行时幂等合并声明（LOCAL_TOOLS 形态 + manifest 落盘） | 复用既有注册表，扩展点为 OFFICE_TOOLS/OFFICE_SKILLS 追加声明 |

### 自研项核查结论（无成熟项目覆盖）

| 自研项 | 查过的候选 | 为何不适用 | 结论 |
|---|---|---|---|
| 会议纪要结构化提取（决议/待办/负责人/截止） | spaCy（MIT，NER）、jieba（MIT，分词）、LLM 抽取（需 key） | spaCy 中文模型需额外下载且对「负责人/截止」句式无现成结构化输出；jieba 只分词不做抽取；LLM 路径无 key 时不可用且本站要求规则版诚实兜底 | 无成熟项目覆盖中文会议结构化提取的离线场景；自研薄规则层（关键词+句式），LLM 可用时经既有 llm_client 升级为模型抽取（扩展点已留） |
| 表格透视/异常/图表建议 | pandas pivot_table（BSD-3）、scikit-learn IsolationForest（BSD-3） | pandas 引入 numpy 全家桶与本包 2000 行量级不匹配；IsolationForest 对小表格过重且结果不可解释，IQR 是统计学标准方法（四分位距）非项目级能力 | 自研标准统计规则（IQR/负数/缺失/重复），图表建议为确定性映射规则；数据量级上升时再评估 pandas |
| 报告结构化排版（同一结构→MD/DOCX/PDF/PPT） | Jinja2 模板（BSD-3） | Jinja 只覆盖文本模板，DOCX/PDF/PPT 仍需各库程序化排版，引入模板层反而多一层间接 | 自研结构化 sections 模型 + 三库薄渲染，单一数据源四种产物 |
| 录音转写 | Whisper（MIT，OpenAI）、faster-whisper（MIT）、FunASR（Apache-2.0） | 均需模型权重下载与算力（CPU 实时性差），且本站试用环境无 GPU；三者办公产品的转写为云端能力 | 本线未做转写：文本输入先行；后续若做，优先借 FunASR（中文场景成熟、Apache-2.0）走云端或本地小模型，属后续变更 |
| 办公问答相关性门槛 | 既有 RAG 分数截断 | 既有截断为相对分数，弱向量命中仍会误报依据 | 在既有检索之上加词面重叠门槛薄适配（停用词过滤），属既有能力补强非新造轮子 |

## 四、外部对接结论

- 千问办公：本体未核实到面向第三方的任务 API → 能力对齐（站内实现同等六项能力），不爬取；模型层经阿里云百炼官方 API 连接器（DASHSCOPE_API_KEY，配置后探活验证）。
- 豆包工作：本体未核实到面向第三方的任务 API → 能力对齐，不爬取；模型层经火山方舟官方 API 连接器（ARK_API_KEY，配置后探活验证）。
- WorkBuddy：有官方开放平台（Open API + MCP 连接器）→ 连接器配置位（WORKBUDDY_API_KEY）+ MCP 配置模板，OAuth 联调待用户提供密钥后按官方文档完成；未配置前状态明示 needs_config，不伪造连通。

## 五、来源

- [1] 阿里云开发者社区《2026年阿里云双十一千问办公怎么买？个人版与企业版价格对比》https://developer.aliyun.com/article/1782116 （用户贡献文，能力五块与实测结论；已打开核实）
- [2] 阿里云开发者社区千问办公入口文 https://developer.aliyun.com/article/1772781 （搜索核实：qwenwork.cn 与 aliyun.com/product/qwenwork 双入口）
- [3] 千问办公（QwenWork）工作流上线报道 https://news.qiniu.com/archives/1785807232752 （转述官网与阿里云帮助中心，旁证）
- [4] 千问办公官网入口核查 https://www.readaitime.com/tools/qwenwork （第三方核查：域名/备案/文档站，旁证）
- [5] 通义千问 API 开放平台（百炼双协议）https://wavovo.com/guides/10486-tongyi-qwen-api-bailian-2026-compat-region-plan （转述百炼文档，旁证）
- [6] 钉钉 AI 能力汇总 https://navi2ai.com/sites/1301.html （第三方汇总，旁证）
- [7] 少数派《豆包工作上线！5步上手，7个功能点评》https://sspai.com/post/113855 （测评转述官方发布资料）
- [8] SegmentFault 同题文 https://segmentfault.com/a/1190000048210062
- [9] 豆包网页版测评 https://www.liezhe.com/doubao-wangye-zaixian-shiyong/ （入口/功能/API 价目，旁证）
- [10] 腾讯云《WorkBuddy 完整指南（2026）》https://www.tencentcloud.com/techpedia/144921 （腾讯云官方站，已打开核实）
- [11] WorkBuddy 产品导航汇总 https://www.zhong-ai.com/sites/3919.html （第三方汇总，旁证）
- [12] 腾讯云开发者社区《WorkBuddy 开放平台详解》https://developer.cloud.tencent.com/article/2806011 （引开放平台官方文档）
- 文档库许可证：python-docx MIT、python-pptx MIT、openpyxl MIT、reportlab BSD（PyPI/GitHub 元数据核实，2026-12-14）
