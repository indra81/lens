<script setup lang="ts">
/** Sign in: username or email, password, remember me, forgot password. Posts the usual Keycloak form. */
import { ref } from 'vue'
import PasswordField from '../PasswordField.vue'

const props = defineProps<{ data: DOMStringMap }>()
const d = props.data
const sending = ref(false)
const remember = ref(d.rememberMeChecked === 'true')
</script>

<template>
  <form :action="d.action" method="post" novalidate @submit="sending = true">
    <v-text-field
      v-if="d.usernameHidden !== 'true'"
      id="username"
      name="username"
      :model-value="d.username"
      :label="d.usernameLabel"
      autocomplete="username"
      autofocus
      :error-messages="d.error || undefined"
      density="comfortable"
      class="mb-4"
    />
    <PasswordField
      name="password"
      :label="d.passwordLabel!"
      autocomplete="current-password"
      :autofocus="d.usernameHidden === 'true'"
      :error="d.usernameHidden === 'true' ? d.error : undefined"
      :show-label="d.showPassword!"
      :hide-label="d.hidePassword!"
    />
    <div class="d-flex align-center justify-space-between flex-wrap mt-2 mb-4">
      <v-checkbox
        v-if="d.rememberMe === 'true'"
        v-model="remember"
        name="rememberMe"
        :label="d.rememberMeLabel"
        density="compact"
        hide-details
        color="primary"
      />
      <span v-else />
      <a v-if="d.forgotUrl" :href="d.forgotUrl" class="lens-link">{{ d.forgotLabel }}</a>
    </div>
    <input type="hidden" name="credentialId" :value="d.credentialId ?? ''" />
    <v-btn type="submit" name="login" block size="large" color="blue-darken-2" variant="flat" :loading="sending">
      {{ d.submitLabel }}
    </v-btn>
    <p v-if="d.registerUrl" class="text-body-2 text-center mt-5">
      {{ d.noAccountLabel }} <a :href="d.registerUrl" class="lens-link">{{ d.registerLabel }}</a>
    </p>
  </form>
</template>
