import { apiRequest, type AuthSession } from "@/lib/api";

type TelegramWindow = Window & {
  Telegram?: { WebApp?: { initData?: string; ready?: () => void } };
};

let launchAttempt: Promise<AuthSession> | undefined;
let suppressed = false;

export function suppressMiniAppLogin() {
  suppressed = true;
  launchAttempt = undefined;
  try { sessionStorage.setItem("studentsbme-mini-logout", "1"); } catch { /* optional */ }
}

export async function getWebSession(): Promise<AuthSession> {
  const sdk = (window as TelegramWindow).Telegram?.WebApp;
  const signedLaunch = sdk?.initData || new URLSearchParams(location.hash.slice(1)).get("tgWebAppData");
  try { sdk?.ready?.(); } catch { /* optional SDK */ }
  let loggedOut = suppressed;
  try { loggedOut ||= sessionStorage.getItem("studentsbme-mini-logout") === "1"; } catch { /* optional */ }
  if (signedLaunch && !loggedOut) {
    launchAttempt ??= apiRequest<AuthSession>("/auth/telegram/mini-app", {
      method: "POST", body: JSON.stringify({ init_data: signedLaunch }),
      signal: AbortSignal.timeout(15000),
    });
    await launchAttempt;
  }
  return apiRequest<AuthSession>("/auth/me", { signal: AbortSignal.timeout(15000) });
}
