# Change: 统一启动与就绪门禁（deep2-ready，K 线）

## Why

用户原话：「启动的时候要一起启动，不要前端单启动，没有完全启动就不要
给前端页面」。现状：试用栈三服务（backend:8000 / frontend Caddy:4173 /
tunnel）仅有 After 弱排序，frontend 可在 backend 未就绪（进程已起但
迁移/播种未完成、或 backend 崩溃）时继续 serve 旧应用页面，用户看到
的是半启动状态下的报错页或空白页。后端只有 `/api/health`（存活探针，
恒 ok），没有能反映「迁移未完成 / DB 不可用 / 调度未跑」的就绪探针。

## What Changes

- 新增 `GET /api/health/ready`（`backend/app/health_router.py`，注册由
  协调者合并进 main.py）：分项探针 DB 连通、迁移与默认播种完成、调度器
  运行、任务队列可用、关键配置齐备；逐项返回中文状态名与 ok 布尔，
  全部通过才 ready=true（HTTP 200），未就绪 HTTP 503。DB/迁移探针用
  只读原始连接检查，不触发自动建表，须能反映迁移未完成状态；调度/队列
  探针只读复用 foundation 健康探针。失败分项记后端日志（管理侧可见），
  响应体不含异常原文、路径与密钥。
- 前端就绪门禁：Caddy 在后端未就绪时对所有页面请求只返回
  `deploy/placeholder.html`「系统启动中」占位页（友好中文文案、每 3 秒
  探活 /api/health/ready、就绪后自动跳回应用、零异常原文/状态码/技术
  细节）；就绪后自动切正常应用。实现：Caddy active health checks
  （health_uri=/api/health/ready）+ ready 标记文件 matcher（探活脚本
  维护）+ handle_errors 兜底占位页/友好 JSON。
- 一键统一启动：`deploy/start.sh` 单一入口起全栈（后端→等就绪→探活
  脚本→Caddy），任一关键组件失败整体不就绪且不起前端；systemd 三单元
  改为 Requires+After 依赖链，frontend 单元 ExecStartPre 等待就绪后
  才启动 Caddy，tunnel 依赖 frontend。本地开发与试用（systemd）两种
  形态均在脚本与 docs/enterprise-deploy.md 说明。
- 失败处理：backend 崩溃时 Caddy 探活双保险（health checks + 标记
  文件）使站点进入未就绪态只见占位页，不继续 serve 旧应用页面；
  失败原因记日志，管理侧经 /api/health/ready 分项与后端日志可见。

## Impact

- 新增文件：backend/app/health_router.py、backend/tests/test_health_ready.py、
  deploy/start.sh、deploy/ready-watcher.sh、deploy/wait-ready.sh、
  deploy/placeholder.html、deploy/commercpilot-*.service（四单元含探活）。
- 修改文件：deploy/Caddyfile、docs/enterprise-deploy.md、试用栈单元副本
  （hidden_files/commercpilot-*.service）。
- 协调者合并项：main.py 注册 health_router、auth PUBLIC_EXACT 增加
  /api/health/ready、README 启动段落、试用栈三服务切换重启。
- 不改：main.py、observability.py、foundation.py（只读复用探针）、
  frontend/src、能力矩阵。不推送 GitHub。
