// Build-time settings (VITE_* variables are baked into the bundle by `npm run build`).

/** Shown in the top bar, footer and browser tab. Set APP_NAME in .env / the GitHub variables. */
export const APP_NAME = import.meta.env.VITE_APP_NAME || 'Lens'
