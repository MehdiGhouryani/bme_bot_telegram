import type { Metadata } from "next";
import { EquipmentBrowser } from "@/components/equipment-browser";
import { getEquipmentCategories, getInitialEquipmentPage } from "@/lib/server-api";

export const metadata: Metadata = {
  title: "کتابخانه تجهیزات پزشکی",
  description: "جست‌وجو و مرور دسته‌بندی‌ها و مشخصات تجهیزات پزشکی.",
};

export default async function EquipmentPage() {
  const [categories, initialResult] = await Promise.all([
    getEquipmentCategories(),
    getInitialEquipmentPage(),
  ]);
  const initialError = !categories || !initialResult
    ? "دریافت اطلاعات کتابخانه از سرور ممکن نشد. دوباره تلاش کن."
    : "";

  return (
    <section className="page-section container">
      <div className="page-heading">
        <span className="eyebrow">کتابخانه مرجع</span>
        <h1>تجهیزات پزشکی</h1>
        <p>دستگاه موردنظر را جست‌وجو کن یا از دسته‌بندی‌ها برای پیدا کردن آن استفاده کن.</p>
      </div>
      <EquipmentBrowser
        initialCategories={categories?.items ?? []}
        initialResult={initialResult}
        initialError={initialError}
      />
    </section>
  );
}
