import { catalogSuffix, readFilters, type SearchParams } from "@/lib/catalog-filters";
import type { Metadata } from "next";
import { EducationLibrary } from "@/components/education-library";
import { EquipmentBrowser } from "@/components/equipment-browser";
import { getEquipmentCategories, getInitialEquipmentPage, getFaqContent, getEducationContent } from "@/lib/server-api";

export const metadata: Metadata = {
  title: "کتابخانه تجهیزات پزشکی",
  description: "جست‌وجو و مرور دسته‌بندی‌ها و مشخصات تجهیزات پزشکی.",
};

export default async function EquipmentPage({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const filters = readFilters(await searchParams);
  const [categories, initialResult, faq, content] = await Promise.all([
    getEquipmentCategories(),
    getInitialEquipmentPage(catalogSuffix(filters, true)),
    getFaqContent(),
    getEducationContent(),
  ]);
  const initialError = !categories || !initialResult
    ? "دریافت اطلاعات کتابخانه از سرور ممکن نشد. دوباره تلاش کن."
    : "";

  return (
    <section className="page-section container equipment-page">
      <div className="page-heading">
        <h1>کتابخانه تجهیزات پزشکی</h1>
        <p>جست‌وجو و شناخت تجهیزات پزشکی بر اساس نام یا دسته‌بندی.</p>
      </div>
      <EquipmentBrowser
        key={catalogSuffix(filters)}
        filters={filters}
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
