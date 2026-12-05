<script setup lang="ts">
/** Forgot password: ask for the username or email; Keycloak emails a link. */
import { ref } from 'vue'

const props = defineProps<{ data: DOMStringMap }>()
const d = props.data
const sending = ref(false)
</script>

<template>
  <form :action="d.action" method="post" @submit="sending = true">
    <p class="text-body-2 text-medium-emphasis mb-4">{{ d.instruction }}</p>
    <v-text-field
      id="username"
      name="username"
      :model-value="d.username"
      :label="d.usernameLabel"
      autocomplete="username"
      autofocus
      :error-messages="d.error || undefined"
      density="comfortable"
      class="mb-5"
    />
    <v-btn type="submit" block size="large" color="blue-darken-2" variant="flat" :loading="sending">
      {{ d.submitLabel }}
    </v-btn>
    <v-btn :href="d.backUrl" block variant="text" class="mt-2">{{ d.backLabel }}</v-btn>
  </form>
</template>
