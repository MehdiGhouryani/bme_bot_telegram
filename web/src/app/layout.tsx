import type { Metadata, Viewport } from "next";
import "@fontsource-variable/vazirmatn";
import "./globals.css";
import { ConnectionStatus } from "@/components/connection-status";
import { SiteHeader } from "@/components/site-header";
import { SiteFooter } from "@/components/site-footer";

export const metadata: Metadata = {
  title: {
    default: "StudentsBME | دانش مهندسی پزشکی",
    template: "%s | StudentsBME",
  },
  description: "کتابخانه تجهیزات پزشکی، محتوای آموزشی و دستیار هوشمند مهندسی پزشکی.",
  applicationName: "StudentsBME",
  icons: { icon: "/brand-symbol.svg" },
};

export const viewport: Viewport = {
  themeColor: "#f5fafc",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="fa" dir="rtl">
      <body>
        <div className="app-shell">
          <a className="skip-link" href="#main-content">رفتن به محتوای اصلی</a>
          <SiteHeader />
          <ConnectionStatus />
          <main id="main-content" className="main-content" tabIndex={-1}>{children}</main>
          <SiteFooter />
        </div>
      </body>
    </html>
  );
}
