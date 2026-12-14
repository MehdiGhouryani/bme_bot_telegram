import Link from "next/link";

export function SiteFooter() {
  return (
    <footer className="site-footer">
      <div className="container footer-inner">
        <div>
          <strong>StudentsBME</strong>
          <p>مرجعی برای یادگیری، شناخت و کار با فناوری‌های مهندسی پزشکی.</p>
        </div>
        <div className="footer-links">
          <Link href="/equipment">تجهیزات پزشکی</Link>
          <Link href="/education">مطالب آموزشی</Link>
          <Link href="/assistant">دستیار هوشمند</Link>
        </div>
        <small>محتوای آموزشی جایگزین دفترچه سازنده یا دستورالعمل ایمنی نیست.</small>
      </div>
    </footer>
  );
}
