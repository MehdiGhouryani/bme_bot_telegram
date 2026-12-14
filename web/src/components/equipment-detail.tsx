"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useState } from "react";
import { apiRequest, type EquipmentDetail } from "@/lib/api";

const FIELD_LABELS: Record<string, string> = {
  definition: "معرفی دستگاه",
  types: "انواع",
  structure: "ساختار",
  operation: "نحوه عملکرد",
  related_technologies: "فناوری‌های مرتبط",
  advantages_disadvantages: "مزایا و معایب",
  safety: "نکات ایمنی",
};

export function EquipmentDetailView({ deviceId }: { deviceId: string }) {
  const [equipment, setEquipment] = useState<EquipmentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    void Promise.resolve()
      .then(() => {
        if (!active) return undefined;
        setLoading(true);
        setError("");
        return apiRequest<EquipmentDetail>(`/equipment/${encodeURIComponent(deviceId)}`);
      })
      .then((data) => { if (active && data) setEquipment(data); })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : "دریافت اطلاعات تجهیز ممکن نشد.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [deviceId]);

  if (loading) return <div className="detail-loading"><span className="loading-spinner" /> در حال دریافت مشخصات دستگاه...</div>;
  if (error || !equipment) {
    return (
      <div className="state-panel state-error">
        <h2>دسترسی به اطلاعات دستگاه ممکن نیست</h2>
        <p>{error || "این تجهیز در پایگاه داده پیدا نشد."}</p>
        <Link className="button button-outline button-small" href="/equipment">بازگشت به کتابخانه</Link>
      </div>
    );
  }

  const fields = Object.entries(equipment.fields).filter(([, value]) => typeof value === "string" && value.trim());
  return (
    <>
      <div className="breadcrumbs">
        <Link href="/">خانه</Link><span>/</span><Link href="/equipment">تجهیزات</Link><span>/</span><span>{equipment.label}</span>
      </div>
      <div className="detail-hero">
        <div className="detail-title">
          <span className="eyebrow">{equipment.category_path.join(" / ")}</span>
          <h1>{equipment.label}</h1>
          <p>شناسه مرجع: <bdi dir="ltr">{equipment.device_id}</bdi></p>
          <Link className="button button-primary" href={`/assistant?equipment_id=${encodeURIComponent(equipment.device_id)}`}>پرسش درباره این دستگاه <span aria-hidden="true">←</span></Link>
        </div>
        {equipment.image_url ? (
          <div className="detail-image">
            <Image src={equipment.image_url} alt={`تصویر ${equipment.label}`} width={720} height={520} unoptimized />
          </div>
        ) : (
          <div className="detail-image detail-image-empty"><span>✳</span><small>تصویری برای این دستگاه ثبت نشده است.</small></div>
        )}
      </div>
      <div className="detail-content">
        <div className="detail-section-heading"><span className="eyebrow">اطلاعات مرجع</span><h2>مشخصات و توضیحات</h2></div>
        {fields.length === 0 ? (
          <div className="state-panel"><p>هنوز توضیحی برای این دستگاه ثبت نشده است.</p></div>
        ) : (
          <div className="detail-fields">
            {fields.map(([key, value], index) => (
              <article className="detail-field" key={key}>
                <span className="field-index">{String(index + 1).padStart(2, "0")}</span>
                <div><h3>{FIELD_LABELS[key] || key.replaceAll("_", " ")}</h3><p>{value}</p></div>
              </article>
            ))}
          </div>
        )}
        <p className="medical-disclaimer">اطلاعات این صفحه صرفاً برای آموزش است. برای کاربری، سرویس و ایمنی دستگاه، دفترچه سازنده و دستورالعمل مرکز درمانی ملاک است.</p>
      </div>
    </>
  );
}
