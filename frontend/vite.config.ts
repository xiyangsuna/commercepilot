import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// v0.2 代码分割：页面以 React.lazy 按页签分包；Recharts 与 framer-motion
// 抽为独立 vendor chunk，随使用它们的页签按需加载，不进主入口。
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  base: './',
  server: { port: 5173, proxy: { '/api': 'http://localhost:8000' } },
  preview: { port: 4173, allowedHosts: ['.lhr.life', '.trycloudflare.com', '.pinggy-free.link', '.pinggy.net'], proxy: { '/api': 'http://localhost:8000' } },
  build: {
    chunkSizeWarningLimit: 700,
    rollupOptions: {
      input: {
        main: path.resolve(__dirname, 'index.html'),
        admin: path.resolve(__dirname, 'admin.html'),
      },
      output: {
        // Rolldown 分包组（带优先级）：React 系优先级最高，防止 recharts 的
        // 依赖闭包把 React 副本拉进 charts 分包、拖累首屏加载整个图表包。
        // tiny-invariant / use-sync-external-store 被首屏表格与 recharts 共用，
        // 钉进 vendor-react 同理。
        codeSplitting: {
          groups: [
            { name: 'vendor-react', test: /node_modules\/(react|react-dom|react-is|scheduler|tiny-invariant|use-sync-external-store)\//, priority: 30 },
            { name: 'vendor-radix', test: /node_modules\/@radix-ui\//, priority: 20 },
            { name: 'charts', test: /node_modules\/(recharts|d3-|victory-vendor|redux|@reduxjs|react-redux|reselect|immer|es-toolkit|eventemitter3|decimal\.js-light)/, priority: 10 },
            { name: 'motion', test: /node_modules\/(framer-motion|motion-dom|motion-utils)\//, priority: 10 },
          ],
        },
      },
    },
  },
});
