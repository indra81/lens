/** The Lens look, shared by the app (vuetify.ts) and the Keycloak login pages (src/keycloak). */
import type { ThemeDefinition } from 'vuetify'

// Zero Theme Pro colours: sky blue and navy (light), steel blue and deep navy (dark).
export const lensThemes: Record<'light' | 'dark', ThemeDefinition> = {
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
    dark: true,
    colors: {
      primary: '#50778d',
      secondary: '#0b1c3d',
      accent: '#204165',
      background: '#121212',
      surface: '#1d1d1d',
    },
  },
}

// The theme's square, flat look: no rounded cards or buttons, bold button text.
export const lensDefaults = {
  VCard: { rounded: 0 },
  VChip: { size: 'small' },
  VTextField: { variant: 'outlined', density: 'compact', hideDetails: 'auto', rounded: 0 },
  VTextarea: { variant: 'outlined', density: 'compact', hideDetails: 'auto', rounded: 0 },
  VBtn: { rounded: 0, class: 'font-weight-bold' },
  VAlert: { rounded: 0 },
}
