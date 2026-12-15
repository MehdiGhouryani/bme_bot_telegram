import type { Metadata } from "next";
import Link from "next/link";
import { EducationLibrary } from "@/components/education-library";
import { getEducationContent, getFaqContent } from "@/lib/server-api";

export const metadata: Metadata = {
  title: "مرکز آموزش مهندسی پزشکی",
  description: "کتابخانه تجهیزات پزشکی، پرسش‌های متداول، سنسورها و قطعات الکترونیکی.",
};

export default async function EducationPage() {
  const [faq, content] = await Promise.all([
    getFaqContent(),
    getEducationContent(),
  ]);
  const initialError = !faq || !content
    ? "دریافت محتوای آموزشی از سرور ممکن نشد. دوباره تلاش کن."
    : "";

  return (
    <section className="page-section container">
      <div className="page-heading">
        <h1>آموزش مهندسی پزشکی</h1>
        <p>تجهیزات را بشناس و مفاهیم تخصصی را مرور کن.</p>
      </div>
      <Link href="/equipment" className="education-primary">
        <span className="path-icon" aria-hidden="true">▤</span>
        <div>
          <h2>کتابخانه تجهیزات پزشکی</h2>
          <p>جست‌وجو، دسته‌بندی، ساختار، عملکرد و نکات ایمنی دستگاه‌ها.</p>
        </div>
        <span className="education-primary-arrow" aria-hidden="true">←</span>
      </Link>
      <h2 className="education-secondary-title">مفاهیم و منابع آموزشی</h2>
      <EducationLibrary
        initialFaq={faq}
        initialContent={content}
        initialError={initialError}
      />
    </section>
  );
}
