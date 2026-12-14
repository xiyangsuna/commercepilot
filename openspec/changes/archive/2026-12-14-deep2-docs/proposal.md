# Change: 文档与讲述同步到第二轮深度优化真实状态（deep2-docs，G 线）

## Why

第二轮深度优化（企业级五件闭环深化、九域重组、Agent 团队中心、分析链
六阶段、真实感重构）集成后，三份对外文档与真实状态脱节：能力矩阵仍有
「微调准确率未超规则基线」「LLM Judge 待 key」「自动化测试 204 项」等
过期口径；面试讲述稿停留在 v0.2，未覆盖企业级闭环、九域、团队中心与
最新评测数字；README 测试数（359）、微调数字（v1）与架构叙事过期，
文档索引缺新评测报告。求职讲述要求每个数字可点开证据、口径诚实
（跑过的写跑过，pipeline-ready 注明，needs_key 明示），故本变更只做
文档同步，不改代码与评测数字文件。

## What Changes

- docs/capability-matrix.md：不推翻结构，更新状态与数字——自动化测试
  721 项（pytest collect 实测 2026-12-14）、微调 v2 0.9429（规则
  0.600/基座 0.200/v1 0.571，难子集 0.30→0.90）升为已具备、LLM Judge
  桥接真跑基线（26/26，一致率 1.0/κ 1.0）、对抗集 32 例、覆盖率门禁
  70% 达标、embedding A/B 未达标保留 TF-IDF、Postgres 迁移实测 26 表
  all_match；每项能力补证据路径；needs_key 项明示；新增「第二轮深度
  优化（2026-12-14）」节汇总九域+团队中心、分析链六阶段、真实感重构、
  性能（KPI 可见 1818ms≈2 秒）、登录竞态根治，并以 HTML 注释标记待
  A-F 线新数字填充位置。
- docs/interview.md：讲述稿更新到最新证据——企业级五件闭环、九域重组、
  Agent 团队中心、分析链六阶段、评测体系数字、Muse 桥接所有者守卫、
  性能优化、登录竞态根治；每点附数字与证据位置；新增数字速查表与
  「跑过 / pipeline-ready / needs_key」诚实口径节。
- README.md：功能/架构/数字与现状一致——九域+团队中心导航、分析链六
  阶段、测试 721 项、微调 v2 数字、评测新数字、路线图更新（已完成项
  移出待办）；中英双语保持同步；文档索引补齐 llm-judge-baseline、
  rag-ab-report 与连接器子文档。
- docs/README.md（索引类文件）：新增 docs 目录索引，汇总全部文档与
  证据目录入口。
- backend/evidence/deep2-docs/：核对记录（每个引用数字的证据来源与
  核对方式）。

## Impact

- 修改文件：docs/capability-matrix.md、docs/interview.md、README.md。
- 新增文件：docs/README.md、backend/evidence/deep2-docs/check-record.md、
  openspec/changes/deep2-docs/（本变更）。
- 不改：代码、测试、docs/eval/ 下评测数字文件（只引用）；不推送 GitHub。
- A-F 线新数字产出后由协调者按矩阵内 HTML 注释标记合并。
