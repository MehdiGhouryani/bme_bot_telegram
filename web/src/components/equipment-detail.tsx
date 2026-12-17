import { EquipmentImage } from "./equipment-image";
import Link from "next/link";
import type { EquipmentDetail } from "@/lib/api";

const FIELD_LABELS: Record<string, string> = {
  definition: "معرفی دستگاه",
  types: "انواع",
  structure: "ساختار",
  operation: "نحوه عملکرد",
  related_technologies: "فناوری‌های مرتبط",
  advantages_disadvantages: "مزایا و معایب",
  safety: "نکات ایمنی",
};

export function EquipmentDetailView({ equipment, backHref }: { equipment: EquipmentDetail; backHref: string }) {
  const fields = Object.entries(equipment.fields).filter(
    ([, value]) => typeof value === "string" && value.trim(),
  );

  return (
    <>
      <div className="breadcrumbs">
        <Link href="/">خانه</Link><span>/</span><Link href={backHref}>تجهیزات</Link><span>/</span><span>{equipment.label}</span>
      </div>
      <div className="detail-hero">
        <div className="detail-title">
          <span className="eyebrow">{equipment.category_path.join(" / ")}</span>
          <h1>{equipment.label}</h1>
          <p>شناسه مرجع: <bdi dir="ltr">{equipment.device_id}</bdi></p>
          <Link className="button button-primary" href={`/assistant?equipment_id=${encodeURIComponent(equipment.device_id)}`}>پرسش درباره این دستگاه <span aria-hidden="true">←</span></Link>
        </div>
        <EquipmentImage key={equipment.device_id} src={equipment.image_url} label={equipment.label} />
      </div>
      <div className="detail-content">
        <div className="detail-section-heading"><span className="eyebrow">اطلاعات مرجع</span><h2>مشخصات و توضیحات</h2></div>
        {fields.length === 0 ? (
          <div className="state-panel"><p>هنوز توضیحی برای این دستگاه ثبت نشده است.</p></div>
        ) : (
          <>
            {fields.length > 1 && (
              <nav aria-label="دسترسی سریع به بخش‌های دستگاه" style={{display:"flex", flexWrap:"wrap", gap:8, marginBlock:16}}>
                {fields.map(([key], index) => (
                  <a key={key} className="button button-outline button-small" href={`#field-${index}`}>
                    {FIELD_LABELS[key] || key.replaceAll("_", " ")}
                  </a>
                ))}
              </nav>
            )}
            <div className="detail-fields">
              {fields.map(([key, value], index) => (
                <article id={`field-${index}`} tabIndex={-1} style={{scrollMarginTop:"7rem"}} className="detail-field" key={key}>
                  <span className="field-index">{String(index + 1).padStart(2, "0")}</span>
                  <div><h3>{FIELD_LABELS[key] || key.replaceAll("_", " ")}</h3><p>{value}</p></div>
                </article>
              ))}
            </div>
          </>
        )}
        <p className="medical-disclaimer">اطلاعات این صفحه صرفاً برای آموزش است. برای کاربری، سرویس و ایمنی دستگاه، دفترچه سازنده و دستورالعمل مرکز درمانی ملاک است.</p>
      </div>
    </>
  );
}
