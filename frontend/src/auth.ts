import Keycloak from 'keycloak-js'

export const keycloak = new Keycloak({
  url: import.meta.env.VITE_KEYCLOAK_URL || 'http://localhost:8180',
  realm: 'lens',
  clientId: 'lens-web',
})

/** Sends the visitor to the Keycloak login page if they aren't signed in yet. */
export async function initAuth(): Promise<void> {
  await keycloak.init({
    onLoad: 'login-required',
    pkceMethod: 'S256',
    checkLoginIframe: false,
  })
}

let redirecting = false

/** The login session is over (idle too long, past its maximum, or ended by an admin):
 *  go to the login page, which brings the member back to this page afterwards. */
export function sessionExpired(): void {
  if (redirecting) return
  redirecting = true
  keycloak.login({ redirectUri: window.location.href })
}

export async function getToken(): Promise<string> {
  try {
    // Refresh when the token expires within 30 seconds.
    await keycloak.updateToken(30)
  } catch (e) {
    // Keycloak refused the refresh (it signs the member out in keycloak-js), or the
    // refresh token itself ran out. Anything else, like a network error, stays an error.
    const exp = keycloak.refreshTokenParsed?.exp
    if (!keycloak.authenticated || (exp !== undefined && exp * 1000 < Date.now())) sessionExpired()
    throw e
  }
  return keycloak.token!
}

export function currentUser() {
  const t = keycloak.tokenParsed as
    | { sub: string; name?: string; preferred_username?: string; realm_access?: { roles: string[] } }
    | undefined
  return {
    sub: t?.sub ?? '',
    name: t?.name ?? t?.preferred_username ?? '',
    isAdmin: t?.realm_access?.roles.includes('admin') ?? false,
  }
}
