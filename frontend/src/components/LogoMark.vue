<script setup lang="ts">
/** The app's mark: an upside-down peace sign, painted white on a rough black tile. */
import { useId } from 'vue'

withDefaults(defineProps<{ size?: number | string }>(), { size: 40 })
const rough = `logo-rough-${useId()}`   // unique per instance: the bar and the footer both show it
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 64 64" role="img" aria-hidden="true" class="logo-mark">
    <defs>
      <!-- Wobbles the edges a little, for a hand-painted look. -->
      <filter :id="rough" x="-10%" y="-10%" width="120%" height="120%">
        <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="7" result="noise" />
        <feDisplacementMap in="SourceGraphic" in2="noise" scale="2.6" />
      </filter>
    </defs>
    <g :filter="`url(#${rough})`">
      <rect x="3" y="3" width="58" height="58" rx="5" fill="#111" />
      <g fill="none" stroke="#f5f5f5" stroke-width="5.5" stroke-linecap="round">
        <circle cx="32" cy="32" r="19" />
        <path d="M32 13V51M32 32L45.4 18.6M32 32L18.6 18.6" />
      </g>
    </g>
  </svg>
</template>

<style scoped>
.logo-mark { display: block; flex-shrink: 0; }
</style>
