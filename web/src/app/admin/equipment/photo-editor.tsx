"use client";

import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { apiRequest } from "@/lib/api";

type Photo = { revision: string; image: string | null };
type Draft = Photo & { file: File; id: string };

export function PhotoEditor({device, busy, onBusy}: {
  device: string; busy: boolean; onBusy: (value: boolean) => void;
}) {
  const url = "/admin/equipment/photo?device=" + encodeURIComponent(device);
  const controller = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const [current, setCurrent] = useState<Photo>();
  const [draft, setDraft] = useState<Draft>();
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const c = new AbortController();
    controller.current = c;
    apiRequest<Photo>(url, {signal:c.signal}).then(photo => {
      if (!c.signal.aborted) setCurrent(photo);
    }).catch(e => {
      if (!c.signal.aborted) setError(e instanceof Error ? e.message : "دریافت تصویر ممکن نشد.");
    });
    return () => c.abort();
  }, [url, refresh]);

  function reset() {
    setDraft(undefined);
    setError("");
    setMessage("");
    if (input.current) input.current.value = "";
  }

  async function upload(file: File, confirmed?: Draft) {
    const signal = controller.current?.signal;
    if (!current || busy || !signal || signal.aborted) return;
    if (confirmed && !confirm("تصویر معرفی همین دستگاه در وب و ربات جایگزین شود؟")) return;
    if (!confirmed) setDraft(undefined);
    setMessage("");
    setError("");
    if (!["image/jpeg","image/png"].includes(file.type) || !file.size || file.size > 10 * 1024 * 1024) {
      setError("تصویر JPEG یا PNG تا ۱۰ مگابایت انتخاب کنید.");
      return;
    }
    const path = url + "&expected=" + current.revision;
    const init = {method:"POST", headers:{"Content-Type":file.type}, body:file, signal};
    onBusy(true);
    try {
      if (!confirmed) {
        const photo = await apiRequest<Photo>(path, init);
        if (!signal.aborted) setDraft({...photo, file, id:crypto.randomUUID().replaceAll("-","")});
      } else {
        await apiRequest(path + "&operation_id=" + confirmed.id + "&preview_hash=" + confirmed.revision, init);
        if (signal.aborted) return;
        reset();
        setCurrent(undefined);
        setRefresh(n => n + 1);
        setMessage("ثبت تصویر تأیید شد. ثبت گزارش توسط ربات تکمیل می‌شود.");
      }
    } catch (e) {
      if (!signal.aborted) setError(e instanceof Error ? e.message : "نتیجه مشخص نیست. تصویر را دوباره بارگذاری کنید.");
    } finally {
      if (!signal.aborted) onBusy(false);
    }
  }

  return <section aria-label="مدیریت تصویر">
    <h3>تصویر معرفی دستگاه</h3>
    <div className="shop-grid">
      {current?.image ? <Image unoptimized src={current.image} alt="تصویر فعلی" width={310} height={220}
        style={{objectFit:"contain",width:"100%"}}/> :
        <p>{current ? "تصویر قابل نمایش نیست." : !error && "دریافت تصویر…"}</p>}
      {draft?.image && <div><h4>پیش‌نمایش تصویر جدید</h4>
        <Image unoptimized src={draft.image} alt="تصویر آماده ثبت" width={310} height={220}
          style={{objectFit:"contain",width:"100%"}}/></div>}
    </div>
    <label>انتخاب تصویر جدید
      <input type="file" ref={input} accept="image/png,image/jpeg" disabled={busy || !current}
        onChange={e => {const file = e.target.files?.[0]; if (file) void upload(file); else reset();}}/>
    </label>
    <small>JPEG یا PNG تک‌فریم، حداکثر ۱۰ مگابایت و ۲۴ مگاپیکسل. ضلع بلند تا ۱۹۲۰ پیکسل تنظیم می‌شود.</small>
    {draft && <>
      <button disabled={busy || draft.revision === current?.revision}
        onClick={() => void upload(draft.file, draft)}>ثبت تصویر</button>{" "}
      <button disabled={busy} onClick={reset}>لغو تصویر</button>
      {draft.revision === current?.revision && <p>تصویر انتخابی با تصویر فعلی یکسان است.</p>}
    </>}
    {error && <><p role="alert">{error}</p><button disabled={busy} onClick={() => {
      reset(); setCurrent(undefined); setRefresh(n => n + 1);
    }}>بارگذاری دوباره تصویر</button></>}
    {message && <p role="status">{message}</p>}
  </section>;
}
