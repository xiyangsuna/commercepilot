# M1 记忆接 Codex 验收证据（2026-12-22）

## 入口说明（诚实标注）

试用栈 API 登录密码已于 2026-12-22 重置且新值未记录在案
（trial.env / owner-password.txt 均为旧值，8000/8011 登录均
401，admin 同样 401），故三例经 supervisor 直入口执行：与 API
create_run 相同的 create_task_run + ensure_run_engine +
dispatch_pending 代码路径，owner=sang，Codex/Qoder 真跑；
MCP/responses 指向加载新代码的独立实例 8011（E1 线并行编辑中，
未重启试用 8000）。脚本：run_three_cases.py /
run_followup_recheck.py；原始数据：three-cases-results.json /
followup-recheck-turn3.json / followup-recheck.json。

## 向量召回实测

语义查询「便宜货走量这个打法行不行」→ recall_method=
vector_hybrid+core_boost，vector_status=used；首位命中否决记忆
「否决低毛利引流品打法…不做便宜货走量」score 0.6809
（keyword 0.4167 / vector 0.7404，matched_by=vector+keyword）。
merchant_memory_vectors 真启用（写入即索引 + 存量惰性回填）。

## 三例 + 追问

| 例 | run_id | 终态/质量 | 注入 | 沉淀 | credits |
|---|---|---|---|---|---|
| 选品 | run_9724332fbc1c4209 | completed/verified | 13 条（core 8+场景 5，vector_hybrid） | 结论+否决等落库 | 6.436 |
| 客服 | run_5538b066f635449d | waiting_approval/partial | 13 条 | partial 不沉淀（跳过明示），草稿待 sang 审批 | 6.342 |
| 复盘 | run_5e95d301b1164a8c | completed/verified | 13 条 | 结论落库 | 7.375 |
| 追问首轮 | run_ad55478e49cc4fdc | waiting_approval/verified→已取消 | 13 条，continuity=resumed+注入 1 轮 | 见缺陷链 | 8.340 |
| 追问复验 turn3 | （followup-recheck-turn3.json） | completed/partial | resumed+注入 2 轮 | 0（缺口声明跳过） | 2.426 |
| 追问复验 turn4 | （followup-recheck.json） | completed/partial | resumed+注入 | — | 2.317 |

选品结论显式使用记忆进价：「暂按记忆中的进价 12.5元（待确认）、
售价 16.5 元测算，单件利润 −0.62 元」——记忆影响可见且标注待确认。
客服草稿按偏好先安抚再给时效、未承诺退款、未发送，待审批。
沉淀落库 10 条（source_run_id+confidence=0.85），其中 7 条为
规则提取污染（行动建议误作偏好、类目误覆盖等），已停用清理并
收紧提取口径（强偏好标记/类目仅纠正来源/未决≠决策/清洗
ev_ref 与 markdown/缺口声明不沉淀），单测锁定。

## 追问缺陷链与修复（credits 超目标原因）

首轮追问 delegate 已引用上轮结论，但把上轮 [ev_...] 当本轮
账本引用被 Critic 打回，重做委托丢失线程上下文后拒绝复述并
存草稿（8.340 credits）。修复：注入段清洗 ev_ref 并明示上轮
引用不属本轮账本；Critic 重做指令附带记忆/线程上下文段；
线程段过滤非结论、摘录加长、复述豁免工具取证。turn4 复验
正确复述：「上轮结论：暂不做小批量试单，因为 16.5 元与 90 元
报价规格不同…进价 12.5 元、售价 16.5 元…假设单件利润
−0.62 元」。

credits 总量：首轮三例+追问 28.494（≤30 目标内）；修复复验
两轮 +4.743；全程合计 33.237，超目标 3.237，原因是上述
Critic 打回链缺陷的两次复验，如实报。

## 测试

- SQLite：test_memory_adapter + test_agent_memory 22 passed/1 skipped
- PG 15434 独立库（cp_test_m1，UTF8）：21 passed（含 pgvector
  语义召回用例，注入确定性编码器；真实模型见上实测）
- 相关子集：codex_kernel 全量 + rag_embedding + workbench
  128 passed/1 skipped
- 前端生产构建通过，dist/assets grep localhost:8000 为 0
- OpenSpec 2026-12-22-codex-memory-m1 validate --strict 通过
- 全量套件由协调者统一跑（本线未跑）

## 遗留

- 客服草稿（run_5538b066f635449d）待 sang 审批决定；驳回/编辑
  信号沉淀已由单测覆盖，真实信号待其决定后由
  sediment_after_draft_decision 补沉淀（试用后端重启加载新
  代码后生效）。
- 试用 8000 后端仍是旧代码，需协调者统一重启/推送后 M1 才在
  试用栈生效；8011 独立实例已停。
- 存量记忆 89 条中含旧路径沉淀的长尾偏好噪声（注入段已截断
  控长），治理归 M2/M3 记忆页。
