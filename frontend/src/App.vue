<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDisplay } from 'vuetify'
import { currentUser, keycloak } from './auth'

const router = useRouter()
const route = useRoute()
const { smAndDown } = useDisplay()
const user = currentUser()
const q = ref((route.query.q as string) || '')
const drawer = ref(false)

const nav = [
  { title: 'Videos', to: '/', icon: 'mdi-play-box-multiple-outline' },
  { title: 'Series', to: '/series', icon: 'mdi-folder-play-outline' },
  ...(user.isAdmin ? [{ title: 'Processing', to: '/status', icon: 'mdi-progress-clock' }] : []),
]

function search() {
  if (q.value.trim().length >= 2) router.push({ path: '/search', query: { q: q.value.trim() } })
}

function signOut() {
  keycloak.logout({ redirectUri: window.location.origin })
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
    <v-app-bar flat border="b" density="comfortable">
      <v-app-bar-nav-icon v-if="smAndDown" @click="drawer = !drawer" />
      <RouterLink to="/" class="brand text-h6 ml-4 mr-6">
        <v-icon icon="mdi-aperture" color="primary" class="mr-2" />Lens
      </RouterLink>

      <template v-if="!smAndDown">
        <v-btn v-for="n in nav" :key="n.to" :to="n.to" :exact="n.to === '/'" variant="text" :prepend-icon="n.icon">
          {{ n.title }}
        </v-btn>
      </template>

      <v-spacer />
      <v-text-field
        v-model="q"
        class="search mx-2"
        placeholder="Search what's said, shown or noted…"
        prepend-inner-icon="mdi-magnify"
        rounded="pill"
        bg-color="surface"
        single-line
        @keydown.enter="search"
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
          <v-list-item prepend-icon="mdi-logout" title="Sign out" @click="signOut" />
        </v-list>
      </v-menu>
    </v-app-bar>

    <v-navigation-drawer v-if="smAndDown" v-model="drawer" temporary>
      <v-list nav>
        <v-list-item v-for="n in nav" :key="n.to" :to="n.to" :exact="n.to === '/'" :prepend-icon="n.icon" :title="n.title" />
      </v-list>
    </v-navigation-drawer>

    <v-main>
      <v-container class="page">
        <RouterView :key="$route.fullPath" />
      </v-container>
    </v-main>
  </v-app>
</template>
