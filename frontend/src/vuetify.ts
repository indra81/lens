import 'vuetify/styles'
import '@mdi/font/css/materialdesignicons.css'
import '@fontsource/pt-sans/400.css'
import '@fontsource/pt-sans/700.css'
import '@fontsource/work-sans/400.css'
import '@fontsource/work-sans/700.css'
import '@fontsource/work-sans/900.css'
import { createVuetify } from 'vuetify'
import { lensDefaults, lensThemes } from './theme'

// Light mode unless the viewer switched to dark (remembered in this browser only).
const THEME_KEY = 'lens-theme'
function savedTheme(): 'light' | 'dark' {
  try {
    return localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'  // storage blocked (private window): just use light
  }
}

export const vuetify = createVuetify({
  theme: {
    defaultTheme: savedTheme(),
    themes: lensThemes,
  },
  defaults: lensDefaults,
})

export function toggleTheme(): void {
  const next = vuetify.theme.global.current.value.dark ? 'light' : 'dark'
  vuetify.theme.global.name.value = next
  try {
    localStorage.setItem(THEME_KEY, next)
  } catch {
    // not remembered, still switched for this visit
  }
}
