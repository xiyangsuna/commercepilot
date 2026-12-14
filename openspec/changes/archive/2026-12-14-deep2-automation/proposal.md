# deep2-automation

## Why

第二轮深度优化 E 线（自动化与观测深化）。现状实测暴露四处质量缺口：

1. **漂移告警粗糙**：`automation._nightly_eval` 仅用单一绝对阈值 0.1 对扁平指标做差分。实测基线：检索 Recall@5=1.0（14 例）、降级配置（关 Rewrite+重排序）Recall@5=0.9286（Δ=0.0714，单例翻转量级），单一 0.1 阈值既漏报真实降级、又对小样本指标（Gold 一致率 n=14，单例 Δ=0.0714）无噪声区分；Judge 一致率（kappa）、选品结论分布完全不在告警面内。
2. **失败入集去重失效**：现去重为精确指纹（kind+case 全文 SHA）且同批内不更新已见集。实证：`backend/eval/candidates.jsonl` 共 36 条，其中 31 条指纹相同（`dd983e6b5c0dbede`，同一「宠物智能喂食器」失败案例重复入集）。近重复/同义改写（标点、语序、换说法）全部漏放。
3. **进化提案门禁单薄**：提案门禁仅「检索 Recall@5≥0.8」一条系统健康线，与提案本身质量无关：单次出现的噪声模式、通用兜底修复（「人工复盘后制定修复」）、无可追溯样本的提案均可进入 pending 队列；被人工驳回的模式下一轮可原样重提。
4. **轨迹回放无完整性口径**：`observability.replay` 只返回事件与五指标，无完整性校验（序号连续性、终局事件、trace_id 一致性、指标可算性）；九域结构下各域运行的回放完整率与五指标未复测。

## What Changes

- **漂移告警阈值体系**（`automation.py`）：逐指标规则表 `DRIFT_RULES`（方向、warn/critical 差分阈值、绝对地板/天花板守卫），覆盖检索三指标（Recall@5/引用精确率/Top1）、夜间评估七指标（hit_rate/Spearman/引用覆盖/Gold 原始一致率/Gold kappa/违规率/校准误差/幻觉近似）与选品结论分布漂移（TVD 总变差距离 + go 率位移）。触发逻辑：差分或绝对守卫任一越线即告警，严重度取高者；同一指标连续两轮 warn 升级 critical。`_nightly_eval` 接入：检索漂移对上一条 retrieval 历史比对，夜间指标对上一条 nightly 比对，选品分布由黄金选品集真执行产出并落历史。新增 `GET /api/automation/drift` 暴露阈值表与最近告警。
- **失败入集去重质量**（`automation.py`）：归一化指纹 v2（文本去标点/空白/大小写、issue_types 排序、剔除易变 status）+ 相似度去重（字符 bigram Dice + 序列比 + issue 重叠加权，实体替换否决防误杀不同商品）；同批入集即时更新已见池（修 31 条重复的根因）；去重池含候选文件既有行。构造近重复/同义/真新标注样本集实测精确率与召回，阈值经扫描选定。
- **进化提案质量门禁**（`automation.py`）：`evaluate_proposal_gate` 八条规则（证据量/样本可追溯/修复具体性/自动评估多指标地板/模式已知/pending 去重/驳回冷却/类型完备性：playbook 类须带 ≥2 步草稿、提示类须指名目标）。门禁通过才进 pending；拦截提案以 `gate_blocked` 状态落库并带逐条拦截原因（可审计、不污染待审批队列）。提案按修复类型分类（playbook/prompt/data/process），playbook 类由修复文本真生成步骤草稿。构造好/坏提案样本实测通过率与拦截率。
- **轨迹回放完整性与五指标复测**（`observability.py`）：新增 `verify_replay` 完整性校验（非空、seq 连续且唯一、trace_id 存在且一致、终局事件、载荷可解析、五指标可算、延迟样本>0、结构化尝试一致性）与 `replay_integrity_report`（多运行完整率 + 五指标聚合）。在九域结构下对各域代表运行（深度分析/团队运行/Pipeline/评估运行等）真跑复测，给完整率与五指标数字；无 trace 的域如实标注覆盖缺口。

## Impact

- 修改：`backend/app/automation.py`、`backend/app/automation_router.py`（新增 drift 端点）、`backend/app/observability.py`（回放校验）、`backend/tests/test_automation.py`、`backend/tests/test_observability.py`。
- 新增：`backend/tests/test_auto_deep2.py`（四项质量实测锁定）、`backend/evidence/deep2-automation/`（样本集与实测报告）。
- 不改：main.py（drift 端点挂既有 automation router，无需新接线）、db.py（复用 eval_metrics_history/proposals 表；gate_blocked 为 status 取值扩展，decide 接口仅放行 pending 不受影响）、前端、能力矩阵、README。
- 试用后端 8000 不重启；真跑验证用临时 DB 与独立进程。
