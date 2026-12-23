# codex-kernel

## ADDED Requirements

### Requirement: Codex thread 连续性（resume 优先 + 摘要注入）

同 CP 线程（task_id）的新一轮 Codex run SHALL 优先以
`thread/resume` 复用上一轮 codex_thread_id；resume 不可用
（无上一轮映射/进程重启后线程不存在/RPC 失败）SHALL 回退
`thread/start` 新建并诚实标注。因委托模型（Qoder）经
responses_router 只可见末条用户消息、Codex thread 历史不达委托
侧，turn_index>1 时 prompt SHALL 注入线程上下文段（thread 摘要
结论/关键数字/纠正 + 近 2 轮目标与结论摘录，截断控长，标注为
上下文非证据），使多轮追问可引用上轮结论。连续性方式
（resume/start、注入轮数）SHALL 落 memory.recalled 事件的
continuity 字段可查。意图分类 SHALL 只依据【本轮任务】段，
记忆/线程上下文段不得污染路由判定；委托任务 SHALL 含完整
prompt（记忆与上轮上下文对委托模型可见）。

#### Scenario: 多轮追问引用上轮

- **WHEN** 同线程第二轮追问「那按上轮结论，毛利大概多少」
- **THEN** 本轮 prompt 含上轮结论摘录（及 resume 尝试记录），
  回答引用上轮数字而非失忆重开或编造

#### Scenario: resume 失败回退

- **WHEN** 上一轮 codex_thread_id 已失效（进程/rollout 不存在）
- **THEN** 回退新建 thread，continuity 标注 resume_failed 并带
  原因，线程上下文注入仍保证追问连续性，任务不中断
