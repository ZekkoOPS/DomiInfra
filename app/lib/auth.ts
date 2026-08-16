import { PublicClientApplication, type AccountInfo, type AuthenticationResult } from "@azure/msal-browser";

export type AuthUser = { access_token: string; expired: boolean; profile: Record<string, unknown> };

let msalManager: PublicClientApplication | undefined;
let msalInitialization: Promise<PublicClientApplication> | undefined;
let loginCompletion: Promise<AuthUser | null> | undefined;

function publicValue(name: string): string | undefined {
  return import.meta.env[name] as string | undefined;
}

const publicAuthEnabled = publicValue("VITE_AUTH_ENABLED");
const entraTenantId = publicValue("VITE_ENTRA_TENANT_ID") ?? "";
const entraClientId = publicValue("VITE_ENTRA_CLIENT_ID") ?? "";
const entraApiScope = publicValue("VITE_ENTRA_API_SCOPE") ?? "";

export const authEnabled = publicAuthEnabled === "true";
export const entraPendingConfiguration = !entraTenantId || !entraClientId || !entraApiScope;
export const authProvider = "entra" as const;

async function getMsalManager(): Promise<PublicClientApplication> {
  if (typeof window === "undefined") throw new Error("MSAL est disponible uniquement dans le navigateur");
  if (msalManager) return msalManager;
  msalInitialization ??= (async () => {
    const instance = new PublicClientApplication({
      auth: { clientId: entraClientId, authority: `https://login.microsoftonline.com/${entraTenantId}`, redirectUri: window.location.origin, postLogoutRedirectUri: window.location.origin },
      cache: { cacheLocation: "sessionStorage" }, system: { allowPlatformBroker: false },
    });
    await instance.initialize();
    msalManager = instance;
    return instance;
  })();
  return msalInitialization;
}

function entraUser(result: AuthenticationResult, account: AccountInfo): AuthUser {
  return { access_token: result.accessToken, expired: Boolean(result.expiresOn && result.expiresOn.getTime() <= Date.now()), profile: { ...(account.idTokenClaims ?? {}), name: account.name, preferred_username: account.username } };
}

async function completeEntraLogin(): Promise<AuthUser | null> {
  const instance = await getMsalManager();
  const redirected = await instance.handleRedirectPromise();
  const account = redirected?.account ?? instance.getActiveAccount() ?? instance.getAllAccounts()[0];
  if (!account) return null;
  instance.setActiveAccount(account);
  const result = redirected?.accessToken ? redirected : await instance.acquireTokenSilent({ account, scopes: [entraApiScope] });
  return entraUser(result, account);
}

export function completeLoginIfNeeded(): Promise<AuthUser | null> {
  if (!authEnabled) return Promise.resolve(null);
  loginCompletion ??= completeEntraLogin();
  return loginCompletion;
}

export async function login(): Promise<void> {
  const instance = await getMsalManager();
  await instance.loginRedirect({ scopes: ["openid", "profile", "email", entraApiScope], redirectStartPage: window.location.href });
}

export async function logout(): Promise<void> {
  const instance = await getMsalManager();
  await instance.logoutRedirect({ account: instance.getActiveAccount(), postLogoutRedirectUri: window.location.origin });
}
