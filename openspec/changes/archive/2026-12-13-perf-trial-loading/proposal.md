# perf-trial-loading

## Why
试用经 SSH 隧道访问时页面明显卡顿：隧道单请求 TTFB 约 1.8s、带宽约 150KB/s，
首屏约 13 个 API 请求与静态资源串行竞争同一连接；静态资源无强缓存，重复访问仍全量下载；
API JSON 未压缩。本地直连 API 仅 5-25ms，瓶颈在传输层与请求编排，不在后端计算。

## What Changes
- 前端静态服务改 Caddy：brotli/gzip 压缩、/assets/* 强缓存（immutable 一年）、HTML 不缓存、/api 反代。
- 后端启用 GZipMiddleware 压缩 JSON 响应。
- 首屏请求分级：核心数据（summary/tickets/runs/hotspots）立即加载；状态类数据
  （sources/connectors/automation proposals）延迟到首屏渲染后空闲加载，不阻塞 KPI 呈现。

## Impact
- frontend: App.tsx、components/Overview.tsx 请求编排；新增 deploy/Caddyfile。
- backend: app/main.py 中间件。
- 试用部署：frontend systemd 服务改跑 Caddy（vite preview 保留为开发方式）。
