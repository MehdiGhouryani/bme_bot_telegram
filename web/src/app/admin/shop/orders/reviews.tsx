"use client";

import {useEffect, useState} from "react";
import {apiRequest} from "@/lib/api";

type Notice = {outbox_id:number; code:string; attempts:number; recorded:number|null};
const endpoint = "/admin/shop/reviews";

export default function Reviews({open, changed}: {
  open:(code:string)=>void;
  changed:()=>void;
}) {
  const [items,setItems] = useState<Notice[]>();
  const [revision,setRevision] = useState(0);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    function clear(){controller.abort(); setItems(undefined); setError("نشست تغییر کرد.")}
    window.addEventListener("studentsbme:session-expired",clear);
    window.addEventListener("studentsbme:auth-changed",clear);
    apiRequest<{items:Notice[]}>(endpoint,{signal:controller.signal})
      .then(data=>{if(!controller.signal.aborted){setItems(data.items);setError("")}})
      .catch(()=>{if(!controller.signal.aborted)setError("صف اعلان بارگذاری نشد.")});
    return ()=>{
      controller.abort();
      window.removeEventListener("studentsbme:session-expired",clear);
      window.removeEventListener("studentsbme:auth-changed",clear);
    };
  },[revision]);

  async function decide(item:Notice){
    const retry = item.recorded===null;
    if(!confirm(retry?"اعلان بدون رسید دوباره در صف آزمایشی قرار بگیرد؟":"رسید آزمایشی بدون ارسال دوباره تأیید شود؟"))return;
    setBusy(true);
    try {
      await apiRequest(endpoint+"/"+item.outbox_id+"/"+item.attempts+"/"+(retry?"retry":"confirm"),{method:"POST"});
      setItems(undefined);
      setRevision(n=>n+1);
      changed();
    } catch {setError("تصمیم ثبت نشد. نشست مدیر اصلی و وضعیت صف را بررسی کنید.")}
    finally {setBusy(false)}
  }

  return <section aria-label="بررسی اعلان‌ها">
    <h2>اعلان‌های نیازمند بررسی</h2>
    <button disabled={busy} onClick={()=>{setRevision(n=>n+1);changed()}}>به‌روزرسانی اعلان‌ها</button>
    {error && <p role="alert">{error}</p>}
    {items?.length===0 && <p role="status">اعلانی برای بررسی نیست.</p>}
    {!!items?.length && <><p>تا ۲۵ مورد قدیمی‌تر نمایش داده می‌شود. هیچ پیام واقعی ارسال نمی‌شود.</p>
      <ul>{items.map(item=><li key={item.outbox_id}>
        <button onClick={()=>open(item.code)}>{item.code}</button>
        <p>اعلان {item.outbox_id} · تلاش {item.attempts} · {item.recorded===null?"بدون رسید":"رسید آزمایشی ثبت شده"}</p>
        <button disabled={busy} onClick={()=>void decide(item)}>
          {item.recorded===null?"تلاش مجدد آزمایشی":"تأیید رسید آزمایشی"}
        </button>
      </li>)}</ul></>}
  </section>;
}
