# Tasks

- [x] OpenSpec 变更 validate --strict 通过
- [x] 漂移阈值体系：DRIFT_RULES 逐指标规则 + detect_drift（差分/绝对守卫/连续升级）+ 选品分布 TVD
- [x] 夜间评估接入漂移：检索/夜间/选品分布三路比对落历史，drift API 端点
- [x] 漂移真跑验证：真实降级样本触发、正常抖动样本不误报，给触发率/误报率
- [x] 入集去重：归一化指纹 v2 + 相似度去重 + 实体替换否决 + 同批已见池即时更新
- [x] 去重质量实测：近重复/同义/真新标注样本集，阈值扫描选定，给精确率/召回
- [x] 提案门禁：evaluate_proposal_gate 八规则 + fix_type 分类与 playbook 草稿生成 + gate_blocked 落库
- [x] 门禁实测：好/坏提案样本集，给通过率/拦截率与逐规则拦截分布
- [x] 回放完整性：verify_replay + replay_integrity_report（完整率 + 五指标聚合）
- [x] 九域复测：各域代表运行真跑回放校验，给完整率与五指标数字，标注无 trace 域
- [x] pytest 只跑负责文件全绿（test_automation/test_observability/test_auto_deep2）
- [x] 证据落 backend/evidence/deep2-automation/（样本集 + 实测报告）
- [x] 归档变更 archive -y
