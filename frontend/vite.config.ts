import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    // In development the API runs on :8000 (see docker-compose.dev.yml)
    proxy: { '/api': 'http://localhost:8000' },
  },
})
