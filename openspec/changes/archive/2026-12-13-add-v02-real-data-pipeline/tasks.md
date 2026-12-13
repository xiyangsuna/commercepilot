# Tasks: add-v02-real-data-pipeline

## 1. 数据源实测与接入
- [x] 1.1 Shopme 包源码审查并产出 docs/shopme-review.md
- [x] 1.2 Shopme 直连客户端（搜索/详情、缓存、限流退避、回退演示）
- [x] 1.3 Sorftime MCP 骨架（握手/tools/list、needs_key 健康状态）
- [x] 1.4 公开热点源扩容逐个真验证并接入（TTL 分层刷新）
- [x] 1.5 provenance 贯穿：证据条目与选品结果带来源/时间/is_demo

## 2. 深度分析
- [x] 2.1 调查计划生成（子问题/证据标准/停止条件）
- [x] 2.2 分析图：取证→三专家→Critic→补查迭代（上限 2 轮）→合成
- [x] 2.3 Critic Agent（结构化质疑）与护栏（断言引用证据 ID 校验）
- [x] 2.4 置信度规则计算与敏感度分析（售价/广告/退货率扫描）
- [x] 2.5 竞品拆解与风险分析（价格带/集中度/词频/VOC 可得时）
- [x] 2.6 推理轨迹落库与 analysis API（start/get/trace/followup）

## 3. 知识库
- [x] 3.1 知识来源逐个真验证（V2EX/RSS/GitHub 配方/课程目录）
- [x] 3.2 playbook 种子 ≥20 条带引用（fetched/curated 分明）
- [x] 3.3 摄入与导入（来源抽取 + URL/文本手动导入）
- [x] 3.4 分析引用 playbook（证据条目 kind=playbook）

## 4. 决策链 Pipeline
- [x] 4.1 Listing Agent（标题/卖点/详情/英文版 + 夸大侵权护栏）
- [x] 4.2 Launch Agent（平台对比推荐/SKU/定价/检查表/日历）
- [x] 4.3 Pipeline 图与三审批门、artifacts 落库、开店包导出
- [x] 4.4 pipeline API（start/get/advance/approve/export）

## 5. 前端与展示
- [x] 5.1 代码分割（lazy 分包，报告体积前后对比）
- [x] 5.2 分析现场页（计划/轨迹/Critic/证据链/置信度/敏感度）
- [x] 5.3 决策链工作台与知识库页、选品真实搜索与徽章
- [x] 5.4 骨架屏/错误态/移动端复验，新截图实拍
- [x] 5.5 README 大改（徽章/分析架构/主视觉/真实数据章节）
- [ ] 5.6 仓库 About Website 与 Topics 完善

## 6. 验证与发布
- [x] 6.1 后端测试全绿（v0.1 38 项 + v0.2 新增）
- [x] 6.2 前端 build 成功且主包明显小于 909kB
- [x] 6.3 全栈实测：深度分析真问题、真实选品、Pipeline 开店包
- [ ] 6.4 OpenSpec 归档并 validate --all --strict；勾选 v0.1 的 5.3/5.4
- [ ] 6.5 分两步推送、回读 SHA、CI 与 Pages 新版验证、同步记录补齐
