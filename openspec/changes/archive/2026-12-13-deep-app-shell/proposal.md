# deep-app-shell

## Why
用户要求打开页面数据毫秒级就绪。隧道下任何额外请求都要付约 2 秒往返；
首屏 bootstrap 数据可随 HTML 一同下发，登录用户首屏零额外请求。

## What Changes
- 后端新增 GET /app-shell：Cookie 已登录时把 overview bootstrap JSON 以
  window.__CP_BOOTSTRAP__ 注入 index.html 返回（JSON 转义防 </script> 破坏）；
  未登录返回普通 index.html；响应 no-cache + Vary: Cookie。
- deploy/Caddyfile：/ 与 /index.html 改走后端 /app-shell，其余静态照旧。
- api.ts 启动时若 window.__CP_BOOTSTRAP__ 存在则种入 GET 缓存（新鲜时间戳），
  首屏 bootstrap 命中缓存零网络请求。

## Impact
- backend/app/main.py（新端点）、deploy/Caddyfile、frontend/src/api.ts（种子逻辑）。
