import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 应用部署在 /wzq 前缀下，所有资源路径与 API 地址都带上该前缀
export default defineConfig({
  plugins: [react()],
  base: '/wzq/',
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
})
