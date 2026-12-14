# enterprise-foundation Specification

## ADDED Requirements

### Requirement: 开放注册与注册开关

系统 SHALL 提供公开注册端点 `POST /api/auth/register`：校验用户名格式
（1–64 位字母/数字/下划线/点/连字符）与密码强度（8–128 位、同时含字母
与数字、不得与用户名相同、拒绝常见弱口令），校验失败返回 422 中文提示；
用户名已存在返回 409 中文提示；注册成功创建 operator 角色账号并写审计
`user.register`，MUST NOT 自动登录。注册 SHALL 受现有三档限流中间件
覆盖并另加注册专用 IP 计数限流，超限返回 429 中文提示。注册开关 SHALL
默认开启、可由 admin/owner 经 `PUT /api/accounts/settings/registration`
关闭并持久化；关闭后注册返回 403 中文提示（「注册已关闭，请联系管理员
开通账号」）。`GET /api/auth/register/status` SHALL 公开返回开关状态供
前端显隐注册入口。

#### Scenario: 注册成功后可登录

- **WHEN** 未登录用户以合规用户名与强密码注册
- **THEN** 返回 201 与 operator 角色，随后可用该账号登录运营端

#### Scenario: 弱密码与重复用户名被拒

- **WHEN** 注册密码不足 8 位或缺字母/数字，或用户名已存在
- **THEN** 分别返回 422 强度中文提示或 409「用户名已存在」，不创建账号

#### Scenario: 注册开关关闭

- **WHEN** 管理员关闭注册开关后未登录用户尝试注册
- **THEN** 返回 403 中文提示，注册状态接口返回 enabled=false

### Requirement: 所有者账号与不可停用降权

系统 SHALL 在启动时按 env `OWNER_USERNAME`/`OWNER_PASSWORD` 幂等创建
所有者账号（role=owner、is_superuser=1）；同名既有账号 SHALL 提升为
owner 并保留原密码；env 密码仅首次创建时以哈希写入，MUST NOT 以明文
写入仓库、文档或证据。owner SHALL 拥有 admin 全部权限（管理端接口与
双前端）并可管理 admin/operator 账号。任何账号（含 owner 自身）经管理
接口停用、降权或重置 owner 密码 SHALL 被拒绝（409 中文提示）。Muse
桥接所有者守卫 SHALL 识别 owner 角色与 `OWNER_USERNAME` 为所有者本人，
非所有者拒绝口径不变。

#### Scenario: owner 引导幂等

- **WHEN** 以相同 OWNER env 重复执行引导
- **THEN** 仅存在一个 owner 账号，密码哈希不被覆盖

#### Scenario: owner 不可停用或降权

- **WHEN** owner 或 admin 尝试停用 owner 账号或将其角色改为 admin/operator
- **THEN** 返回 409 中文提示，owner 账号状态不变

#### Scenario: 桥接守卫识别 owner

- **WHEN** owner 角色账号触发 Muse 桥接
- **THEN** 守卫放行；operator/admin 非所有者账号触发时仍被拒绝

### Requirement: 账号自助与登录锁定

系统 SHALL 提供改密码（校验旧密码、新密码强度校验、新旧不得相同，
成功后撤销该账号其他会话并写审计）、会话列表（仅本人会话，标注当前
会话）、踢出单个其他会话与一键撤销其他会话。登录失败锁定 SHALL 按
IP+用户名计数：连续失败达阈值（默认 5）后锁定（默认 300 秒），锁定
期间登录返回 429 中文提示并包含剩余时间（`retry_after_seconds` 与
Retry-After 头）；锁定到期或登录成功后计数清零。被停用账号以正确密码
登录 SHALL 返回 401 中文提示「该账号已被停用，请联系管理员启用」；
密码错误仍返回通用 401 不泄露账号状态。

#### Scenario: 改密码后旧密码失效且其他会话被踢

- **WHEN** 用户改密码成功
- **THEN** 旧密码登录被拒、新密码可登录，改密前的其他会话失效

#### Scenario: 连续失败锁定并提示剩余时间

- **WHEN** 同一 IP+用户名连续失败 5 次后再次尝试登录（即使密码正确）
- **THEN** 返回 429 中文锁定提示，含剩余秒数

#### Scenario: 停用账号登录被拒

- **WHEN** 管理员停用账号后该账号以正确密码登录
- **THEN** 返回 401 中文停用提示，既有会话同时失效

### Requirement: 用户管理权限矩阵

用户管理接口（改角色/停用/启用/重置密码）SHALL 在接口层强制矩阵：
operator 调用一律 403；admin 仅可操作 operator 目标且 MUST NOT 将其
提升为 admin；owner 可操作 admin 与 operator 目标；目标为 owner 时
一律 409 拒绝；任何人 MUST NOT 停用或降级自己；停用/降级最后一个
启用 admin SHALL 被 409 拒绝，除非存在启用中的 owner。重置密码 SHALL
校验强度、撤销目标全部会话并写审计。角色变更对既有会话即时生效，
停用即撤销目标全部会话。

#### Scenario: admin 操作 admin 被拒、owner 可操作

- **WHEN** admin 尝试停用另一 admin，owner 尝试同一操作
- **THEN** admin 得 403，owner 操作成功且目标会话失效

#### Scenario: operator 调管理接口被拒

- **WHEN** operator 调用用户管理或注册开关接口
- **THEN** 返回 403 且错误码为 forbidden

#### Scenario: 重置密码后旧密码失效

- **WHEN** 管理员重置用户密码
- **THEN** 旧密码登录被拒、新密码可登录，目标既有会话失效
