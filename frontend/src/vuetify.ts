import 'vuetify/styles'
import '@mdi/font/css/materialdesignicons.css'
import '@fontsource/pt-sans/400.css'
import '@fontsource/pt-sans/700.css'
import '@fontsource/work-sans/400.css'
import '@fontsource/work-sans/700.css'
import '@fontsource/work-sans/900.css'
import { createVuetify } from 'vuetify'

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
    themes: {
      // Zero Theme Pro colours: sky blue and navy (light), steel blue and deep navy (dark).
      light: {
        colors: {
          primary: '#42a5f6',
          secondary: '#050b1f',
          accent: '#204165',
          background: '#f7f8fa',
          surface: '#ffffff',
        },
      },
      dark: {
        colors: {
          primary: '#50778d',
          secondary: '#0b1c3d',
          accent: '#204165',
          background: '#121212',
          surface: '#1d1d1d',
        },
      },
    },
  },
  defaults: {
    // The theme's square, flat look: no rounded cards or buttons, bold button text.
    VCard: { rounded: 0 },
    VChip: { size: 'small' },
    VTextField: { variant: 'outlined', density: 'compact', hideDetails: 'auto', rounded: 0 },
    VTextarea: { variant: 'outlined', density: 'compact', hideDetails: 'auto', rounded: 0 },
    VBtn: { rounded: 0, class: 'font-weight-bold' },
    VAlert: { rounded: 0 },
  },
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
