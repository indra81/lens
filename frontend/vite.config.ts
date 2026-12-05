import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import vuetify from 'vite-plugin-vuetify'

export default defineConfig(({ mode }) => {
  // Site name: VITE_APP_NAME when given (the Docker build passes it from the GitHub variable),
  // otherwise APP_NAME from the project's .env, so `npm run dev` shows the same name.
  const appName = loadEnv(mode, '.', 'VITE_APP_NAME').VITE_APP_NAME || loadEnv(mode, '..', 'APP_NAME').APP_NAME

  return {
    // autoImport: only the Vuetify components the app uses end up in the bundle.
    // styles.configFile: Vuetify's Sass settings (fonts, typography) from src/styles/settings.scss.
    plugins: [vue(), vuetify({ autoImport: true, styles: { configFile: 'src/styles/settings.scss' } })],
    define: appName ? { 'import.meta.env.VITE_APP_NAME': JSON.stringify(appName) } : {},
    server: {
      port: 5173,
      // In development the API runs on :8000 (see docker-compose.dev.yml)
      proxy: { '/api': 'http://localhost:8000' },
    },
  }
})
