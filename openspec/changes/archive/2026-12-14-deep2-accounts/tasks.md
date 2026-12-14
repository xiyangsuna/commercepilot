# Tasks: deep2-accounts

## 1. OpenSpec
- [x] 1.1 proposal + spec delta（enterprise-foundation）+ tasks
- [x] 1.2 openspec validate deep2-accounts --strict 通过

## 2. 后端：注册与开关
- [x] 2.1 accounts_router：POST /api/auth/register（强度/重复/限流/审计）、GET /api/auth/register/status
- [x] 2.2 account_settings 懒建表 + GET/PUT /api/accounts/settings/registration（admin/owner）
- [x] 2.3 auth.py：公开路径登记、密码强度函数复用

## 3. 后端：owner 账号
- [x] 3.1 config.py：OWNER_USERNAME/OWNER_PASSWORD 读取、bridge_owner 口径
- [x] 3.2 auth.bootstrap_owner 幂等创建/提升；ROLES 增 owner；中间件 admin-like；frontends_for(owner)
- [x] 3.3 muse_bridge 守卫识别 owner 角色/OWNER_USERNAME

## 4. 后端：自助与锁定
- [x] 4.1 login_lockouts 懒建表；登录锁定剩余时间（429+retry_after_seconds）；停用账号中文 401
- [x] 4.2 改密码强化（强度/新旧不同/撤销其他会话/审计）
- [x] 4.3 会话列表/踢出/撤销其他会话接口

## 5. 后端：用户管理矩阵
- [x] 5.1 PATCH /api/accounts/users/{id}（矩阵：admin→operator、owner→admin/operator、owner 目标 409、自保护、末位 admin 保护）
- [x] 5.2 POST /api/accounts/users/{id}/reset-password（强度+撤销会话+审计）
- [x] 5.3 auth.py 用户列表/建号放行 owner（建号兼容口径不变、禁建 owner）

## 6. 前端
- [x] 6.1 auth.ts：owner 角色、register/registerStatus、友好错误
- [x] 6.2 RegisterPage 组件 + LoginPage 入口（按开关显隐、零异常外抛）
- [x] 6.3 AdminPages 用户页：注册开关、重置密码、owner 标识与矩阵控件、新接口切换
- [x] 6.4 AdminApp/App owner 守卫最小改动；npx tsc -b 通过

## 7. 验收
- [x] 7.1 backend/tests/test_accounts.py 全链路+矩阵+锁定+会话+桥接守卫
- [x] 7.2 既有 auth/platform/foundation/muse_bridge 测试无回归
- [x] 7.3 截图 v13-register.png、v13-admin-users.png（8001+临时 DB，Playwright）
- [x] 7.4 证据落 backend/evidence/deep2-accounts/；openspec archive deep2-accounts -y
