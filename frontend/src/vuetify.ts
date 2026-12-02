import 'vuetify/styles'
import '@mdi/font/css/materialdesignicons.css'
import { createVuetify } from 'vuetify'

const prefersDark = window.matchMedia('(prefers-color-scheme: dark)')

export const vuetify = createVuetify({
  theme: {
    defaultTheme: prefersDark.matches ? 'dark' : 'light',
    themes: {
      light: {
        colors: {
          primary: '#2f5d8a',
          secondary: '#5b7a52',
          background: '#f6f6f3',
          surface: '#ffffff',
        },
      },
      dark: {
        colors: {
          primary: '#8db6dd',
          secondary: '#9cc28f',
          background: '#141413',
          surface: '#1e1e1c',
        },
      },
    },
  },
  defaults: {
    VCard: { rounded: 'lg' },
    VChip: { size: 'small' },
    VTextField: { variant: 'outlined', density: 'compact', hideDetails: 'auto' },
    VTextarea: { variant: 'outlined', density: 'compact', hideDetails: 'auto' },
    VBtn: { rounded: 'lg' },
  },
})

// Follow the system's light/dark setting while the app is open.
prefersDark.addEventListener('change', (e) => {
  vuetify.theme.global.name.value = e.matches ? 'dark' : 'light'
})
