import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vuetify from 'vite-plugin-vuetify'

// The Keycloak login pages (src/keycloak), built into the theme: keycloak/themes/lens/login/resources/dist.
// Fixed file names, because template.ftl links them; relative URLs, because Keycloak serves the
// theme under its own path (/resources/<version>/login/lens/dist/).
export default defineConfig({
  base: './',
  publicDir: false,  // the app's favicon etc. are not needed here
  plugins: [vue(), vuetify({ autoImport: true, styles: { configFile: 'src/styles/settings.scss' } })],
  build: {
    outDir: '../keycloak/themes/lens/login/resources/dist',  // relative to frontend/
    emptyOutDir: true,
    cssCodeSplit: false,
    rollupOptions: {
      input: 'src/keycloak/main.ts',
      output: {
        entryFileNames: 'login.js',
        chunkFileNames: '[name].js',
        assetFileNames: (a) => (a.names?.[0]?.endsWith('.css') ? 'login.css' : '[name][extname]'),
      },
    },
  },
})
