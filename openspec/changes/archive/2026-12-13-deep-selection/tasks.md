# Tasks

- [x] 1.1 价格分布与空白带：`selection_deep.price_distribution` 等宽分桶直方（计数/占比/店铺数）、空白与稀疏带识别（内部/边缘区分、样本量口径标注）、带价样本<3 拒绝结论
- [x] 1.2 多关键词对比：`selection_deep.compare_keywords` 复用 analyze 五维分与利润，2-4 词校验、确定性排序（结论等级→总分→毛利率→置信度→字典序）、维度领先与推荐理由、数据不足词排除名次
- [x] 1.3 结论敏感度：`selection_deep.sensitivity_analysis` 售价/拿货价/退货率三轴扫描（复用 calc_profit 与五维重算）、翻转点与解析阈值（保 go 退货率上限/盈亏平衡退货率/售价下限/拿货价上限）、缺成本拒绝
- [x] 1.4 历史结论联动：`selection_deep.history_linkage` 只读查询 cases+case_outcomes、关键词分级匹配、命中口径与 review.hit_rate 一致、汇总与徽章
- [x] 1.5 深度路由：`selection_deep_router.py` 独立 APIRouter（/api/selection/deep/distribution|compare|sensitivity|history|bundle），入参校验与错误口径；汇报给出 main.py 注册行与 api.ts 方法签名
- [x] 1.6 前端 SelectionLab 深度区：分布图（Recharts，空白/稀疏桶着色）、多关键词对比模式、敏感度翻转点展示、历史联动徽章；组件内 fetch 调深度端点，样本不足/未接线明示不回退演示
- [x] 1.7 测试：`test_selection_deep.py` 覆盖分布分桶/空白带/不足拒绝、对比排序与排除、敏感度翻转点与解析阈值一致性、历史命中口径、路由端点；本模块测试全绿
- [x] 1.8 证据：真实关键词「车载收纳」跑通分布+对比+敏感度+历史联动，JSON 落 backend/evidence/deep-selection/，明示联盟无 key 时真实源状态与数据口径
- [x] 1.9 收口：openspec validate --strict 通过后 archive，Purpose 占位改真实描述
