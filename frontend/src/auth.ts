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

/** Never settles: the page is on its way to the login server, so callers wait quietly
 *  instead of showing an error that would flash on screen just before the page goes. */
const leaving = new Promise<never>(() => {})

/** The login session is over (idle too long, past its maximum, or ended by an admin):
 *  go through the login server, which brings the member back to this page. While their
 *  Keycloak sign-in is still valid (another tab kept it alive) that happens without a
 *  login form, just like reloading the page. */
export function sessionExpired(): Promise<never> {
  if (!redirecting) {
    redirecting = true
    keycloak.login({ redirectUri: window.location.href })
  }
  return leaving
}

/** Keycloak refused the refresh (keycloak-js then signs the member out), or the refresh
 *  token itself ran out: only signing in again helps. */
function refreshRefused(e: unknown): boolean {
  const status = (e as { response?: { status?: number } } | null)?.response?.status
  const exp = keycloak.refreshTokenParsed?.exp
  return status === 400 || !keycloak.authenticated || (exp !== undefined && exp * 1000 < Date.now())
}

export async function getToken(): Promise<string> {
  if (redirecting) return leaving
  try {
    // Refresh when the token expires within 30 seconds.
    await keycloak.updateToken(30)
  } catch (e) {
    if (refreshRefused(e)) return sessionExpired()
    // Anything else, like a network hiccup: try once more before it becomes an error.
    await new Promise((r) => setTimeout(r, 1000))
    try {
      await keycloak.updateToken(30)
    } catch (e2) {
      if (refreshRefused(e2)) return sessionExpired()
      throw e2
    }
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
