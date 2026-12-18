# Tasks: 证据门禁降级改造

勾选只认代码+测试证据。

## 1. 后端：终态与置信度

- [x] 1.1 终态质量两档制：清除 insufficient_evidence 终态/stop_reason 路径（supervisor/loops/异常巡检/澄清收尾全覆盖）
- [x] 1.2 置信度三级确定性分级（主张级等级+整单加权+依据清单），与既有 _confidence 衔接
- [x] 1.3 Critic 风险标注收敛：证据类质疑降级、覆盖率门禁语义对齐（downgrade_speculated）、blocked 仅约束/安全
- [x] 1.4 conclusion.delta 逐节+gap 节+risk 节；status 枚举收敛；删除只发 missing 节分支
- [x] 1.5 完成回执四段（run.completed 载荷+事件契约登记）
- [x] 1.6 用户侧解锁行动卡（已尝试路线+entry+续跑入口）
- [x] 1.7 诚实底线专项测试（无证据不产方向判断/无引用剥离/写动作不放行）

## 2. 前端：降级呈现与面板

- [x] 2.1 结论区：置信度徽标（整单+逐节）、缺口清单、假设明示、风险节
- [x] 2.2 完成回执四段卡
- [x] 2.3 管理端工具健康面板（工具健康页签，消费 /api/admin/tool-health）
- [x] 2.4 数据源健康矩阵呈现（消费源状态接口）
- [x] 2.5 前端构建无 localhost:8000；截图交协调线转用户验收

## 3. 测试与验收

- [x] 3.1 存量测试口径迁移（insufficient_evidence 断言→partial+等级）
- [x] 3.2 24 任务复跑：证据不足拒绝=0，回执四段齐备（集成验收 2026-12-18：post-fix 复跑 24/24 终态、拒绝 0、回执四段 24/24、快照自带回执 24/24；分布完整 14/降级 1/部分+行动卡 9，证据 backend/evidence/evidence-gap/post-fix/）
- [x] 3.3 真实 PG 全量测试 0 failed；OpenSpec 严格校验（PG 15434 分片全量：1767 passed / 17 skipped；6 项非回归红灯——test_model_providers 5 项为既有 PG 自死锁（bump_config_version 双连接 CREATE TABLE 竞态，SQLite 25/25 绿、本线未触该文件），test_tool_smoke 1 项为天气上游 429 限流；OpenSpec strict 3/3 通过；集成验收已修复两类红灯：bump_config_version 单连接复用+DDL 先行 commit（test_model_providers 25/25 绿）、429/上游瞬时故障归 network 分级（test_tool_smoke 13/13 绿））
