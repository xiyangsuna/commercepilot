# 自我更新能力（线 B）：GitHub 工具侦察与集成流水线

用户要求（2026-12-16）：「自动分析 GitHub 项目、集成前先测试与判断、
能解决什么问题和怎么集成这些要说清楚」。本机制把「借用铁律」从人工
核查升级为产品内流水线：侦察 → 评分 → 沙箱测试 → 提案卡 → 审批 →
集成 → 回归 → 失败回滚，全程落库、管理端可见。

## 流水线

```
APScheduler 每日到期检查（周期 su_config.period_days，默认 7 天≈每周）
  └─ scout：GitHub 搜索（六类）+ 观察清单必评 → 真实元数据落 su_candidates
       └─ scoring：许可证25 + 活跃度25 + 契合度30 + 安全20（规则见 scoring.py）
            └─ 每类最高分未集成候选（≥50）生成提案卡 su_proposals
                 └─ sandbox：隔离 venv/临时目录验证（见下）
                      └─ pending_approval → 管理端审批卡
                           └─ integrator：依赖登记 + 借用清单写入
                                └─ 自动回归（pytest 子集）
                                     ├─ 通过 → integrated
                                     └─ 失败 → 自动回滚 rolled_back
```

六类：Agent 框架 / 工具与协议 / 数据源 / 记忆系统 / 评测体系 / UI 组件。
观察清单（WATCHLIST）含 langgraph、mcp python-sdk、cachetools、tenacity、
crawl4ai、mem0、letta、promptfoo、deepeval、assistant-ui，每轮必评。

## 评分模型（scoring.py，提案卡明示各维度分与理由）

- **许可证 25**：MIT/Apache-2.0/BSD/ISC/PSF 满分；MPL/EPL 12；
  GPL/AGPL/LGPL 标红 0 分 + `requires_manual_license_confirm`；未声明 5 分。
- **活跃度 25**：pushed_at 衰减（30 天内 25 / 90 天 20 / 180 天 12 /
  365 天 6 / 更久 0）；archived 直接 0 并标红。
- **契合度 30**：类别关键词命中（≤18）+ 星数梯度（≤7）+ 类别缺口权重（5）；
  已集成项目封顶 10 并标注，避免重复提案。
- **安全风险 20**：扣分制——仓库含安装脚本 −6、直接依赖 >30 个 −5 /
  >15 个 −3、open issues 占比异常 −3、fork −4、个人维护且低星 −3。
- 风险等级：low（宽松许可+安全≥14+总分≥70）/ high（copyleft 红标或
  archived）/ medium。

## 沙箱（sandbox.py，红线）

- 独立临时目录 + 独立 venv；环境变量白名单（不传 DATABASE_URL 与任何
  密钥，HOME 指向沙箱）；不连生产 PG、不碰生产数据。
- 只装官方包管理器发布的包：PyPI 仅 `--only-binary=:all:` 二进制包；
  禁止 curl|sh、禁止运行仓库自带安装脚本与未知二进制。
- 超时杀整个进程组；日志尾部落库、步骤留痕。
- 三种模式：`package_probe`（venv 装包 + 功能探针真实执行）、
  `npm_probe`（注册表元数据 + 安装脚本信号，不执行包代码，前端集成
  须走构建回归）、`static_probe`（许可证文件/测试目录/安装脚本静态
  核查，不执行仓库代码）。模式在提案卡明示，不冒充。

## 提案卡与审批门

提案卡字段：解决什么问题（类别缺口 + 候选事实）→ 怎么集成
（装包/模式 + 步骤 + 代码落点）→ 四维评分与理由 → 沙箱证据 →
成本与风险（含许可证人工确认标）→ 替代现有哪块 → 回滚步骤 →
运营端一句话能力摘要。

状态机：candidate → testing → pending_approval → approved →
integrating → integrated / rejected / failed / rolled_back。
审批门硬约束：`integrate()` 只接受 approved 且沙箱通过的提案，
非法迁移抛错。自动集成策略默认关闭；管理端开启后，仅「低风险 +
沙箱全绿 + 总分 ≥ auto_min_score（默认 80）+ 无许可证人工确认标」
的提案自动审批集成。

## 集成与回滚（integrator.py）

- PyPI 包：requirements.txt 登记锁定版本（`# self-update:<提案id>`
  标记行）+ 当前解释器 pip install 官方包 + docs/borrow-list.md
  标记块写入。
- npm 包：登记集成记录与借用清单，依赖安装由前端构建流程执行
  （诚实标注）。
- 模式借鉴：登记借用清单，适配代码由开发线落地。
- 回归：子进程跑 `tests/test_self_update.py + tests/test_health_ready.py`
  （600s 超时）；失败自动回滚（移除依赖行 + 借用块，状态 rolled_back，
  原因留痕）。人工回滚走同一路径。

## 可见性与配置

- 管理端「开放与集成 → 自我更新」：侦察报告、候选评分表、提案卡
  详情与审批/集成/回滚、集成记录、策略配置（周期/自动集成开关/
  沙箱上限等），可手动触发一轮。
- 运营端「今日行动」摘要卡：只看结果（本期新增能力一句话 +
  待审批数），无治理细节。
- API：`/api/admin/self-update/*`（admin/owner，中间件 ADMIN_ONLY
  覆盖）、`/api/self-update/summary`（登录用户）。
- 数据表：su_scout_runs / su_candidates / su_proposals /
  su_integrations / su_config（守卫式增量建表，PG/SQLite 双模式）。

部署注意：侦察需出网访问 GitHub/PyPI/npm；受限网络环境须给后端进程
注入 HTTPS_PROXY（与 sources.public_sources 同口径，显式代理 +
trust_env=False + 系统 CA）。试用栈后端 unit 已增加 proxy.env
EnvironmentFile。

## 本轮真跑记录

见 backend/evidence/agent-ux/self-update/（侦察报告 JSON、提案卡、
闭环记录与摘要 md）。本轮闭环：tkem/cachetools（MIT）经侦察→沙箱
（隔离 venv 安装 + TTLCache 功能探针）→审批→集成（requirements 登记
+ github_client.py TTLCache 真实落点）→回归通过；assistant-ui Tool UI
与 Freefall 连接器以 backfill 方式补录闭环记录（本轮他线已集成）。
