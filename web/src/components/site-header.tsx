"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ThemeToggle } from "@/components/theme-toggle";
import { useCallback, useEffect, useState } from "react";
import { apiRequest, type AuthSession } from "@/lib/api";
import { getWebSession, suppressMiniAppLogin } from "@/lib/telegram-session";

export function SiteHeader() {
  const pathname = usePathname();
  const [session, setSession] = useState<AuthSession | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const refreshSession = useCallback(async () => {
    try {
      setSession(await getWebSession());
    } catch {
      setSession(null);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(refreshSession);
    const onAuthChange = () => void refreshSession();
    window.addEventListener("studentsbme:auth-changed", onAuthChange);
    return () => window.removeEventListener("studentsbme:auth-changed", onAuthChange);
  }, [refreshSession]);

  async function logout() {
    setLoggingOut(true);
    try {
      await apiRequest<{ ok: boolean }>("/auth/logout", { method: "POST" });
      suppressMiniAppLogin();
      setSession(null);
      window.dispatchEvent(new Event("studentsbme:auth-changed"));
    } catch {
      // Keep the current session indicator if the server cannot confirm logout.
    } finally {
      setLoggingOut(false);
    }
  }

  return (
    <header className="site-header">
      <div className="container header-inner">
        {session && <span className="telegram-user-name" title={[session.first_name, session.last_name].filter(Boolean).join(" ")}>{session.first_name || session.username || "حساب من"}</span>}
        <Link className="brand" href="/" aria-label="StudentsBME، صفحه اصلی" onClick={() => setMenuOpen(false)}>
          <span className="brand-mark">
            {/* Existing repository logo; keep the source asset unchanged. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/brand-symbol.svg" alt="" width="38" height="38" />
          </span>
          <span className="brand-copy">
            <strong>StudentsBME</strong>
          </span>
        </Link>

        <button
          className="mobile-menu-toggle"
          type="button"
          aria-expanded={menuOpen}
          aria-controls="main-nav"
          aria-label={menuOpen ? "بستن منو" : "باز کردن منو"}
          onClick={() => setMenuOpen((value) => !value)}
        >
          <span />
          <span />
          <span />
        </button>

        <nav id="main-nav" className={`main-nav ${menuOpen ? "is-open" : ""}`} aria-label="ناوبری اصلی">
          <Link href="/" aria-current={pathname === "/" ? "page" : undefined} onClick={() => setMenuOpen(false)}>خانه</Link>
          <Link href="/equipment" aria-current={pathname === "/equipment" ? "page" : pathname.startsWith("/equipment/") ? "location" : undefined} onClick={() => setMenuOpen(false)}>کتابخانه</Link>
          <Link href="/assistant" aria-current={pathname === "/assistant" ? "page" : undefined} onClick={() => setMenuOpen(false)}>دستیار هوشمند</Link>
        </nav>

        <div className="header-actions">
          <ThemeToggle />
          {session ? (
            <>
              <button className="button button-quiet button-small" type="button" onClick={logout} disabled={loggingOut}>
                {loggingOut ? "..." : "خروج"}
              </button>
            </>
          ) : (
            <Link className="button button-outline button-small" href="/sign-in" onClick={() => setMenuOpen(false)}>ورود با تلگرام</Link>
          )}
        </div>
      </div>
    </header>
  );
}
