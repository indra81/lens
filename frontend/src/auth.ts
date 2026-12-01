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

export async function getToken(): Promise<string> {
  // Refresh when the token expires within 30 seconds.
  await keycloak.updateToken(30)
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
