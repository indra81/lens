<script setup lang="ts">
import ConfirmDialog from './components/ConfirmDialog.vue'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDisplay, useTheme } from 'vuetify'
import { currentUser, keycloak } from './auth'
import { toggleTheme } from './vuetify'
import { APP_NAME } from './config'
import LogoMark from './components/LogoMark.vue'

const router = useRouter()
const route = useRoute()
const { smAndDown } = useDisplay()
const theme = useTheme()
const isDark = computed(() => theme.global.current.value.dark)
const user = currentUser()
const q = ref((route.query.q as string) || '')
const drawer = ref(false)
const mobileSearch = ref(false)  // small screens: search opens in a row under the bar

const nav = [
  { title: 'Videos', to: '/', icon: 'mdi-play-box-multiple-outline' },
  { title: 'Series', to: '/series', icon: 'mdi-folder-play-outline' },
  { title: 'Topics', to: '/topics', icon: 'mdi-shape-outline' },
  { title: 'Connections', to: '/connections', icon: 'mdi-graph-outline' },
  { title: 'Timeline', to: '/timeline', icon: 'mdi-timeline-clock-outline' },
  { title: 'Map', to: '/map', icon: 'mdi-earth' },
  { title: 'Music', to: '/music', icon: 'mdi-music-note-outline' },
  ...(user.isAdmin ? [{ title: 'Processing', to: '/status', icon: 'mdi-progress-clock' }] : []),
]

// The tab to underline for the current page (video and series detail pages included).
const activeTab = computed(() => {
  const p = route.path
  if (p.startsWith('/series')) return '/series'
  if (p.startsWith('/status')) return '/status'
  if (p.startsWith('/connections')) return '/connections'
  if (p.startsWith('/music')) return '/music'
  if (p.startsWith('/topics')) return '/topics'
  if (p.startsWith('/timeline')) return '/timeline'
  if (p.startsWith('/map')) return '/map'
  if (p === '/' || p.startsWith('/videos')) return '/'
  return null
})
const year = new Date().getFullYear()

function search() {
  if (q.value.trim().length >= 2) {
    router.push({ path: '/search', query: { q: q.value.trim() } })
    mobileSearch.value = false
  }
}

function signOut() {
  keycloak.logout({ redirectUri: window.location.origin })
}

/** Keycloak's account page: password, authenticator app (two-step sign-in), signed-in devices. */
function openAccount() {
  keycloak.accountManagement()
}

const initials = user.name
  .split(/\s+/)
  .map((w) => w[0])
  .join('')
  .slice(0, 2)
  .toUpperCase()
</script>

<template>
  <v-app>
    <!-- Wide screens: name, search and account on the first row, the menu tabs on a second row,
         so a long site name has room. Small screens: one row and a menu drawer. -->
    <v-app-bar id="app-bar" :height="smAndDown ? 64 : 72" flat>
      <v-app-bar-nav-icon v-if="smAndDown" @click="drawer = !drawer" />
      <RouterLink to="/" class="brand" :class="smAndDown ? 'ml-1 mr-2' : 'ml-4 mr-6'">
        <LogoMark :size="smAndDown ? 32 : 40" class="brand-logo" :class="smAndDown ? 'mr-2' : 'mr-3'" />
        <span class="brand-name">{{ APP_NAME }}</span>
      </RouterLink>

      <v-spacer />
      <v-btn v-if="smAndDown" icon="mdi-magnify" variant="text" aria-label="Search" @click="mobileSearch = !mobileSearch" />
      <v-text-field
        v-else
        v-model="q"
        class="search mx-2"
        placeholder="Search what's said, shown or noted…"
        prepend-inner-icon="mdi-magnify"
        bg-color="surface"
        single-line
        @keydown.enter="search"
      />

      <v-btn
        :icon="isDark ? 'mdi-weather-sunny' : 'mdi-weather-night'"
        :aria-label="isDark ? 'Switch to light mode' : 'Switch to dark mode'"
        :title="isDark ? 'Light mode' : 'Dark mode'"
        variant="text"
        @click="toggleTheme"
      />

      <v-menu>
        <template #activator="{ props }">
          <v-btn icon v-bind="props" class="ml-1">
            <v-avatar color="primary" size="34">
              <span class="text-body-2">{{ initials || '?' }}</span>
            </v-avatar>
          </v-btn>
        </template>
        <v-list density="compact" min-width="200">
          <v-list-item :title="user.name" :subtitle="user.isAdmin ? 'Admin' : 'Member'" />
          <v-divider />
          <v-list-item prepend-icon="mdi-history" title="My history" to="/history" />
          <v-list-item prepend-icon="mdi-shield-account-outline" title="Account & security" @click="openAccount" />
          <v-list-item prepend-icon="mdi-logout" title="Sign out" @click="signOut" />
        </v-list>
      </v-menu>

      <template v-if="!smAndDown || mobileSearch" #extension>
        <v-tabs v-if="!smAndDown" :model-value="activeTab" bg-color="transparent" color="primary" height="48" class="ml-2">
          <v-tab v-for="n in nav" :key="n.to" :value="n.to" :to="n.to" :ripple="false" class="font-weight-bold">
            {{ n.title }}
          </v-tab>
        </v-tabs>
        <v-text-field
          v-else
          v-model="q"
          class="mx-3"
          placeholder="Search what's said, shown or noted…"
          prepend-inner-icon="mdi-magnify"
          single-line
          autofocus
          @keydown.enter="search"
          @keydown.esc="mobileSearch = false"
        />
      </template>
    </v-app-bar>

    <v-navigation-drawer v-if="smAndDown" v-model="drawer" temporary>
      <v-list nav>
        <v-list-item v-for="n in nav" :key="n.to" :to="n.to" :exact="n.to === '/'" :prepend-icon="n.icon" :title="n.title" />
      </v-list>
    </v-navigation-drawer>

    <v-main>
      <v-container class="page">
        <!-- A new page for every URL, except pages that keep their state while they change their
             own query (the timeline's range): those are only replaced when the path changes. -->
        <RouterView :key="$route.meta.ownQuery ? $route.path : $route.fullPath" />
      </v-container>
    </v-main>

    <v-footer id="app-footer" color="black" class="flex-grow-0">
      <v-container class="page d-flex flex-wrap align-center ga-2 py-4">
        <LogoMark :size="22" class="mr-2" />
        <span class="brand-name text-body-2">{{ APP_NAME }}</span>
        <span class="text-body-2 text-medium-emphasis">Video study library</span>
        <v-spacer />
        <span class="text-body-2 text-medium-emphasis">&copy; {{ year }}</span>
      </v-container>
    </v-footer>
    <ConfirmDialog />
  </v-app>
</template>
