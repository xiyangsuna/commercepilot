# deep2-ready 独立端口验证记录（K 线）

- 日期：2026-12-14（CST 01:35–01:40）
- 环境：后端 127.0.0.1:8011（临时 DB /tmp/cp-k/ready.db，包装应用
  cp_k_app 模拟协调者合并后的 main.py 注册：include_router +
  PUBLIC_EXACT 放行）、Caddy 127.0.0.1:4183（deploy/Caddyfile，
  CP_FLAG_DIR=/tmp/cp-k/run）、探活守护 ready-watcher.sh。
  试用栈 8000/4173 全程未动（验证期间协调者自行重启试用栈并已
  合并注册，01:38 只读复查：trial ready=true 五分项全过、站点 200）。
- 原始日志：s0-start.log（统一启动成功）、s5-start.log（启动失败）。

## S0 统一启动成功

`deploy/start.sh start`（全新临时 DB）：退出码 0，全程 11s。
后端就绪探针直查 HTTP 200：

```json
{"ready":true,"checks":[
 {"key":"database","name":"数据库连通","ok":true,"detail":"数据库连接正常"},
 {"key":"migration","name":"数据迁移与默认配置","ok":true,"detail":"数据准备完成"},
 {"key":"scheduler","name":"后台调度","ok":true,"detail":"后台调度运行正常"},
 {"key":"queue","name":"任务队列","ok":true,"detail":"任务队列运行正常"},
 {"key":"config","name":"关键配置","ok":true,"detail":"关键配置齐备"}]}
```

经 Caddy 未登录访问 /api/health/ready 同样 200；站点 / 返回运营端
应用外壳，/admin.html 200。截图 docs/screenshots/v13-ready-app.png
（运营端登录页）。

## S1 停 backend → 只见占位页

杀后端进程（Caddy+探活守护保留）：

- `/` 在 1s 内切换为占位页（代理错误兜底 handle_errors），HTTP 503，
  正文含「系统启动中」，grep 确认无 traceback/sqlite/地址/状态码
  等技术细节字符串；
- `/admin.html`、`/assets/*`、SPA 路由在探活周期（2s）内随标记
  文件移除切换为占位页（实测约 3s 内），HTTP 503；
- `/api/health/ready` 经 Caddy 返回 503 友好 JSON
  `{"error":{"code":"starting","message":"系统启动中，请稍候再试"}}`；
- 探活守护日志记「后端无响应，站点只显示启动占位页」。
- 截图 docs/screenshots/v13-ready-placeholder.png。

## S2 起 backend → 自动切应用

只重启后端进程：13s 后站点自动切回运营端应用（后端 startup 约
11s + 探活/健康检查翻转），就绪探针五分项全 true。
浏览器实测（Playwright）：占位页停留期间后端恢复后，页面未经
手动刷新自动跳回应用（标题由「系统启动中 · CommercePilot」变
「CommercePilot 运营端 · 单商家运营控制台」）。

## S3 播种丢失 → ready=false 分项正确

运行中 `DELETE FROM playbooks`：探针 HTTP 503，database=true、
migration=false（「默认内容尚未准备好」）、config=true、
scheduler/queue=false（「等待数据库就绪后检查」）；站点切占位页；
后端日志记 `ready probe migration: seed playbooks empty` 与
`readiness: 系统未就绪，失败分项=migration,scheduler,queue`。

## S4 DB 不可用（进程存活）→ ready=false

DB 文件被目录替换：探针 HTTP 503，database=false（「数据库暂时
无法连接」）、migration=false、config=false（管理员不可查）、
scheduler/queue=false；站点占位页；后端日志
`readiness: 系统未就绪，失败分项=database,migration,scheduler,queue,config`，
探针失败日志去重后 8s 内仅 1 行（防刷屏）。恢复 DB 文件并重启
后端后 ready=true、站点切回应用。

## S5 start.sh 启动失败不起前端

DB 路径指向目录 + CP_READY_TIMEOUT=10：`start.sh start` 退出码 1，
日志明示后端 import 期 `sqlite3.OperationalError: unable to open
database file`（管理侧可见）；8011/4183 均未监听，站点不可达——
无「只起了前端」半启动状态。

## S6 status

`start.sh status` 输出三进程存活、就绪探针 JSON、站点状态
（app/placeholder/down）。

## 静态校验

- `caddy validate`：Valid configuration。
- `systemd-analyze verify` 四单元：通过（仅无关 timer 警告）。
- Caddy 文件 matcher 实测：站点根 + 相对标记路径可切换；
  `file_server { status 503 }` 生效。

## 单元测试

`backend/tests/test_health_ready.py`：25 passed（探针分项、迁移
缺表/缺列/未播种、DB 不可用、调度/队列映射、配置分项、端点
200/503 契约、响应零技术细节、主 app 登录态集成）。
