# 工具健壮性故障注入证据（五场景实跑）

- 生成时间：2026-12-13T10:33:24.775971+00:00
- 结论：五场景全绿
- 运行器：`backend/evidence/run_evidence.py`（临时 DB，离线可复现）

## 重试成功（retry_success）— PASS

- **触发方式**：工具前 2 次调用抛 RuntimeError('5xx upstream')，第 3 次返回正常值；max_retries=3，退避基数 0.01s
- **期望**：包装器指数退避重试后成功：ok=True、retries=2、degraded=False，审计 outcome=ok 且 retries=2
- **实际结果**：`{"ok": true, "value": {"value": 20}, "retries": 2, "degraded": false, "duration_ms": 31, "fn_calls": 3, "audit_outcome": "ok"}`
- **关键日志**：
  - attempt 1: 调用 flaky(x=2)
  - attempt 1: 抛出 RuntimeError('5xx upstream')
  - attempt 2: 调用 flaky(x=2)
  - attempt 2: 抛出 RuntimeError('5xx upstream')
  - attempt 3: 调用 flaky(x=2)
  - attempt 3: 返回 value=20

## 降级缓存（degrade_cache）— PASS

- **触发方式**：工具先成功一次（结果入缓存），随后持续抛 ConnectionError('down')，重试耗尽后走降级链
- **期望**：降级为缓存结果：ok=True、degraded=True、degradation='cache'、值与首次一致，降级原因含 cached_at，审计 outcome=degraded_cache
- **实际结果**：`{"first": {"ok": true, "value": {"price": 42}}, "second": {"ok": true, "value": {"price": 42}, "degraded": true, "degradation": "cache", "retries": 1, "degradation_reason": "工具失败（ConnectionError: down），降级为缓存结果（cached_at=2026-12-13T10:33:24.622547+00:00）", "duration_ms": 10}, "audit_outcome": "degraded_cache"}`
- **关键日志**：
  - 调用 sometimes(): 返回 price=42
  - 首次调用: ok=True value={'price': 42}（结果已写入工具结果缓存）
  - 调用 sometimes(): 抛出 ConnectionError('down')
  - 调用 sometimes(): 抛出 ConnectionError('down')
  - 故障后调用: ok=True degraded=True degradation=cache value={'price': 42} reason=工具失败（ConnectionError: down），降级为缓存结果（cached_at=2026-12-13T10:33:24.622547+00:00）

## 降级演示（degrade_demo）— PASS

- **触发方式**：工具执行 0.6s 超过 timeout_s=0.05，max_retries=1；无缓存可用，配置了 demo_fallback
- **期望**：超时熔断+重试后降级演示数据：degraded=True、degradation='demo'、值带 is_demo=True 明示，error 记录 timeout，审计 outcome=degraded_demo
- **实际结果**：`{"ok": true, "value": {"items": [], "note": "demo", "is_demo": true, "degradation_reason": "工具失败（timeout after 0.05s），降级为演示数据（is_demo 明示）"}, "degraded": true, "degradation": "demo", "retries": 1, "error": "timeout after 0.05s", "degradation_reason": "工具失败（timeout after 0.05s），降级为演示数据（is_demo 明示）", "wrapper_elapsed_s": 0.115, "audit_outcome": "degraded_demo"}`
- **关键日志**：
  - 调用 slow(): sleep 0.6s（将超过 timeout_s=0.05）
  - 调用 slow(): sleep 0.6s（将超过 timeout_s=0.05）
  - 包装器返回: ok=True degradation=demo error=timeout after 0.05s 总耗时=0.115s（未等满 0.6s×2，超时熔断生效）

## 权限拦截（permission_denied）— PASS

- **触发方式**：工具权限域仅允许 Selector，改由 Trend 调用
- **期望**：执行前拦截：ok=False、error 含 permission_denied、底层函数零调用，审计 outcome=permission_denied 且记录权限域
- **实际结果**：`{"ok": false, "error": "permission_denied: Trend 无权调用 evidence_scoped", "fn_calls": 0, "duration_ms": 2, "audit_outcome": "permission_denied", "audit_reason": "Trend 不在权限域 ['Selector']"}`
- **关键日志**：
  - Trend 调用 evidence_scoped（权限域=['Selector']）: ok=False error=permission_denied: Trend 无权调用 evidence_scoped
  - 底层函数调用次数=0（应为 0，权限校验在执行前拦截）

## 幂等去重（idempotent_dedupe）— PASS

- **触发方式**：写工具 idempotent=True，同一幂等键 evidence-order-A1 调用三次（第三次前清空内存幂等表，验证 DB 持久层）
- **期望**：底层函数仅执行 1 次；第 2、3 次 deduped=True 且返回值一致；审计 outcome 序列为 ok→deduped→deduped
- **实际结果**：`{"fn_calls": 1, "values": [{"order_id": "A1", "seq": 1}, {"order_id": "A1", "seq": 1}, {"order_id": "A1", "seq": 1}], "deduped": [false, true, true], "audit_outcomes": ["ok", "deduped", "deduped"]}`
- **关键日志**：
  - 执行 write_order(order_id=A1) 第 1 次
  - 同幂等键第二次调用: deduped=True value={'order_id': 'A1', 'seq': 1}
  - 清空内存幂等表后第三次调用: deduped=True value={'order_id': 'A1', 'seq': 1}（DB 层命中）

原始结果 JSON：`fault-injection-results.json`（同目录）。
审计事件样本：`audit-sample.json`（同目录）。
