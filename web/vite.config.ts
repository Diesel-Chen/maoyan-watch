import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发态把 /api 代理到本地 api 容器；生产态由 web 容器的 nginx 反代，前端只用相对路径。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    proxy: { '/api': { target: process.env.API_ORIGIN || 'http://127.0.0.1:8001', changeOrigin: true } },
  },
  build: { outDir: 'dist', sourcemap: false },
})
