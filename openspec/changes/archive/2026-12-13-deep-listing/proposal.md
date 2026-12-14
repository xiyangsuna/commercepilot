# Proposal: deep-listing

## Why

上架物料现状：LLM 生成标题/卖点/详情 + 基础护栏（品牌词/禁用词/超长），
但商家真用时缺四件事：① 标题是否符合目标平台规范（淘宝 30 字/60 字符、
拼多多/抖音各自的符号与导流禁令）只能上架被驳回后才知道；② 违规词库
只覆盖绝对化与功效两类，广告法极限词与平台违禁词（刷单/微信/私下交易）
漏检；③ 一次只生成一版文案，商家没得挑；④ 物料好坏没有量化判断，
主图文字怎么排全靠猜。深度优化方案「2. 上架物料」要求把这四件补齐，
且证据口径不变：无 LLM 时如实 needs_llm，不编造文案。

## What Changes

- **平台标题规则引擎（agents/listing.py）**：PLATFORM_RULES 扩充为
  平台规范（淘宝/天猫按 30 汉字/60 权重字符计长，拼多多/抖音 60 字符；
  各平台禁用符号、跨平台词、联系方式导流检测）；新增
  `check_title_rules` 做字数/权重、特殊符号、关键词堆砌（重复子串）、
  关键词密度、标点滥用检查，输出命中明细（词、位置、规则、严重度、
  改法建议）；`analyze_listing_rules` 对整份物料做规则分析。
- **违规词库扩充**：广告法极限词库（最高级/独家/首个/百分之百/裸「最」
  正则等）+ 平台违禁词库（刷单/好评返现/微信/加V/私下交易等）。
  `check_listing_text` 增加 platform 参数扩展扫描并附位置/规则/严重度，
  无 platform 时输出与旧版一致；`apply_listing_guardrails` 保持旧改写
  行为，新增 rule_hits（命中明细+处置动作）、quality_score、
  main_image_suggestion 三个确定性字段。
- **多版本物料**：`generate_listing_materials` 增加 versions 参数，
  一次 LLM 调用生成功能型/场景型/性价比型三角度版本，逐版护栏+评分；
  顶层字段镜像第一版保持旧接口形状；无 LLM 时 needs_llm 且 versions
  为空，不产出模板版本。
- **主图文案建议**：`build_main_image_suggestion` 由卖点确定性生成
  主标/副标/角标/卖点条文字层级，每项带证据引用；无生成卖点时退回
  商家录入的核心卖点并明示来源，不编造新宣称。
- **物料质量评分**：`score_listing_quality` 给出完整度/合规/卖点证据
  覆盖三项 0-100 分与综合分，低分项逐项给改法；纯确定性计算。
- **路由（agents/listing_router.py）**：新增
  `POST /api/listing/rules/check`（标题/物料规则检查）、
  `POST /api/listing/materials/{id}/versions`（为已有物料生成三版本）、
  `GET /api/listing/materials/{id}/quality` 与
  `POST /api/listing/quality/evaluate`（质量评分+规则命中+主图建议）；
  物料创建请求增加 versions 字段。
- **前端（components/ListingMaterials.tsx）**：三版本切换、规则命中
  明细、质量评分卡、主图建议预览区、标题实时规则检查；新调用在组件内
  fetch 封装（相对路径、credentials:include），api.ts 签名建议随汇报给出。

## Impact

- 受影响规格：listing-generation（新增规则引擎/多版本/主图/评分四组
  要求；旧生成与护栏要求不变）。
- 旧接口兼容：check_listing_text/apply_listing_guardrails 旧调用方式
  行为不变（干净草稿仍 draft 且护栏标记为空）；物料 payload 只增字段。
- 证据：车载座椅缝隙收纳盒三版本+评分+规则命中明细落
  backend/evidence/deep-listing/，LLM 生成经 Muse 桥接真跑留样；
  桥接不可用时如实留 needs_llm 证据。
