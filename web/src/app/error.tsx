"use client";

import { useEffect } from "react";

export default function ErrorPage({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // The request ID in the API response is the support reference; avoid logging private data here.
    void error.digest;
  }, [error]);

  return (
    <section className="page-section container">
      <div className="state-panel state-error" role="alert">
        <span className="state-icon">!</span>
        <h1>بارگذاری این صفحه با مشکل روبه‌رو شد</h1>
        <p>می‌توانی دوباره تلاش کنی یا به صفحه اصلی برگردی.</p>
        <button className="button button-primary" type="button" onClick={reset}>تلاش دوباره</button>
      </div>
    </section>
  );
}
