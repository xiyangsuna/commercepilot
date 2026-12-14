# project-docs Specification

## Purpose

保证 CommercePilot 对外文档（能力矩阵、面试讲述稿、README、文档索引）
与仓库真实状态一致：每个数字有证据路径、needs_key 明示、未验证标注，
供求职讲述与协调者集成 A-F/H 线新数字时按标记合并。

## Requirements

### Requirement: 能力矩阵数字证据标注

docs/capability-matrix.md 中每项能力的已具备/部分状态 SHALL 附证据路径
（代码、测试或 backend/evidence/、docs/eval/ 文件）；无证据的数字
MUST NOT 写入，查不到证据者 SHALL 标注「未验证」。需用户密钥或注册
才能实测的能力 SHALL 明示 needs_key/needs_license 及其解锁路径，
MUST NOT 以骨架或 mock 证据冒充真实连通。

#### Scenario: 微调状态更新

- **WHEN** 微调 v2 评估证据存在（backend/evidence/deep-finetune/）
- **THEN** 矩阵微调行标注已具备并写明 0.9429 与规则 0.600、基座
  0.200、v1 0.571 的对比及证据路径

#### Scenario: needs_key 明示

- **WHEN** 能力依赖用户未提供的密钥（如联盟 API、Langfuse）
- **THEN** 矩阵标注 needs_key 与解锁路径，不标注为已具备

### Requirement: 面试讲述稿诚实口径

docs/interview.md 的每个讲述点 SHALL 附实测数字与证据位置；已真实
运行的能力写「跑过」及结果，仅有管线/骨架的能力 SHALL 注明
pipeline-ready，未验证者标注未验证。讲述稿 MUST NOT 把演示数据、
mock 全链路或桥接代答表述为真实生产流量结论。

#### Scenario: 讲述点附证据

- **WHEN** 讲述稿陈述评测或微调数字
- **THEN** 同段给出 docs/eval/ 或 backend/evidence/ 证据路径

### Requirement: README 与现状一致

README.md 的功能、架构与数字 SHALL 与仓库当前状态一致（测试数以
pytest collect 实测为准，微调/评测数字以 docs/eval/ 与 evidence 为
准）；中英双语摘要 SHALL 同步更新；文档索引 SHALL 覆盖 docs/ 下全部
主要文档。README MUST NOT 保留与证据矛盾的过期数字。

#### Scenario: 测试数同步

- **WHEN** pytest collect 实测为 721 项
- **THEN** README 测试节写 721 项并注明 collect 口径

### Requirement: 待集成数字标记

第二轮 A-F 线新数字尚未产出时，能力矩阵 SHALL 以 HTML 注释标记待
填充位置（注明期望数字与来源线），供协调者集成时合并；标记处在
新数字落地前 MUST NOT 预填估算值。

#### Scenario: 待填充位置可见

- **WHEN** 协调者打开能力矩阵集成 A-F 新数字
- **THEN** 可按 `待A-F更新` 注释定位每个待填充位置
