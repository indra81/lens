/**
 * The Keycloak login pages (keycloak/themes/lens), built with Vuetify in the Lens look.
 *
 * Keycloak renders the page with FreeMarker (template.ftl). That HTML works on its own, and
 * this app takes it over: it reads the server-rendered parts (title, message, form...) and
 * shows them in a Vuetify card over the background picture. Sign in, forgot password and
 * update password get real Vuetify forms; any other Keycloak page keeps its own form, moved
 * into the card. Built by `npm run build:keycloak` into the theme's resources/dist.
 */
import 'vuetify/styles'
import '@fontsource/pt-sans/400.css'
import '@fontsource/pt-sans/700.css'
import '@fontsource/work-sans/700.css'
import '@fontsource/work-sans/900.css'
import { createApp } from 'vue'
import { createVuetify } from 'vuetify'
import { aliases, mdi } from 'vuetify/iconsets/mdi-svg'
import { lensDefaults, lensThemes } from '../theme'
import App from './App.vue'
import { readParts } from './kc'
import '../style.css'  // the app's brand name and page title styles
import './login.css'

const root = document.getElementById('kc-app')
if (root) {
  const parts = readParts(root)  // takes the server-rendered parts out before Vue replaces them
  const vuetify = createVuetify({
    theme: { defaultTheme: 'light', themes: lensThemes },
    defaults: lensDefaults,
    icons: { defaultSet: 'mdi', aliases, sets: { mdi } },  // SVG icons: no icon font to load
  })
  createApp(App, { parts }).use(vuetify).mount(root)
  document.documentElement.classList.add('lens-ready')
}
