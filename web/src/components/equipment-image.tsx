"use client";

import Image from "next/image";
import { useState } from "react";

export function EquipmentImage({ src, label }: { src: string | null; label: string }) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return (
      <div className="detail-image detail-image-empty" role="status">
        <span aria-hidden="true">✳</span>
        <small>{failed ? "بارگذاری تصویر ممکن نشد." : "تصویری برای این دستگاه ثبت نشده است."}</small>
        {failed && <button type="button" className="button button-outline" onClick={() => setFailed(false)}>تلاش دوباره</button>}
      </div>
    );
  }
  return (
    <div className="detail-image">
      <Image src={src} alt={`تصویر ${label}`} loading="eager" width={720} height={520} unoptimized onError={() => setFailed(true)} />
    </div>
  );
}
