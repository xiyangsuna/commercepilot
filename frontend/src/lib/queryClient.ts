import { QueryClient } from '@tanstack/react-query';

/**
 * 批 6 react-query 单例（运营端/管理端双入口共用）。
 *
 * 口径（openspec 2026-12-31-batch6-react-query 定稿）：
 * - staleTime 默认 30s，对齐门面手写 GET 缓存的 fresh 期（api.ts GET_CACHE_FRESH_MS），
 *   避免双层缓存叠加放大请求；慢变字典/配置类 query 可单独放宽到 5min。
 * - gcTime 10min，对齐门面 stale 上限量级。
 * - 查询默认有限重试（2 次，指数退避由 react-query 默认处理）；
 *   写操作（mutation）不自动重试，避免重复提交。
 * - queryFn 只许调用 api.ts 门面函数，不许绕过门面直连 fetch。
 * - query key 规范：['<领域>', '<资源>', ...可序列化参数]，领域段与 src/api/ 模块名对齐；
 *   失效一律按领域前缀 invalidateQueries({ queryKey: ['<领域>'] })。
 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      gcTime: 10 * 60_000,
      retry: 2,
      refetchOnWindowFocus: false,
    },
    mutations: {
      retry: 0,
    },
  },
});

/** 慢变字典/配置类 query 的 staleTime（5min）。 */
export const STALE_SLOW = 5 * 60_000;
