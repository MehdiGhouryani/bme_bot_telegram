import type { Metadata } from "next";
import { EducationLibrary } from "@/components/education-library";
import { getEducationContent, getFaqContent } from "@/lib/server-api";

export const metadata: Metadata = {
  title: "مرکز آموزش مهندسی پزشکی",
  description: "پرسش‌های متداول، سنسورها و قطعات الکترونیکی در مهندسی پزشکی.",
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
        <span className="eyebrow">مرکز دانش</span>
        <h1>یادگیری را ادامه بده</h1>
        <p>به محتوای آموزشی ثبت‌شده در StudentsBME دسترسی داشته باش.</p>
      </div>
      <EducationLibrary
        initialFaq={faq}
        initialContent={content}
        initialError={initialError}
      />
    </section>
  );
}
