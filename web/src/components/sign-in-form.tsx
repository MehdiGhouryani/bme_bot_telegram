"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { apiRequest, type AuthSession } from "@/lib/api";

type LinkStart = { request_id: string; deep_link: string; expires_at: number };
type LinkStatus = { status: "pending" | "linked" | "completed" | "expired" };

export function SignInForm({ destination }: { destination: string }) {
  const router = useRouter();
  const [request, setRequest] = useState<LinkStart | null>(null);
  const [status, setStatus] = useState<LinkStatus["status"] | "idle">("idle");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const completing = useRef(false);

  async function startLink() {
    setBusy(true);
    setError("");
    setRequest(null);
    setStatus("idle");
    completing.current = false;
    try {
      const data = await apiRequest<LinkStart>("/auth/telegram/link/start", { method: "POST" });
      setRequest(data);
      setStatus("pending");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ساخت لینک ورود ممکن نشد.");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!request) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async () => {
      try {
        const result = await apiRequest<LinkStatus>(
          `/auth/telegram/link/status?request_id=${encodeURIComponent(request.request_id)}`,
        );
        if (!active) return;
        setStatus(result.status);
        if (result.status === "completed") {
          try {
            await apiRequest<AuthSession>("/auth/me");
          } catch {
            if (!active) return;
            setRequest(null);
            setStatus("idle");
            setError("درخواست قبلی تکمیل شده اما نشست فعال نیست. یک لینک تازه بساز.");
            return;
          }
          if (!active) return;
          window.dispatchEvent(new Event("studentsbme:auth-changed"));
          router.replace(destination);
          return;
        }
        if (result.status === "linked" && !completing.current) {
          completing.current = true;
          await apiRequest<AuthSession>("/auth/telegram/link/complete", {
            method: "POST",
            body: JSON.stringify({ request_id: request.request_id }),
          });
          if (!active) return;
          window.dispatchEvent(new Event("studentsbme:auth-changed"));
          setStatus("completed");
          router.replace(destination);
          return;
        }
        if (result.status !== "expired") {
          timer = setTimeout(poll, 1800);
        }
      } catch (reason) {
        if (!active) return;
        completing.current = false;
        setError(reason instanceof Error ? reason.message : "بررسی وضعیت ورود ممکن نشد.");
        timer = setTimeout(poll, 3000);
      }
    };

    timer = setTimeout(poll, 1200);
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [request, router, destination]);

  return (
    <section className="page-section container narrow-container">
      <div className="auth-card">
        <div className="auth-symbol">↗</div>
        <span className="eyebrow">ورود امن</span>
        <h1>ورود با حساب تلگرام</h1>
        <p className="auth-intro">برای استفاده از دستیار هوشمند، حساب تلگرام خود را به این وب‌سایت متصل کن.</p>

        {status === "idle" && (
          <button className="button button-primary button-wide" type="button" onClick={() => void startLink()} disabled={busy}>
            {busy ? "در حال ساخت لینک..." : "ساخت لینک اتصال"}
          </button>
        )}

        {request && status !== "completed" && (
          <div className="link-flow">
            <a className="button button-primary button-wide" href={request.deep_link} target="_blank" rel="noopener noreferrer">
              باز کردن ربات در تلگرام <span aria-hidden="true">↗</span>
            </a>
            <div className="status-line" aria-live="polite">
              <span className={`status-dot ${status === "linked" ? "is-linked" : ""}`} />
              {status === "pending" ? "منتظر تأیید شما در تلگرام..." : status === "linked" ? "حساب متصل شد؛ در حال ایجاد نشست امن..." : "درخواست اتصال منقضی شد."}
            </div>
            <p className="auth-hint">در صفحه ربات، شروع را بزن و سپس به این صفحه برگرد. این صفحه وضعیت اتصال را بررسی می‌کند.</p>
            {status === "expired" && <button className="button button-outline button-wide" type="button" onClick={() => void startLink()}>ساخت لینک جدید</button>}
          </div>
        )}

        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="auth-footnote"><span>🔒</span> توکن نشست در کوکی امن و غیرقابل‌دسترسی از JavaScript نگه‌داری می‌شود.</div>
        <Link href="/" className="back-link">بازگشت به صفحه اصلی</Link>
      </div>
    </section>
  );
}
