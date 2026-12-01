<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { currentUser, keycloak } from './auth'

const router = useRouter()
const q = ref('')
const user = currentUser()

function search() {
  if (q.value.trim().length >= 2) router.push({ path: '/search', query: { q: q.value.trim() } })
}

function signOut() {
  keycloak.logout({ redirectUri: window.location.origin })
}
</script>

<template>
  <header class="topbar">
    <RouterLink to="/" class="brand">Lens</RouterLink>
    <form class="search" @submit.prevent="search">
      <input v-model="q" type="search" placeholder="Search what's said, shown or noted…" />
    </form>
    <span class="user">{{ user.name }}</span>
    <button class="link" @click="signOut">Sign out</button>
  </header>
  <main class="page">
    <RouterView :key="$route.fullPath" />
  </main>
</template>
