/** Reading what Keycloak rendered (template.ftl) into plain data for the Vue app. */

export interface Parts {
  appName: string
  background: string
  title: string
  message: { type: 'success' | 'warning' | 'error' | 'info'; html: string } | null
  username: { name: string; restartUrl: string; restartLabel: string } | null
  page: { name: string; data: DOMStringMap } | null  // a page this app draws itself (data-lens-page)
  form: HTMLElement | null      // otherwise Keycloak's own form, moved into the card as it is
  extras: HTMLElement[]         // "try another way", info text, social providers
}

const take = (root: HTMLElement, id: string): HTMLElement | null => {
  const el = root.querySelector<HTMLElement>(`#${id}`)
  el?.remove()
  return el && (el.textContent?.trim() || el.querySelector('input, a, button, form')) ? el : null
}

/** Some Keycloak texts contain HTML entities ("&laquo; Back to Login"); labels are shown as text. */
function decodeLabels(data: DOMStringMap): DOMStringMap {
  const box = document.createElement('textarea')
  const out: DOMStringMap = {}
  for (const [key, value] of Object.entries(data)) {
    if (value !== undefined && /Label$|^instruction$/.test(key)) {
      box.innerHTML = value
      out[key] = box.value
    } else {
      out[key] = value
    }
  }
  return out
}

export function readParts(root: HTMLElement): Parts {
  const d = root.dataset
  const message = root.querySelector<HTMLElement>('#kc-part-message')
  const username = root.querySelector<HTMLElement>('#kc-part-username')
  const title = root.querySelector<HTMLElement>('#kc-part-title')
  const form = take(root, 'kc-part-form')
  const lensPage = form?.querySelector<HTMLElement>('[data-lens-page]')
  return {
    appName: d.appName || 'Lens',
    background: d.background || '',
    title: title?.textContent?.trim() ?? '',
    message: message
      ? { type: (message.dataset.type as 'error') || 'info', html: message.innerHTML.trim() }
      : null,
    username: username
      ? {
          name: username.dataset.username ?? '',
          restartUrl: username.dataset.restartUrl ?? '',
          restartLabel: username.dataset.restartLabel ?? '',
        }
      : null,
    page: lensPage ? { name: lensPage.dataset.lensPage!, data: decodeLabels(lensPage.dataset) } : null,
    form: lensPage ? null : form,
    extras: ['kc-part-try-another-way', 'kc-part-info', 'kc-part-social']
      .map((id) => take(root, id))
      .filter((el): el is HTMLElement => !!el && !(lensPage && el.id === 'kc-part-info')),
  }
}
