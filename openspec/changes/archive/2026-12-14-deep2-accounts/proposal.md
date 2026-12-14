# Change: 登录与账号体系改造（deep2-accounts，I 线）

## Why

第二轮深度优化把登录从「管理员手工建号」升级为开放注册 + 所有者特殊账号
+ 账号自助的完整账号体系，现状缺口：

- 无自助注册：新用户只能等 admin 在后台建号；无注册开关，开放注册后
  需要可由管理后台关闭。
- 无所有者（owner）角色：现仅 admin/operator 两角色，商家本人账号与
  普通管理员无区别；需要 env 引导的 owner 账号（权限含 admin 全部 +
  用户管理/角色变更/停用启用/重置密码），且 owner 不可被停用/降权。
- 账号自助不完整：改密码已有端点但无强度校验、无改密后会话处置；
  无会话列表/踢出其他会话；登录失败锁定只有计数无剩余时间提示。
- 用户管理不完整：管理后台缺重置密码接口；改角色/停用仅有
  platform_router 的旧 PATCH（admin-only，owner 引入后 owner 会被其
  角色检查拒绝），需要承接 owner/admin/operator 三级矩阵的新接口。

登录竞态修复（会话以 Cookie 实际 token 落库）为既有根治成果，本变更
改 auth 时 MUST NOT 回退。

## What Changes

- 开放注册（`backend/app/accounts_router.py` 新文件）：
  `POST /api/auth/register`（公开）用户名/密码注册，强度校验（8–128 位、
  含字母与数字、不与用户名相同、常见弱口令拒绝）、重复用户名 409 中文
  提示、默认 operator 角色；防滥用复用现有三档限流（平台限流中间件
  写档自动覆盖）+ 注册专用 IP 计数（redis_util 计数，超限 429 中文）；
  `GET /api/auth/register/status`（公开）供前端决定是否展示注册入口；
  注册开关存 `account_settings` 表（懒建表，默认开，env
  `REGISTRATION_ENABLED` 作初始缺省），管理接口
  `GET/PUT /api/accounts/settings/registration`（admin/owner）。
  注册成功不自动登录，前端引导回登录页。
- 所有者账号：`config.py` 读 `OWNER_USERNAME`/`OWNER_PASSWORD`；
  `auth.bootstrap_owner()` 首次启动幂等创建（role=owner、
  is_superuser=1）；同名既有账号则提升为 owner 且保留原密码（env 密码
  仅首次创建时写入，绝不落盘明文）；已有 admin 账号保留兼容。
  owner 权限含 admin 全部（鉴权中间件 admin-like 放行、双前端），
  且不可被停用/降权/经管理接口重置密码（接口层强制，含 owner 自身）。
  Muse 桥接守卫 `_guard_owner_only` 扩展识别 owner 角色与
  `OWNER_USERNAME`，非所有者拒绝口径不变。
- 账号自助：改密码强化（旧密码校验、强度校验、新旧不得相同、改密后
  撤销其他会话、写审计）；会话管理 `GET /api/accounts/sessions`、
  `DELETE /api/accounts/sessions/{session_id}`、
  `POST /api/accounts/sessions/revoke-others`（仅本人会话）；
  登录失败锁定落 `login_lockouts` 表（懒建表）：同 IP+用户名连续失败
  达阈值（默认 5 次，env 可调）锁定（默认 300 秒，env 可调），锁定期间
  返回 429 中文提示含剩余时间与 `retry_after_seconds`；成功登录清零；
  停用账号以正确密码登录返回 401 中文「该账号已被停用」提示。
- 用户管理补齐（accounts_router）：`PATCH /api/accounts/users/{id}`
  改角色/停用/启用、`POST /api/accounts/users/{id}/reset-password`
  重置密码（撤销目标全部会话）；权限矩阵接口层强制：admin 仅可操作
  operator 目标且不得提升至 admin；owner 可操作 admin/operator；
  owner 目标一律拒绝；不得停用/降级自己；最后一个启用 admin 的保护
  在存在启用 owner 时放宽（owner 保留管理能力）。旧
  `PATCH /api/auth/users/{id}`（platform_router）保持兼容不改动，
  前端切换至新接口。`auth.py` 的用户列表/建号接口放行 owner
  （建号保留 admin 可建 admin 的既有兼容口径，role=owner 不可经接口
  创建）。
- 前端：新增注册页组件（用户名/密码/确认密码、强度校验、友好中文
  错误+恢复动作），登录页（运营端）加入口并按注册开关显隐；管理后台
  用户页补注册开关、重置密码、owner 标识与矩阵化控件禁用；owner
  角色贯通前端会话与路由守卫（admin-like）。注册与登录全程零异常
  外抛（友好中文文案）。
- 测试与证据：`backend/tests/test_accounts.py` 全链路（注册→登录→
  改密码→管理员停用→被停用登录被拒）与权限矩阵（owner 不可停用/降权、
  operator 调管理接口 403、注册开关关闭后注册被拒、锁定剩余时间、
  会话踢出、桥接守卫识别 owner）；截图
  `docs/screenshots/v13-register.png`、`v13-admin-users.png`
  （Playwright 本地、独立端口 8001+临时 DB，不碰试用 8000）；
  证据落 `backend/evidence/deep2-accounts/`。

## Impact

- 新增文件：backend/app/accounts_router.py、backend/tests/test_accounts.py、
  frontend/src/components/RegisterPage.tsx、backend/evidence/deep2-accounts/、
  openspec/changes/deep2-accounts/、docs/screenshots/v13-*.png。
- 修改文件：backend/app/auth.py（owner 角色/矩阵、锁定、改密强化、
  公开路径与管理路径登记）、backend/app/config.py（owner env 读取与
  桥接所有者口径）、backend/app/agents/muse_bridge.py（守卫识别 owner
  的最小改动）、frontend/src/auth.ts、frontend/src/components/LoginPage.tsx、
  frontend/src/components/admin/AdminPages.tsx（用户页部分）、
  frontend/src/api.ts（账号接口方法增补）、frontend/src/types.ts
  （BackendUser role 增 owner）、frontend/src/AdminApp.tsx 与
  frontend/src/App.tsx（owner 路由守卫最小改动）。
- 不改：main.py（accounts_router 注册与 bootstrap_owner 启动调用由
  协调者按汇报片段合并）、db.py、platform_router.py、其他业务模块、
  README、能力矩阵；不重启试用后端 8000；不推送 GitHub。
- 数据库：不改 db.py schema；`account_settings` 与 `login_lockouts`
  两张小表由 accounts/auth 代码懒建（CREATE TABLE IF NOT EXISTS），
  旧库自动获得。
