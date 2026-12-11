<script setup lang="ts">
/** The app's confirmation dialog (see confirm.ts): title with an icon, what will happen, and
 *  Cancel / confirm. Cancel has the focus, so Enter doesn't confirm by accident. */
import { computed } from 'vue'
import { answerConfirm, confirmState } from '../confirm'

const o = computed(() => confirmState.options)
const color = computed(() => (o.value?.danger ? 'error' : 'primary'))
const icon = computed(() => o.value?.icon ?? (o.value?.danger ? 'mdi-alert-outline' : 'mdi-help-circle-outline'))
</script>

<template>
  <v-dialog
    :model-value="confirmState.open"
    max-width="460"
    @update:model-value="(v: boolean) => !v && answerConfirm(false)"
  >
    <v-card v-if="o" class="confirm-dialog pa-2" rounded="lg">
      <v-card-item>
        <template #prepend>
          <v-avatar :color="color" variant="tonal" size="44" class="mr-1">
            <v-icon :icon="icon" size="24" />
          </v-avatar>
        </template>
        <v-card-title class="confirm-title text-wrap">{{ o.title }}</v-card-title>
      </v-card-item>

      <v-card-text class="pt-2 text-body-2">
        <p v-if="o.text" class="mb-3">{{ o.text }}</p>
        <v-list v-if="o.items?.length" density="compact" class="py-0 mb-2 bg-transparent">
          <v-list-item v-for="item in o.items" :key="item" class="px-0" min-height="28">
            <template #prepend>
              <v-icon :icon="o.danger ? 'mdi-close-circle-outline' : 'mdi-circle-small'" :color="color" size="18" class="mr-n4" />
            </template>
            <span class="text-body-2">{{ item }}</span>
          </v-list-item>
        </v-list>
        <div v-if="o.note" class="d-flex align-start ga-2 text-medium-emphasis">
          <v-icon icon="mdi-information-outline" size="18" class="mt-1" />
          <span>{{ o.note }}</span>
        </div>
      </v-card-text>

      <v-card-actions class="px-4 pb-3">
        <v-spacer />
        <v-btn variant="text" autofocus @click="answerConfirm(false)">{{ o.cancelText ?? 'Cancel' }}</v-btn>
        <v-btn :color="color" variant="flat" class="px-4" @click="answerConfirm(true)">{{ o.confirmText ?? 'OK' }}</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
/* The app's display font (spaced capitals) is for page titles; a question reads better plain. */
.confirm-title {
  font-family: inherit !important;
  font-size: 1.15rem !important;
  font-weight: 600 !important;
  letter-spacing: normal !important;
  text-transform: none !important;
  line-height: 1.35;
}
</style>
