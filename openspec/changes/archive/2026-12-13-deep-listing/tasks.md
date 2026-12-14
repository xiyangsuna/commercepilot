# Tasks

- [x] 1.1 listing.py：PLATFORM_RULES 扩充（淘宝 30字/60权重、禁用符号、跨平台词）；check_title_rules + analyze_listing_rules（字数/符号/堆砌/密度/导流，命中含词/位置/规则/改法）
- [x] 1.2 listing.py：违规词库扩充（广告法极限词+平台违禁词）；check_listing_text platform 扩展（旧签名兼容）；apply_listing_guardrails 附加 rule_hits/quality_score/main_image_suggestion
- [x] 1.3 listing.py：多版本生成（versions 参数，功能/场景/性价比三角度单次调用逐版校验）；主图建议 build_main_image_suggestion；质量评分 score_listing_quality；导出含主图/评分/版本段
- [x] 1.4 listing_router.py：versions 请求字段；POST /api/listing/rules/check、POST /api/listing/materials/{id}/versions、GET /api/listing/materials/{id}/quality、POST /api/listing/quality/evaluate
- [x] 1.5 测试：backend/tests/test_listing_deep.py（规则引擎/词库/多版本/评分/主图/路由/旧接口兼容）；全量全绿
- [x] 1.6 前端 ListingMaterials.tsx：版本切换、规则命中明细、质量评分卡、主图建议区、标题实时检查（组件内 fetch 封装）；构建通过
- [x] 1.7 证据：车载座椅缝隙收纳盒三版本+评分+规则命中明细落 backend/evidence/deep-listing/（桥接真跑；不可用如实 needs_llm）
- [x] 1.8 openspec archive -y，Purpose 改真实描述
