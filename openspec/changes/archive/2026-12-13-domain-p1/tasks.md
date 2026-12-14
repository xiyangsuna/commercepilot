# Tasks: domain-p1

## 1. 评价管理服务
- [x] 1.1 backend/app/services/reviews.py：reviews/review_improvements 幂等建表；评分解析（数字/星级/好中差评文案）；情感映射（评分映射+无评分时关键词投票，强负面词降级规则明示）；归因关键词规则（七类+其他，主归因+全部标签）；买家昵称脱敏
- [x] 1.2 CSV 导入：列名别名映射（平台/商品/评分/内容/时间/昵称/商品ID）、哈希去重（平台+商品+昵称+时间+内容）、导入报告（新建/去重/失败行及原因）；列表筛选+情感/归因分布统计；PUT 改处理状态/归因/情感
- [x] 1.3 差评修补建议：按主归因生成物料修补动作（标题/详情/规格说明/包装/服务，含依据评价摘录）；create_todo 时落 review_improvements 并防御式写 supervisor_todos（不存在返回待办草稿）；好评生成建议时明示无需修补

## 2. 经营告警服务
- [x] 2.1 backend/app/services/alerts.py：alerts/alert_scans 幂等建表；五规则（库存低水位/退款率突升/价格异动/热点速度异常/数据源失效）防御式读依赖表，缺表跳过并在扫描报告明示；告警含级别/域/依据数据/建议动作
- [x] 2.2 扫描去重（同规则同实体未关闭告警刷新证据不重复建）；列表筛选汇总；ack 确认/关闭（状态流转校验）；转待办（防御式 supervisor_todos 或待办草稿）

## 3. 结论事后验证服务
- [x] 3.1 backend/app/services/hypotheses.py：hypotheses 幂等建表；手工登记（预期毛利率/销量至少一项、验证期限）；sync-conclusions 自动登记（cases 结论+review_predictions 预测，防御式、去重）；列表+到期标记
- [x] 3.2 verify 对账：sales_records 实际销量/金额/成本算毛利率（成本覆盖明示），orders 兜底销量；判定规则（销量达预期 80%、毛利率不低于预期-5pp）；数据不足明示缺项且状态=数据不足不下成立/不成立结论
- [x] 3.3 报表对象库：聚合 reports/analysis_runs 已完成/复盘结论/假设验证为对象列表，各源可用性与计数明示，防御式缺表跳过

## 4. 路由与测试
- [x] 4.1 backend/app/services/p1_router.py：POST /api/reviews/import、GET /api/reviews、PUT /api/reviews/{id}、POST /api/reviews/{id}/improve-suggestion、POST /api/alerts/scan、GET /api/alerts、PUT /api/alerts/{id}/ack、POST /api/alerts/{id}/to-todo、POST /api/hypotheses、POST /api/hypotheses/sync-conclusions、GET /api/hypotheses、POST /api/hypotheses/{id}/verify、GET /api/reports/objects（文件头注明 main.py 挂载方式）
- [x] 4.2 backend/tests/test_p1_domains.py：评价导入去重/情感归因/分布/状态修改/修补建议、告警五规则扫描与去重/ack/转待办、假设登记/同步/验证成立与不成立与数据不足、报表对象库；pytest 全绿

## 5. 前端
- [x] 5.1 ReviewsCenter.tsx：分布统计卡/筛选/导入/列表/状态修改/修补建议面板，friendlyError，空状态引导
- [x] 5.2 AlertsCenter.tsx：扫描触发+扫描报告/规则说明/告警列表/确认关闭/转待办，friendlyError
- [x] 5.3 HypothesesPanel.tsx：手工登记/同步结论/假设列表/一键验证/报表对象库，friendlyError（面板式组件供协调者嵌入经营复盘页）
- [x] 5.4 前端 npm run build 通过（共享文件未合并前以临时本地接线验证后还原）

## 6. 收尾
- [x] 6.1 证据 backend/evidence/domain-p1/：评价导入样本→归因分布→修补建议、告警扫描样本（五规则命中与跳过口径）、假设验证样本（成立/不成立/数据不足），演练数据明示口径 + 测试与构建结果 + 合并指令
- [x] 6.2 OpenSpec archive -y 归档变更 + validate --all --strict 通过
