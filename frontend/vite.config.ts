import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vuetify from 'vite-plugin-vuetify'

export default defineConfig({
  // autoImport: only the Vuetify components the app uses end up in the bundle.
  // styles.configFile: Vuetify's Sass settings (fonts, typography) from src/styles/settings.scss.
  plugins: [vue(), vuetify({ autoImport: true, styles: { configFile: 'src/styles/settings.scss' } })],
  server: {
    port: 5173,
    // In development the API runs on :8000 (see docker-compose.dev.yml)
    proxy: { '/api': 'http://localhost:8000' },
  },
})
