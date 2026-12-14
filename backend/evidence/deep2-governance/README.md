# deep2-governance 证据（P 线：治理控制台）

## 测试
- `backend/tests/test_governance_console.py`：24 passed（2026-12-14 实测，186s）。
  覆盖：权限矩阵（operator 12 个治理端点全 403 + 审计 access.denied；admin/owner 放行；自定义角色权限点放行对应端点）、概览指标真实值（今日调用/Token/成本与台账一致）、用户详情（登录历史/用量/会话）、偏好自助与品牌权限、组织（部门/成员/矩阵/二次确认）、安全策略+IP 白名单治理面强制、终端标记/踢出后会话 401、异常告警、数字员工绩效与停用、AI 资产上下线、发布/脱敏/下线失效、用量归集与配额超限桥接标记、统计序列、审计检索/导出/敏感标记、开放平台令牌脱敏/Webhook 一次性密钥与签名校验、集成聚合、治理动作审计。
- 前端 `npm run build`（tsc+vite）通过；dist grep `localhost:8000` 为空。

## 截图（8011 临时实例+临时 DB，Playwright Chromium；8001 被其他线占用故改 8011，口径等价）
docs/screenshots/v13-gov-*.png 共 17 张：menu（六分组菜单全貌）、overview、users、user-detail、personal、org、security、terminals、models、employees、assets、usage、stats、audit、publish、openplatform、integrations。已抽查 overview/org/usage/stats/openplatform：数据为临时库真实播种（4 用户、9 次调用、¥3.06、运营部、审计员角色、配额、Webhook 订阅）。

## 借用清单
见 borrow-decisions.md（铁律核查：fastapi-users/TanStack Table/Recharts/Radix/lucide/Fernet 已集成复用；Casbin 与 react-arborist 已核查但因 P 线文件边界不含依赖清单未引入，薄适配等价实现并注明升级路径；发布链接/用量计量注明无成熟项目覆盖的核查结论）。

## 临时实例脚本
shot_server.py（8011，main app+governance/model-providers 路由+播种）、shot_proxy.py（8899 静态+反代）、take_shots.py。试用 8000 未重启。

## 协调者合并片段
```python
# main.py
from .governance_router import router as _governance_router
app.include_router(_governance_router)
```
建议同步：auth.ADMIN_ONLY 追加 `("GET", re.compile(r"^/api/governance/"))` 等全方法双保险（接口层已强制）；auth.PUBLIC_PREFIXES 追加 `"/api/governance/published/"` 使分享链接免登录；安全策略锁定/会话超时切 auth 读取 gov 策略（当前 env 生效、策略并行回读）；配额限流/桥接停用由调用链读取 gov 配额标记执行；数字员工停用标记由执行链读取 gov_employee_state。
