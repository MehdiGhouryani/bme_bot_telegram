import type { Metadata, Viewport } from "next";
import "./globals.css";
import { SiteHeader } from "@/components/site-header";
import { SiteFooter } from "@/components/site-footer";

export const metadata: Metadata = {
  title: {
    default: "StudentsBME | دانش مهندسی پزشکی",
    template: "%s | StudentsBME",
  },
  description: "کتابخانه تجهیزات پزشکی، محتوای آموزشی و دستیار هوشمند مهندسی پزشکی.",
  applicationName: "StudentsBME",
  alternates: { canonical: "/" },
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
          <SiteHeader />
          <main className="main-content">{children}</main>
          <SiteFooter />
        </div>
      </body>
    </html>
  );
}
