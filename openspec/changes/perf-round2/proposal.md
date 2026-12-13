# perf-round2

## Why
第一轮优化后隧道单请求 TTFB 约 1.8s 成为主要成本：首屏核心数据仍需 4 个请求、
状态数据 3 个请求，每个请求都付一次往返。减少请求数比压缩体积更有效。

## What Changes
- 后端新增聚合接口：GET /api/overview/bootstrap（summary+tickets+runs+hotspots 一次返回）、
  GET /api/overview/status（proposals+connectors+sources，operator 时后两项为 null）。
- 前端 Overview 与 App 改用聚合接口：首屏核心 4 请求 → 1，状态 3 请求 → 1。
- 前端 api 层增加 GET 短时缓存（30s stale-while-revalidate），路由切换秒开。
- 构建分包：react/radix vendor 独立 chunk，业务代码变更不使 vendor 缓存失效。
- 热点首屏拉取量 100 → 30 条。

## Impact
- backend: app/main.py 新增两接口（复用既有服务函数，旧接口保留）。
- frontend: api.ts、App.tsx、components/Overview.tsx、vite.config.ts。
