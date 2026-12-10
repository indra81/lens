// The site's name next to the logo in the top bar, as in the app. The name comes from the page
// title ("<name> · Account", set in theme.properties from KEYCLOAK_APP_NAME). The console is a
// React app that can redraw the bar, so the name is put back whenever it goes missing.
const name = document.title.replace(/ · Account$/, '')

function addName() {
  const brand = document.querySelector('.pf-v5-c-masthead__brand')
  if (!brand || brand.querySelector('.lens-brand-name')) return
  const span = document.createElement('span')
  span.className = 'lens-brand-name'
  span.textContent = name
  brand.appendChild(span)
  const img = brand.querySelector('img')
  if (img) img.alt = ''  // the name says it already
  brand.setAttribute('aria-label', name)
}

new MutationObserver(addName).observe(document.body, { childList: true, subtree: true })
addName()
