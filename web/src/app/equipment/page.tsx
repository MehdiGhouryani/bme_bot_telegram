import type { Metadata } from "next";
import { EquipmentBrowser } from "@/components/equipment-browser";

export const metadata: Metadata = {
  title: "کتابخانه تجهیزات پزشکی",
  description: "جست‌وجو و مرور دسته‌بندی‌ها و مشخصات تجهیزات پزشکی.",
};

export default function EquipmentPage() {
  return (
    <section className="page-section container">
      <div className="page-heading">
        <span className="eyebrow">کتابخانه مرجع</span>
        <h1>تجهیزات پزشکی</h1>
        <p>دستگاه موردنظر را جست‌وجو کن یا از دسته‌بندی‌ها برای پیدا کردن آن استفاده کن.</p>
      </div>
      <EquipmentBrowser />
    </section>
  );
}
