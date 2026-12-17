import { EquipmentImage } from "./equipment-image";
import Link from "next/link";
import { DeviceCard, LibraryBar } from "./device-library";
import { equipmentVisuals } from "@/lib/equipment-visuals";
import { getInitialEquipmentPage } from "@/lib/server-api";
import { Suspense } from "react";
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

async function Related({device, suffix}: {device: EquipmentDetail; suffix:string}) {
  const page = await getInitialEquipmentPage("?page_size=100");
  const others = page?.items.filter(d => d.id !== device.device_id) ?? [];
  const siblings = others.filter(d => d.category_id === device.category_id);
  const family = device.category_path.at(-2);
  const group = siblings.length ? siblings : others.filter(d => family && d.category_path.at(-2) === family);
  if (!group.length) return null;
  return <section className="equipment-page more-devices">
    <h2>تجهیزات مرتبط</h2>
    <div className="equipment-grid">
      {group.slice(0, 3).map(item => <DeviceCard item={item} key={item.id} suffix={suffix}/>)}
    </div>
  </section>;
}

export function EquipmentDetailView({ equipment, backHref }: { equipment: EquipmentDetail; backHref: string }) {
  const order = Object.keys(FIELD_LABELS);
  const rank = (key: string) => order.includes(key) ? order.indexOf(key) : order.length;
  const fields = Object.entries(equipment.fields).sort(([a],[b]) => rank(a) - rank(b)).filter(
    ([, value]) => typeof value === "string" && value.trim(),
  );

  return (
    <>
      <div className="breadcrumbs" id="device-top">
        <Link href="/">خانه</Link><span>/</span><Link href={backHref}>تجهیزات</Link><span>/</span><span>{equipment.label}</span>
      </div>
      <div className="detail-hero">
        <div className="detail-title">
          <span className="eyebrow">{equipment.category_path.join(" / ")}</span>
          <h1>{equipment.label}</h1>
          <p><bdi dir="ltr">{equipmentVisuals[equipment.device_id]?.english ?? equipment.device_id}</bdi></p>
          <Link className="button button-primary" href={`/assistant?equipment_id=${encodeURIComponent(equipment.device_id)}`}>پرسش درباره این دستگاه <span aria-hidden="true">←</span></Link>
        </div>
        <EquipmentImage key={equipment.device_id} src={equipment.image_url} label={equipment.label} />
      </div>
      <LibraryBar backHref={backHref} device={{id:equipment.device_id, label:equipment.label}}/>
      <div className="detail-content">
        <div className="detail-section-heading"><span className="eyebrow">اطلاعات مرجع</span><h2>مشخصات و توضیحات</h2></div>
        {fields.length === 0 ? (
          <div className="state-panel"><p>هنوز توضیحی برای این دستگاه ثبت نشده است.</p></div>
        ) : (
          <>
            {fields.length > 1 && (
              <nav aria-label="دسترسی سریع به بخش‌های دستگاه" className="reading-index">
                {fields.map(([key], index) => (
                  <a key={key} className="button button-outline button-small" href={`#field-${index}`}>
                    {FIELD_LABELS[key] || key.replaceAll("_", " ")}
                  </a>
                ))}
              </nav>
            )}
            <div className="detail-fields">
              {fields.map(([key, value], index) => (
                <article id={`field-${index}`} tabIndex={-1} style={{scrollMarginTop:"7rem"}} className="detail-field" data-topic={key} key={key}>
                  <span className="field-index">{String(index + 1).padStart(2, "0")}</span>
                  <div><h3>{FIELD_LABELS[key] || key.replaceAll("_", " ")}</h3><p>{value}</p></div>
                </article>
              ))}
            </div>
          </>
        )}
        <p className="medical-disclaimer">اطلاعات این صفحه صرفاً برای آموزش است. برای کاربری، سرویس و ایمنی دستگاه، دفترچه سازنده و دستورالعمل مرکز درمانی ملاک است.</p>
      </div>
      <Suspense fallback={null}><Related device={equipment} suffix={backHref.slice("/equipment".length)}/></Suspense>
    </>
  );
}
