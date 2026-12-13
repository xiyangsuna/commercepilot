# 自动化首轮实跑证据汇总

运行时间：2026-12-13T10:33:52.686351+00:00
方式：隔离 DB + FastAPI TestClient 真实 API 触发（调度器另以 1s 间隔实跑验证）。
候选入集路径重定向至 evidence 副本（生产默认 backend/eval/candidates.jsonl，代码路径相同）。

| # | 项目 | 结果 | 日志 |
|---|---|---|---|
| 01 | hotspot-scan | success | 01-hotspot-scan.log |
| 02 | nightly-eval | success | 02-nightly-eval.log |
| 03 | source-health | success | 03-source-health.log |
| 04 | failure-intake | success | 04-failure-intake.log |
| 05 | evolution-proposals | success | 05-evolution-proposals.log |
| 06 | analysis-reports | success | 06-analysis-reports.log |
| 07 | switches-and-logs | success | 07-switches-and-logs.log |

## 检查明细

### 01 hotspot-scan（success）
- [PASS] 任务 success — {"report_id": "report-2026-12-13-bcf17e", "date": "2026-12-13", "hotspot_count": 5, "top_topics": ["跨境 TikTok 宠物用品爆单", "宠物智能喂食器走红", "防晒喷雾夏日刚需", "车载吸尘器成出行刚需", "露营灯户外周末热"]}
- [PASS] 日报落库可查 — report_id=report-2026-12-13-bcf17e
- [PASS] automation_logs 落日志

### 02 nightly-eval（success）
- [PASS] 首轮 success — metrics=48 项
- [PASS] 指标历史点落库 — nightly=2 retrieval=2
- [PASS] 漂移比对执行（第二轮含 drift_alerts） — alerts=[]
- [PASS] automation_logs 落日志

### 03 source-health（success）
- [PASS] 任务 success
- [PASS] 逐源状态汇总 — {"connected": 6, "failed": 5, "available": 6, "needs_key": 1, "needs_login": 1, "not_configured": 2}
- [PASS] 降级源明示列出（不静默） — 降级 9 个: ['36kr-rss:failed', 'zhihu-hot:failed', 'shopme:needs_key', 'jd-search:failed', 'taobao-1688:needs_login', 'pdd-search:failed', 'smzdm:failed', 'sorftime:not_configured', 'zoodata:not_configured']
- [PASS] 刷新结果记录
- [PASS] automation_logs 落日志

### 04 failure-intake（success）
- [PASS] 首轮入集 ≥1 — added=2 ids=['cand-analysis-ana-11a3f50cab', 'cand-ticket-TKT-seed-10']
- [PASS] 候选均为 pending（质量门：待人工审核）
- [PASS] 去重：第二轮 added=0
- [PASS] 黄金集未被自动改动（哈希不变）
- [PASS] 审核队列 API 可见
- [PASS] 打标完整（tags/fingerprint）

### 05 evolution-proposals（success）
- [PASS] 提案生成 success — patterns={'evidence_insufficient': 1, 'data_quality': 1, 'ticket_rejected': 1} created=['prop-bd3b3152e6', 'prop-8653665aaf', 'prop-7acbb6c5ec']
- [PASS] 自动评估门禁证据附带 — {"status": "completed", "runner": "retrieval_eval", "recall_at_5": 1.0, "citation_precision": 0.2095, "gate_passed": true, "note": "自动评估结果（检索评估）；合并仍须人工批准（双门禁）"}
- [PASS] 未批准不合并（生成后为 pending 记录）
- [PASS] 人工决策生效
- [PASS] 不可重复决策（409）
- [PASS] 其余提案仍 pending 待批 — pending=2

### 06 analysis-reports（success）
- [PASS] 自动生成 ≥1 份 — generated=['analysis-report-ana-11a3f50cab']
- [PASS] 六节齐全（结论/置信度/证据链/反方/敏感度/下一步）
- [PASS] 敏感度含三序列
- [PASS] 导出接口可用 — len=6278
- [PASS] 幂等：第二轮 generated=0
- [PASS] 演示占比明示

### 07 switches-and-logs（success）
- [PASS] 日志 API 可见全部任务运行 — total=9
- [PASS] AUTOMATION_ENABLED 未开→调度不启动 — {'started': False, 'reason': 'AUTOMATION_ENABLED 未开启'}
- [PASS] 逐任务开关生效（hotspot_scan 被排除） — {'started': True, 'tasks': ['nightly_eval', 'source_health', 'failure_intake', 'evolution_proposals', 'analysis_reports'], 'disabled_tasks': ['hotspot_scan'], 'intervals': {'nightly_eval': 86400, 'source_health': 3600, '
- [PASS] task_enabled 读取 env
- [PASS] 构造失败→failed 落日志不静默
- [PASS] 调度器按间隔真实触发任务 — before=1 after=2 start={'started': True, 'mode': 'thread', 'tasks': ['hotspot_scan', 'nightly_eval', 'source_health', 'failure_intake', 'evolution_proposals', 'analysis_reports'], 'disabled_tasks': []}


注：隔离证据 DB 二进制未保留（可由 run_evidence.py 一键复跑重建）；日志与产物 Markdown/JSONL 为留存证据。
