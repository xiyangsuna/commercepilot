# real-store-loop Specification

## ADDED Requirements

### Requirement: 真实店铺任务锁定逐项审批
真实店铺 run 的审批模式 SHALL 系统层锁定 per_item；session/off
免审批档对锁定 run MUST NOT 生效，auto_approve 恒为 False。

#### Scenario: 免审批档下真实店铺任务仍停卡
- **WHEN** owner 持久化档位为 off 且 run 标记 real_store
- **THEN** run_mode 为 per_item 且 auto_approve 为 False

### Requirement: 草稿登记与敏感词词检
草稿任务 SHALL 登记面（listing/support）、类型、发布前基线快照、
草稿文本；含平台敏感词（ChatGPT/GPT）的草稿 MUST NOT 被批准。

#### Scenario: 敏感词草稿批准被拒
- **WHEN** 草稿含敏感词且尝试批准
- **THEN** 批准被拒绝并返回词检原因，状态不变

### Requirement: 修改率双口径分级
审批 SHALL 按 diff 字符占比自动分级（直接通过/小改≤20%/大改/否决），
人工标记 SHALL 优先于自动分级；看板分面报直接+小改占比。

#### Scenario: 人工标记覆盖自动分级
- **WHEN** 自动分级为小改但 sang 标记大改
- **THEN** 最终分级为大改且看板按大改计数

### Requirement: 使用登记与结果回填
实际使用 SHALL 仅计批准后登记时间+落点者；D+7/D+14 回填 SHALL
记录 outcome，未回填者标注原因，不编造结果。

#### Scenario: 只批准未登记不计使用
- **WHEN** 草稿已批准但未登记使用
- **THEN** 看板实际使用数不含该草稿
