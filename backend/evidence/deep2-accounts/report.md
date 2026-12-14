# deep2-accounts 证据报告（I 线：登录与账号体系）

实测环境：pytest 隔离临时 DB；截图与实机链路为独立端口 8001 +
临时 DB（/tmp/cp-accounts-shot，临时 owner/admin env），试用后端 8000
全程未重启、未触碰。owner/admin 密码均为测试专用临时 env 值，未写入
仓库/文档明文（截图脚本内为一次性测试口令，非真实凭据）。

## 1. 注册

- `POST /api/auth/register`（公开）：用户名 3–64 位
  `^[A-Za-z0-9_.\-]+$`；密码强度 8–128 位、含字母+数字、不与用户名
  相同、常见弱口令拒绝（422 中文）；重复用户名 409「用户名已存在，
  请换一个或直接登录」；`OWNER_USERNAME` 同名注册 409 拒绝防抢注；
  成功 201、默认 operator、不自动登录、审计 `user.register`。
- 防滥用：平台三档限流中间件写档自动覆盖 + 注册专用 IP 计数
  （redis_util，默认 10 次/小时，env `REGISTER_RATE_LIMIT_PER_HOUR`），
  超限 429 中文。
- 注册开关：`account_settings` 表懒建（不改 db.py schema），默认开，
  env `REGISTRATION_ENABLED` 作初始缺省；`GET/PUT
  /api/accounts/settings/registration`（admin/owner）；关闭后注册 403
  「注册已关闭，请联系管理员开通账号」；`GET /api/auth/register/status`
  公开供前端显隐入口。
- 前端：运营端登录页「还没有账号？立即注册」入口（按开关显隐，关闭时
  显示联系管理员提示）；注册页含强度三项实时校验、确认密码、中文
  字段错误；失败给出「已有账号？去登录」恢复动作；成功回登录页并
  预填用户名 + 成功提示。管理后台登录页不展示注册入口。
- 证据：test_accounts 注册 5 项全绿；截图 v13-register.png（强度
  三项全绿状态）；8001 实机注册→登录进入运营端断言通过。

## 2. owner 所有者账号

- `config.owner_username()/owner_password()` 仅读 env；
  `auth.bootstrap_owner()` 幂等：无 env 跳过；同名既有账号提升为
  owner 并保留原密码（env 密码仅首次创建写哈希）；已有异名 owner
  跳过（单所有者）；已有 admin 保留兼容。
- 角色体系 owner>admin>operator：中间件 admin-like 放行管理端接口、
  `frontends_for(owner)=[ops, admin]`、`is_superuser=1`。
- owner 不可停用/降权/经管理接口重置密码：接口层 409（含 owner
  自身）；owner 改密走自助改密码。接口建号 role=owner → 422。
- Muse 桥接守卫 `_guard_owner_only` 最小扩展：owner 角色或
  `OWNER_USERNAME` 或旧 `bridge_owner()` 口径任一命中即所有者；
  非所有者拒绝口径不变（测试覆盖 operator/admin 非所有者被拒）。
- 证据：幂等/提升/保护/管理 admin/末位 admin 放行/桥接守卫测试
  全绿；截图 v13-admin-users.png 中 sang 以 owner 登录，owner 行
  显示「不可降权」且停用/重置按钮禁用。

## 3. 账号自助

- 改密码（`POST /api/auth/change-password` 强化）：旧密码校验、
  新旧不得相同、强度校验、成功后撤销其他会话（返回
  `revoked_other_sessions`）、审计 `user.password_change`。
- 会话管理：`GET /api/accounts/sessions`（本人会话、标注当前）、
  `DELETE /api/accounts/sessions/{session_id}`（当前会话 409 拒绝）、
  `POST /api/accounts/sessions/revoke-others`。
- 登录锁定：`login_lockouts` 表懒建；同 IP+用户名连续失败达阈值
  （默认 5，env `LOGIN_FAIL_LIMIT`）锁定（默认 300s，env
  `LOGIN_LOCK_SECONDS`）；锁定中 429 中文含剩余分钟 +
  `retry_after_seconds` + `Retry-After` 头；成功/到期清零；停用账号
  正确密码登录 401「该账号已被停用，请联系管理员启用」，密码错误
  仍通用 401。
- 证据：锁定/到期/会话踢出/改密撤销会话测试全绿；8001 实机：
  5 次失败均为 401，第 6 次（正确密码）返回 429
  `retry_after_seconds=300`、「请约 5 分钟后再试」。

## 4. 用户管理

- 新接口：`PATCH /api/accounts/users/{id}`（改角色/停用/启用，
  停用撤销目标全部会话、审计 `user.update` before/after）、
  `POST /api/accounts/users/{id}/reset-password`（强度校验、撤销
  目标全部会话、审计 `user.password_reset`）。
- 旧 `PATCH /api/auth/users/{id}`（platform_router）未改动保持兼容；
  前端用户页已切换至新接口。`auth.py` 用户列表/建号放行 owner；
  建号保留 admin 可建 admin 的既有兼容口径（既有测试
  test_platform_deep 依赖），管理动作矩阵按新口径强制。
- 前端用户页：开放注册开关卡、重置密码面板、owner 标识与矩阵化
  控件禁用（admin 视角 admin/owner 行不可操作、自己行不可操作）、
  权限矩阵卡更新。

### 权限矩阵（接口层强制，实测）

| 动作 | operator | admin | owner |
|---|---|---|---|
| 注册（开关开时） | 公开 | 公开 | 公开 |
| 注册开关读写 | 403 | 允许 | 允许 |
| 用户列表 | 403 | 允许 | 允许 |
| 改角色/停用/启用 operator | 403 | 允许（不得提升至 admin） | 允许 |
| 改角色/停用/启用 admin | 403 | 403 | 允许 |
| 改角色/停用/启用 owner | 403 | 409 | 409（含自身） |
| 重置 operator 密码 | 403 | 允许 | 允许 |
| 重置 admin 密码 | 403 | 403 | 允许 |
| 重置 owner 密码 | 403 | 409 | 409（走自助改密） |
| 停用/降级自己 | — | 409 | 409 |
| 停用/降级最后一个启用 admin | — | 409（无 owner 时） | 有启用 owner 时放行 |
| 会话自助（列表/踢出） | 本人 | 本人 | 本人 |
| Muse 桥接 | 拒绝 | 非所有者拒绝 | 允许 |

## 5. 全链路与测试数字（实测）

- 全链路（test_full_chain_register_login_change_disable）：注册 201 →
  登录 200 → 改密（错旧密 401/新旧相同 422/弱密 422/成功 200）→
  旧密登录 401、新密 200 → 管理员停用 → 既有会话 /me 401、登录 401
  停用中文提示、错密仍通用提示 → 启用 → 登录恢复。全程通过。
- `tests/test_accounts.py`：23 passed。
- 既有回归：`test_foundation.py + test_platform_deep.py +
  test_muse_bridge.py`：58 passed（登录竞态修复未回退、旧 PATCH
  语义不变、锁定 5×401→429 语义不变）。
- 前端 `npx tsc -b`：通过（0 错误）；`npm run build` 成功，
  `grep localhost:8000 dist/assets` 为空。
- 截图：docs/screenshots/v13-register.png、
  docs/screenshots/v13-admin-users.png（Playwright 本地 chromium，
  8001+临时 DB；脚本 shot_server.py/shoot.py 在本目录）。

## 6. main.py 注册片段（协调者合并）

```python
# 路由接线处（与 _auth_router 同级）
from .accounts_router import router as _accounts_router
app.include_router(_accounts_router)

# startup() 内 bootstrap_admin() 之后追加（顺序：先 admin 后 owner，
# 同名时 owner 提升该账号并保留密码）
from .auth import bootstrap_owner
bootstrap_owner()
```

试用环境 env（协调者设置，密码不入库）：`OWNER_USERNAME=sang`、
`OWNER_PASSWORD=<由协调者注入>`；可选 `REGISTRATION_ENABLED=1`、
`LOGIN_FAIL_LIMIT=5`、`LOGIN_LOCK_SECONDS=300`、
`REGISTER_RATE_LIMIT_PER_HOUR=10`。

## 7. 遗留问题（边界外，需协调者处理）

1. 以下既有 handler 仍以 `role != "admin"` 硬判，owner 过中间件后
   会被 handler 拒绝（本线文件边界外，未改）：`app/audit.py:121`、
   `app/foundation.py:290`、`app/platform_admin_router.py:60`、
   `app/services/support_deep_router.py:45`、`app/main.py:427`
   （overview/status 的 is_admin）。建议统一改
   `from .auth import is_admin_like` 判定。
2. 旧 `PATCH /api/auth/users/{id}`（platform_router）仍为 admin-only
   且允许 admin 提升/降级 admin，与新矩阵口径不一致（兼容保留）；
   建议协调者评估下线旧端点或同步矩阵。前端已不使用。
3. 前端两处次要角色判定仍只认 admin：`ListingMaterials.tsx:321`、
   `SelectionLab.tsx:79`（owner 在这两处按非 admin 呈现，不阻断
   主流程）；`shells/AppShell.tsx` 角色徽标颜色 owner 显示为
   operator 色（文案为 owner 本身）。
4. 同一用户同秒两次登录 JWT 相同（exp 秒级）会合并为同一会话行，
   会话列表只显示一条（既有行为，非本变更引入）；如需逐设备会话
   区分，需给 JWT 加 jti，属后续优化。
5. 建号接口保留 admin 可建 admin 的兼容口径（既有测试依赖），与
   「admin 仅操作 operator」的管理动作矩阵并存，已在矩阵表中明示；
   如需收紧建号，需同步更新 test_platform_deep。
