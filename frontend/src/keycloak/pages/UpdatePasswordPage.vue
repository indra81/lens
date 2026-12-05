<script setup lang="ts">
/** Choose a (new) password: after a temporary password, a reset link, or when asked by the app. */
import { ref } from 'vue'
import PasswordField from '../PasswordField.vue'

const props = defineProps<{ data: DOMStringMap }>()
const d = props.data
const sending = ref(false)
const logoutOthers = ref(true)
</script>

<template>
  <form :action="d.action" method="post" novalidate @submit="sending = true">
    <PasswordField
      name="password-new"
      :label="d.newLabel!"
      autocomplete="new-password"
      autofocus
      :error="d.errorNew"
      :show-label="d.showPassword!"
      :hide-label="d.hidePassword!"
      class="mb-4"
    />
    <PasswordField
      name="password-confirm"
      :label="d.confirmLabel!"
      autocomplete="new-password"
      :error="d.errorConfirm"
      :show-label="d.showPassword!"
      :hide-label="d.hidePassword!"
    />
    <v-checkbox
      v-model="logoutOthers"
      name="logout-sessions"
      :label="d.logoutLabel"
      density="compact"
      hide-details
      color="primary"
      class="mt-2 mb-4"
    />
    <div class="d-flex ga-2">
      <v-btn type="submit" class="flex-grow-1" size="large" color="blue-darken-2" variant="flat" :loading="sending">
        {{ d.submitLabel }}
      </v-btn>
      <v-btn v-if="d.cancelLabel" type="submit" name="cancel-aia" value="true" size="large" variant="outlined">
        {{ d.cancelLabel }}
      </v-btn>
    </div>
  </form>
</template>
