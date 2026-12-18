"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { equipmentRoute } from "@/lib/equipment-route";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import {setLibraryAccount} from "@/lib/library-account";
import { ThemeToggle } from "@/components/theme-toggle";
import { apiRequest, type AuthSession } from "@/lib/api";
import { getWebSession, suppressMiniAppLogin } from "@/lib/telegram-session";

function HeaderIcon({ kind }: { kind: "home" | "book" | "chat" | "user" }) {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {kind === "home" && <path d="m3 10 9-7 9 7v10h-6v-6H9v6H3z" />}
    {kind === "book" && <path d="M12 5C9 3 5 3 3 4v15c3-1 6-1 9 1 3-2 6-2 9-1V4c-2-1-6-1-9 1Zm0 0v15" />}
    {kind === "chat" && <path d="M20.5 11.5a8.5 8.5 0 0 1-8.5 8.5 9 9 0 0 1-3.5-.7L4 21l1.3-4.4A8.5 8.5 0 1 1 20.5 11.5Z" />}
    {kind === "user" && <><circle cx="12" cy="8" r="3.5" /><path d="M5 21v-2a7 7 0 0 1 14 0v2" /></>}
  </svg>;
}

function AssistantSignIn({ close }: { close: () => void }) {
  const params = useSearchParams();
  return <Link className="button button-outline button-small"
    href={equipmentRoute("/sign-in", params.get("equipment_id"))} onClick={close}>ورود با تلگرام</Link>;
}

export function SiteHeader() {
  const pathname = usePathname();
  const [session, setSession] = useState<AuthSession | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const navRef = useRef<HTMLElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [canManage, setCanManage] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState("");
  const headerRef = useRef<HTMLElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    if (session) void apiRequest("/admin/access", {signal: controller.signal})
      .then(() => { if (!controller.signal.aborted) setCanManage(true); })
      .catch(() => { if (!controller.signal.aborted) setCanManage(false); });
    return () => controller.abort();
  }, [session]);

  const requestNumber = useRef(0);
  const refreshSession = useCallback(async () => {
    const version=++requestNumber.current;
    setLibraryAccount(undefined);
    setCanManage(false);
    try {
      const next=await getWebSession();
      if(version!==requestNumber.current)return;
      setSession(next);
      setLibraryAccount(next.user_id);
    } catch {
      if(version!==requestNumber.current)return;
      setSession(null);
      setLibraryAccount(null);
    } finally {
      if(version===requestNumber.current)setCheckingSession(false);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(refreshSession);
    const onAuthChange = () => void refreshSession();
    window.addEventListener("studentsbme:auth-changed", onAuthChange);
    const clearSession = () => {
      requestNumber.current++;
      setCheckingSession(false);
      setLibraryAccount(null);
      setSession(null);
      setAccountOpen(false);
    };
    window.addEventListener("studentsbme:session-expired", clearSession);
    window.addEventListener("online", onAuthChange);
    window.addEventListener("focus", onAuthChange);
    return () => {
      window.removeEventListener("online", onAuthChange);
      window.removeEventListener("focus", onAuthChange);
      window.removeEventListener("studentsbme:auth-changed", onAuthChange);
      window.removeEventListener("studentsbme:session-expired", clearSession);
    };
  }, [refreshSession]);

  useEffect(() => {
    if (!menuOpen) return;
    navRef.current?.querySelector<HTMLAnchorElement>("a")?.focus();
    const mobile = window.matchMedia("(max-width: 720px)");
    const resetMenu = () => setMenuOpen(false);
    mobile.addEventListener("change", resetMenu);
    return () => mobile.removeEventListener("change", resetMenu);
  }, [menuOpen]);

  useEffect(() => {
    function onPointer(event: PointerEvent) {
      if (!headerRef.current?.contains(event.target as Node)) {
        setAccountOpen(false);
        setMenuOpen(false);
      }
    }
    function onKey(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (accountOpen) accountButton.current?.focus();
      else if (menuOpen) menuButton.current?.focus();
      setAccountOpen(false);
      setMenuOpen(false);
    }
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [accountOpen, menuOpen]);

  function closeMenus() {
    setMenuOpen(false);
    setAccountOpen(false);
  }

  async function logout() {
    setLoggingOut(true);
    setLogoutError("");
    try {
      await apiRequest<{ ok: boolean }>("/auth/logout", { method: "POST" });
      suppressMiniAppLogin();
      setSession(null);
      setAccountOpen(false);
      window.dispatchEvent(new Event("studentsbme:auth-changed"));
    } catch {
      setLogoutError("خروج انجام نشد. دوباره تلاش کن.");
    } finally {
      setLoggingOut(false);
    }
  }

  const section = pathname.startsWith("/equipment") || pathname === "/education"
    ? { label: "کتابخانه", icon: "book" as const }
    : pathname.startsWith("/assistant")
      ? { label: "دستیار", icon: "chat" as const }
      : pathname === "/sign-in"
        ? { label: "ورود", icon: "user" as const }
        : { label: "خانه", icon: "home" as const };
  const displayName = session?.first_name || session?.username || "حساب من";
  const fullName = [session?.first_name, session?.last_name].filter(Boolean).join(" ") || displayName;

  return (
    <header className="site-header" ref={headerRef}>
      <div className="container header-inner">
        <Link className="header-location" href="/" onClick={closeMenus} aria-label={pathname === "/" ? "خانه" : `${section.label}، بازگشت به خانه`} title={section.label}>
          <HeaderIcon kind={section.icon} />
          <span>{section.label}</span>
        </Link>

        <nav ref={navRef} id="main-nav" className={`main-nav ${menuOpen ? "is-open" : ""}`} aria-label="ناوبری اصلی">
          <Link href="/" aria-current={pathname === "/" ? "page" : undefined} onClick={closeMenus}>خانه</Link>
          <Link href="/equipment" aria-current={pathname === "/equipment" ? "page" : pathname.startsWith("/equipment/") ? "location" : undefined} onClick={closeMenus}>کتابخانه</Link>
          <Link href="/assistant" aria-current={pathname === "/assistant" ? "page" : undefined} onClick={closeMenus}>دستیار هوشمند</Link>
        </nav>

        <div className="header-actions">
          <button ref={menuButton} className="mobile-menu-toggle" type="button"
            aria-expanded={menuOpen} aria-controls="main-nav" aria-label={menuOpen ? "بستن منو" : "باز کردن منو"}
            onClick={() => { setAccountOpen(false); setMenuOpen((value) => !value); }}>
            <span /><span /><span />
          </button>
          <ThemeToggle />
          <div className="header-account">
            {checkingSession ? (
              <span className="account-loading" role="status" aria-label="در حال بررسی حساب"><HeaderIcon kind="user" /></span>
            ) : session ? (
              <>
                <button ref={accountButton} className="account-trigger" type="button" title={fullName}
                  aria-label={`حساب کاربری: ${displayName}`} aria-expanded={accountOpen} aria-controls="account-panel"
                  onClick={() => { setMenuOpen(false); setLogoutError(""); setAccountOpen((value) => !value); }}>
                  <HeaderIcon kind="user" />
                  <span className="account-name">{displayName}</span>
                </button>
                <div id="account-panel" className="account-panel" hidden={!accountOpen}>
                  <strong>{fullName}</strong>
                  {session.username && <small dir="ltr">@{session.username}</small>}
                  {canManage && <Link href="/admin" onClick={() => setAccountOpen(false)}>پنل مدیریت</Link>}
                  <button className="button button-outline button-small" type="button" onClick={logout} disabled={loggingOut}>{loggingOut ? "در حال خروج…" : "خروج از حساب"}</button>
                  {logoutError && <p role="alert">{logoutError}</p>}
                </div>
              </>
            ) : pathname === "/assistant" ? (
              <Suspense fallback={<span className="account-loading" />}>
                <AssistantSignIn close={closeMenus} />
              </Suspense>
            ) : (
              <Link className="button button-outline button-small" href="/sign-in" onClick={closeMenus}>ورود با تلگرام</Link>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
