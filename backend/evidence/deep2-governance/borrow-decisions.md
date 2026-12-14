# 借用决策清单（铁律：GitHub 有现成实现直接集成，不重复造轮子）

核查日期：2026-12-14。原则：先查官方开放平台与成熟 GitHub 项目（许可证/活跃度/契合度），能借集成、自研只写薄适配；无成熟项目覆盖才自研并注明核查结论。

| 组件 | 采用项目 | 许可证 | 集成方式 | 说明 |
|---|---|---|---|---|
| 认证/用户/会话底座 | fastapi-users 15.0.5（+ fastapi-users-db-sqlalchemy） | MIT | 已集成（仓库既有），治理平面只读复用 users/sessions/login_lockouts | 治理不自研登录/密码/会话，权限点为其上的薄适配层 |
| 权限矩阵引擎 | Casbin（pycasbin）已核查 | Apache-2.0 | 未直接引入：P 线文件边界不含 requirements.txt，无法合规新增依赖；治理层实现等价 RBAC 语义（subject=用户/角色，object=治理端点，action=权限点）的薄适配，策略存 gov_custom_roles | 升级路径：协调者放开依赖后可平滑替换为 Casbin Enforcer（策略表结构已按 RBAC 建模）；单商家三级角色+19 权限点场景下薄适配无功能缺口 |
| 数据表格 | TanStack Table 8.21.3 | MIT | 已集成（仓库既有），治理页全部复用 shared DataTable | 搜索/排序/分页不自研 |
| 图表 | Recharts 3.11.3 | MIT | 已集成（仓库既有），数据统计/成本趋势直接使用 | 不自研图表渲染 |
| UI 原子组件 | Radix UI（Switch/Checkbox/Tabs/Select 等） | MIT | 已集成，治理页开关/权限点勾选/页签复用 | 不自研交互组件 |
| 图标 | lucide-react | ISC | 已集成，菜单图标复用 | — |
| 密钥加密 | cryptography Fernet 51.0.1 | Apache-2.0/BSD | 已集成（L 线模型密钥同款），Webhook 签名密钥加密存储复用同一模式 | 不自研加密 |
| 定时/调度 | APScheduler 3.11.3 | MIT | 已集成（底座），治理不新增调度器 | — |
| 组织树渲染 | react-arborist 已核查 | MIT | 未引入：package.json 不在 P 线文件边界；部门树为单商家浅层树（≤数十节点），用递归列表薄渲染（Radix+lucide） | 若部门规模扩大，协调者放开依赖后可替换 |
| 网页发布链接 | 无成熟项目覆盖（核查结论） | — | 自研薄层：stdlib secrets 生成不可猜 slug + 站内真实内容快照 + 脱敏；签名/分享模式对齐仓库既有 HMAC 签名 URL 审批实现 | 外部发布平台（静态托管等）与「站内真实数据一键发布+下线+统计」不契合，且引入外部服务违背单商家自托管口径 |
| Webhook 签名 | 无需引入库（核查结论） | — | HMAC-SHA256 标准签名（Stripe 式 `t=,v1=` 头），Python stdlib hmac/hashlib | 业界标准做法即标准库实现，引入 SDK 无增益 |
| CSV 导出 | 无需引入库 | — | Python stdlib csv | — |
| 用量计量 | 无成熟项目覆盖（核查结论） | — | 复用仓库既有 llm_usage 成本台账（与 /api/llm/costs 同源）做归集适配 | 外部计量服务（如 OpenMeter）需独立部署，与单机 SQLite 部署不契合；台账本身已是成熟内建实现 |
| IP 白名单判定 | 无需引入库 | — | Python stdlib ipaddress（CIDR 判定） | — |

自研项（均注明核查结论）：治理业务编排（组织/配额/发布/资产上下线状态机）为本产品域逻辑，无成熟开源后台可直接覆盖单商家电商治理语义；其通用子件（表格/图表/开关/加密/会话）已全部借用上表成熟项目，自研仅为薄适配与域规则。
