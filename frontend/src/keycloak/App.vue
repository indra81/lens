<script setup lang="ts">
/** The login card over the background picture; the page inside comes from Keycloak. */
import { computed, type Component } from 'vue'
import LogoMark from '../components/LogoMark.vue'
import type { Parts } from './kc'
import ServerPart from './ServerPart.vue'
import LoginPage from './pages/LoginPage.vue'
import ResetPasswordPage from './pages/ResetPasswordPage.vue'
import UpdatePasswordPage from './pages/UpdatePasswordPage.vue'

const props = defineProps<{ parts: Parts }>()
const PAGES: Record<string, Component> = {
  login: LoginPage,
  'reset-password': ResetPasswordPage,
  'update-password': UpdatePasswordPage,
}
const page = computed(() => (props.parts.page ? PAGES[props.parts.page.name] : null))
document.title = props.parts.title ? `${props.parts.title} · ${props.parts.appName}` : props.parts.appName
</script>

<template>
  <v-app class="lens-login">
    <div class="lens-bg" :style="parts.background ? { backgroundImage: `url('${parts.background}')` } : undefined" />
    <div class="lens-scrim" />
    <v-main class="lens-main">
      <v-card class="lens-card" elevation="16">
        <div class="brand mb-8">
          <LogoMark :size="40" />
          <span class="brand-name ml-3">{{ parts.appName }}</span>
        </div>
        <h1 v-if="parts.title" class="page-title mb-6">{{ parts.title }}</h1>

        <div v-if="parts.username" class="d-flex align-center flex-wrap ga-2 mb-5 text-body-2">
          <v-chip variant="tonal" color="accent" size="default">{{ parts.username.name }}</v-chip>
          <a :href="parts.username.restartUrl" class="lens-link">{{ parts.username.restartLabel }}</a>
        </div>

        <v-alert v-if="parts.message" :type="parts.message.type" variant="tonal" density="compact" class="mb-5">
          <span v-html="parts.message.html" />
        </v-alert>

        <component :is="page" v-if="page && parts.page" :data="parts.page.data" />
        <ServerPart v-else-if="parts.form" :el="parts.form" />
        <ServerPart v-for="el in parts.extras" :key="el.id" :el="el" class="mt-4" />
      </v-card>
    </v-main>
    <a
      class="lens-credit"
      href="https://en.wikipedia.org/wiki/The_Creation_of_Adam"
      target="_blank"
      rel="noopener noreferrer"
    >Michelangelo, The Creation of Adam (c. 1512), Sistine Chapel</a>
  </v-app>
</template>
