# Tasks: deep2-docs

## 1. OpenSpec
- [x] 1.1 proposal + spec delta（project-docs）+ tasks
- [x] 1.2 openspec validate deep2-docs --strict 通过

## 2. 证据核对
- [x] 2.1 逐项核对引用数字的证据来源（测试数 collect、微调 v2、Judge
  基线、RAG A/B、对抗集 32、覆盖率门禁、分析链六阶段、性能 1818ms、
  Muse 桥接、Postgres 迁移），记录写入 backend/evidence/deep2-docs/

## 3. 能力矩阵（docs/capability-matrix.md）
- [x] 3.1 更新过期口径：自动化测试 721、微调 v2 已具备、LLM Judge 基线、
  向量路 A/B、Postgres 迁移、数据库/SQL 状态
- [x] 3.2 每项能力补证据路径；needs_key 项明示
- [x] 3.3 新增第二轮深度优化节（九域+团队中心、六阶段链、真实感重构、
  性能、登录竞态）+ 待 A-F 更新 HTML 注释标记

## 4. 面试讲述稿（docs/interview.md）
- [x] 4.1 更新主线：企业级五件闭环、九域、团队中心、分析链六阶段、
  评测数字、桥接守卫、性能、登录竞态；每点附数字与证据位置
- [x] 4.2 新增数字速查表与诚实口径节（跑过/pipeline-ready/needs_key）

## 5. README 与索引
- [x] 5.1 README 功能/架构/数字同步（721 测试、微调 v2、九域、六阶段、
  路线图），英文摘要同步
- [x] 5.2 文档索引补齐新文档；新增 docs/README.md 索引

## 6. 收尾
- [x] 6.1 一致性复查：三份文档数字互相对照、无过期口径残留
- [x] 6.2 openspec archive deep2-docs -y + validate --all --strict
