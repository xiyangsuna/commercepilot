# Tasks: codex-workbench-freefall

## 0. 契约先行
- [x] 0.1 OpenSpec 变更建立并 validate --strict 通过
- [x] 0.2 Thread/Turn/Steer/Grants/流式事件 API 契约固定，前后端共用口径
- [x] 0.3 Freefall 研读与借用决策落 docs/borrow-list.md（MIT/活跃度/契合度）

## 1. 后端：Thread/Turn + Steer + 流式 + 会话授权
- [x] 1.1 threads 增量迁移（runs.thread_id/turn_index 或 threads 表，
      备份核查唯一键、失败不删原表、旧入口历史可读）
- [x] 1.2 /api/agent/threads 集合与 /turns 多轮续跑（继承结论/成果引用）
- [x] 1.3 Steer 队列：幂等落库、steer.received/applied 事件、终态拒绝
- [x] 1.4 协作式取消令牌树：在途工具收取消、迟到结果不触发写动作
- [x] 1.5 流式输出：message.delta 事件（seq 保序/可补发）；无流 provider
      不造假 delta
- [x] 1.6 会话级授权 session_grants：创建/撤销/审计、跨线程不生效
- [x] 1.7 新验收指标：steer 生效延迟、流式首 token 延迟实测落证据
- [x] 1.8 性能预算：核心读 P95≤200ms、线程列表首屏≤1s、受理 p95≤1s、
      事件可见 p95≤1s；新接口索引+分页；边栏「线程服务未就绪」横幅消除
- [x] 1.9 旧接口兼容：任务中心旧入口历史可读、历史 run 线程派生可达；
      新接口契约测试齐全

## 2. 前端：Codex App 蓝本重写
- [x] 2.1 聊天流组件借用：集成 assistant-ui 原语（MIT）或完整对齐其设计语言；
      审批卡参考 signoff-ui、线程 UI 参考 acp-ui；决策落 borrow-list
- [x] 2.1b 视觉标准：8px 间距体系、细边框+微阴影、工具行 hover 展开、
      状态点呼吸动画、空状态与骨架屏、移动端抽屉式边栏
- [x] 2.2 窄边栏：新建任务、线程按时间分组、搜索、Cmd+K、底部用户区
- [x] 2.3 对话流：工具紧凑行、计划清单实时勾选、摘要折叠、成果文件卡
- [x] 2.4 审批卡内嵌对话流（Diff 式详情+批准/拒绝/编辑）与证据展开
- [x] 2.5 底部输入框：模型选择、steer 插话、停止按钮/Esc、语音输入
- [x] 2.6 会话授权管理 UI（已授权工具列表+撤销）
- [x] 2.7 移动端分区适配；构建后 grep dist/assets 无 localhost:8000

## 3. Freefall 集成：浏览器工具 + dry-run + 两级模型
- [x] 3.1 浏览器工具注册（元数据分级、截图取证、域名白名单、needs_config）
- [x] 3.2 dry-run 预览：commit 工具只产预览 artifact，零副作用测试证明
- [x] 3.3 两级模型分工配置（PLANNER/DECIDER，未配置诚实回退标注）
- [x] 3.4 浏览器工具 MCP 注册对齐；fake driver 逻辑层测试
- [x] 3.5 Freefall 深度集成映射表落 docs/codex-workbench-freefall.md
      （机制→落点→实现状态，逐项研读架构/planner-decider/流式/dry-run/
      安全门/Esc/MCP/provider/测试方式）
- [x] 3.6 两级模型深化：decider 做工具路由/风险分级/审批分诊，决策落事件
      可审计，未配置诚实回退（单模型/本地启发式标注）
- [x] 3.7 Dry-run 预览深化：所有写动作预览（将执行/预期效果/影响/回滚），
      零副作用测试覆盖浏览器与非浏览器 commit 工具
- [x] 3.8 实时流式交互：浏览器「看屏幕→决策→动作→再观察」循环帧证据，
      Esc/停止端到端中断
- [x] 3.9 MCP 暴露：工具注册表对外 MCP server（只读+草稿默认，写走审批），
      MCP 写调用被审批拦截有测试证明

## 4. 全模块优化与融合审查
- [x] 4.1 审查清单落 docs/module-fusion-review.md（九域+管理端逐模块处置与理由）
- [x] 4.2 低风险融入落地：业务页「让 Agent 处理」带上下文建线程
- [x] 4.3 成果回落业务页入口/徽标；待我处理与工作台审批流同源
- [x] 4.4 大改动（合并/降级/导航重组）清单化待用户拍板，不擅自删除模块

## 5. 去拥挤与能力聚合（用户 11:22 反馈）
- [x] 5.1 默认两栏：成果栏默认收起（抽屉/对话内卡呈现），应用导航并入边栏
- [x] 5.2 五大闭环主界面一等入口：建议卡 + 输入框能力 chip 带上下文建线程
- [x] 5.3 线程列表筛选吸收任务与运行/成果中心；待我处理并入角标+线程审批
- [x] 5.4 业务数据降级为边栏二级分组；旧路由兼容重定向全核验
- [x] 5.5 融合审查清单定版（docs/module-fusion-review.md 口径更新）
- [x] 5.6 截图以「不拥挤」为硬标准验收（默认两栏、首屏密度下降）

## 6. 数据真实性与真实回答链路（用户 11:24）
- [x] 6.1 crawl4ai 抽取层集成（结构化证据：来源/时间/哈希/置信度，robots/限流）
- [x] 6.2 browser-use 模式强化浏览器工具（禁用 stealth/过 bot 墙，借用决策落 borrow-list）
- [x] 6.3 真实性硬门：抽取证据分级、单抽取源不 go、无证据不结论回归测试
- [x] 6.4 链路事件完备化：计划理由/工具参数耗时证据/反思/补查/Critic/结论引用
- [x] 6.5 禁止瞬间出答案：全路径真实步骤事件，规则路径明示，证据不足停结论
- [x] 6.6 新指标实测：首个工具事件延迟、平均工具数、证据引用覆盖率、拦截率

## 7. 管理端同步更新（用户 11:36）
- [x] 7.1 Thread/Turn 运行治理（线程审计、steer 记录、取消原因）
- [x] 7.2 会话级授权管理（查看/撤销/使用审计）
- [x] 7.3 两级模型配置（规划/决策模型生效版本与运行引用）
- [x] 7.4 数据源治理新增 Crawl4AI（启停/置信等级/白名单/限流）
- [x] 7.5 浏览器工具治理（启停/允许域名/dry-run 默认策略）
- [x] 7.6 MCP 对外暴露配置（工具清单分级，写走审批明示）
- [x] 7.7 评测门禁新增指标（证据覆盖率/拦截率/steer 延迟/dry-run 零副作用）
- [x] 7.8 管理端截图补齐（admin- 前缀落 v19 目录）

## 8. 集成验证与交付
- [x] 8.1 全量验证：PG 测试 0 failed、前端构建、openspec validate --all --strict
- [x] 8.2 验收指标汇总（steer 延迟/首 token/dry-run 零副作用）落证据
- [x] 8.3 文档同步：docs/codex-workbench-freefall.md、completeness-matrix、
      agent-book-mapping、README 中英
- [x] 8.4 截图 v18 落 docs/screenshots/v18-codex-workbench/（按 Codex 蓝本对照）
- [x] 8.5 归档本 change，修正 Purpose 占位句
- [x] 8.6 试用栈部署（本地全量验证后）并验证 health 与 owner 登录
