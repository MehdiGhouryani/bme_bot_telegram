import type { Metadata } from "next";
import { EducationLibrary } from "@/components/education-library";
import { EquipmentBrowser } from "@/components/equipment-browser";
import { getEquipmentCategories, getInitialEquipmentPage, getFaqContent, getEducationContent } from "@/lib/server-api";

export const metadata: Metadata = {
  title: "کتابخانه تجهیزات پزشکی",
  description: "جست‌وجو و مرور دسته‌بندی‌ها و مشخصات تجهیزات پزشکی.",
};

export default async function EquipmentPage() {
  const [categories, initialResult, faq, content] = await Promise.all([
    getEquipmentCategories(),
    getInitialEquipmentPage(),
    getFaqContent(),
    getEducationContent(),
  ]);
  const initialError = !categories || !initialResult
    ? "دریافت اطلاعات کتابخانه از سرور ممکن نشد. دوباره تلاش کن."
    : "";

  return (
    <section className="page-section container">
      <div className="page-heading">
        <h1>کتابخانه تجهیزات پزشکی</h1>
        <p>دستگاه موردنظر را جست‌وجو کن یا از دسته‌بندی‌ها برای پیدا کردن آن استفاده کن.</p>
      </div>
      <EquipmentBrowser
        initialCategories={categories?.items ?? []}
        initialResult={initialResult}
        initialError={initialError}
      />
      <details className="library-resources" id="resources">
        <summary>مفاهیم تکمیلی، سنسورها و پرسش‌های متداول</summary>
        <EducationLibrary initialFaq={faq} initialContent={content} initialError={!faq || !content ? "دریافت محتوا ممکن نشد." : ""} />
      </details>
    </section>
  );
}
