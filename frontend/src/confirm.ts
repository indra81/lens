/** A confirmation dialog in the app's own style, in place of the browser's confirm():
 *    if (!(await askConfirm({ title: 'Reprocess this video?', ... }))) return
 *  One dialog for the whole app (ConfirmDialog in App.vue); it resolves true on the confirm
 *  button, false on Cancel, Escape or a click outside. */
import { reactive } from 'vue'

export interface ConfirmOptions {
  title: string
  text?: string
  /** Lines shown as a list, e.g. what will be deleted. */
  items?: string[]
  /** A reassuring line under the list ("Members can pick a language again"). */
  note?: string
  confirmText?: string
  cancelText?: string
  icon?: string
  /** Red confirm button and warning icon, for what deletes or can't be undone. */
  danger?: boolean
}

export const confirmState = reactive<{ open: boolean; options: ConfirmOptions | null; resolve: ((ok: boolean) => void) | null }>({
  open: false,
  options: null,
  resolve: null,
})

export function askConfirm(options: ConfirmOptions): Promise<boolean> {
  confirmState.resolve?.(false)   // a dialog still open counts as cancelled
  return new Promise((resolve) => {
    confirmState.options = options
    confirmState.resolve = resolve
    confirmState.open = true
  })
}

export function answerConfirm(ok: boolean) {
  const resolve = confirmState.resolve
  confirmState.resolve = null
  confirmState.open = false
  resolve?.(ok)
}
