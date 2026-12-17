"use client";

import Image from "next/image";
import { useRef, useState } from "react";

import { feedback } from "./device-library";

export function EquipmentImage({ src, label }: { src: string | null; label: string }) {
  const [failed, setFailed] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const [zoom, setZoom] = useState(1);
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
    <>
    <button type="button" className="detail-image" aria-label={"⛶ بزرگ‌نمایی تصویر " + label + " در نمای تمام‌صفحه"}
      onClick={() => { setZoom(1); dialog.current?.showModal(); feedback(); }}>
      <Image src={src} alt={`تصویر ${label}`} loading="eager" width={720} height={520} unoptimized onError={() => setFailed(true)} />
      <span className="expand-image" aria-hidden="true">⛶ بزرگ‌نمایی</span>
    </button>
    <dialog ref={dialog} className="image-viewer" aria-label={label}>
      <div className="viewer-actions">
        <button type="button" onClick={() => dialog.current?.close()}>بستن</button>
        <button type="button" aria-label="بزرگ‌تر" disabled={zoom >= 4} onClick={() => setZoom(zoom + .5)}>＋</button>
        <button type="button" aria-label="اندازه اصلی" onClick={() => setZoom(1)}>{(zoom * 100).toLocaleString("fa-IR")}٪</button>
        <button type="button" aria-label="کوچک‌تر" disabled={zoom <= 1} onClick={() => setZoom(zoom - .5)}>−</button>
      </div>
      <div className="zoom-scroll" tabIndex={0} role="region" aria-label="تصویر قابل پیمایش">
        <Image src={src} alt={label} width={1200} height={900} unoptimized
          style={{width: zoom * 100 + "%", height: zoom * 100 + "%"}}/>
      </div>
    </dialog>
    </>
  );
}
