# Tasks: deep2-ready

- [x] 1.1 OpenSpec 变更建档并 validate --strict 通过
- [x] 2.1 backend/app/health_router.py：五分项就绪探针 + GET /api/health/ready
- [x] 2.2 backend/tests/test_health_ready.py：探针与端点测试全绿
- [x] 3.1 deploy/placeholder.html：友好占位页（3 秒探活、零技术细节）
- [x] 3.2 deploy/Caddyfile：health checks + 标记文件分流 + handle_errors
- [x] 3.3 deploy/ready-watcher.sh + deploy/wait-ready.sh：探活与等就绪
- [x] 3.4 deploy/start.sh：统一启动 start/stop/status（本地 + --systemd）
- [x] 3.5 systemd 四单元依赖链（deploy/ 与 hidden_files 副本同步）
- [x] 4.1 独立端口停/起验证：停 backend 只见占位页、就绪自动切应用、
      DB 不可用/播种缺失 ready=false 分项正确、start.sh 失败不起前端
- [x] 4.2 截图 v13-ready-placeholder.png / v13-ready-app.png
- [x] 5.1 docs/enterprise-deploy.md 统一启动与就绪语义
- [x] 5.2 证据落盘 backend/evidence/deep2-ready/，openspec archive
