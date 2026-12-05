<script setup lang="ts">
/** Shows a piece of Keycloak's own HTML (a form, a link) as it is: the element is moved, not copied,
 *  so its inputs, buttons and scripts keep working. Styled to match in login.css (.kc-server). */
import { onMounted, ref } from 'vue'

const props = defineProps<{ el: HTMLElement }>()
const box = ref<HTMLElement | null>(null)
onMounted(() => box.value?.appendChild(props.el))
</script>

<template>
  <div ref="box" class="kc-server" />
</template>
