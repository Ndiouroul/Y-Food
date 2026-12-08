import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// En développement, /api et /media sont relayés vers yfood-api (même origine, aucun CORS).
export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: {
      '/api': process.env.YFOOD_API_URL || 'http://localhost:50084',
      '/media': process.env.YFOOD_API_URL || 'http://localhost:50084',
    },
  },
  build: { outDir: 'dist', sourcemap: false },
})
