"use client";

import Link from "next/link";
import {useEffect, useState} from "react";
import {apiRequest} from "@/lib/api";
import {getWebSession} from "@/lib/telegram-session";

export default function Administration(){
  const [access,setAccess]=useState<{owner:boolean}>();
  const [message,setMessage]=useState("بررسی دسترسی…");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    function clear(){
      controller.abort();
      setAccess(undefined);
      setMessage("برای ادامه دوباره وارد شوید.");
    }
    const events=["studentsbme:session-expired","studentsbme:auth-changed"];
    events.forEach(event=>window.addEventListener(event,clear));
    getWebSession().then(()=>apiRequest<{owner:boolean}>("/admin/access",{signal:controller.signal}))
      .then(result=>{
        if(!controller.signal.aborted){setAccess(result);setMessage("");}
      }).catch(()=>{if(!controller.signal.aborted)setMessage("ورود با حساب مدیر لازم است.");});
    return ()=>{
      controller.abort();
      events.forEach(event=>window.removeEventListener(event,clear));
    };
  },[]);
  async function backup(){
    if(!confirm("نسخه پشتیبان تجهیزات روی سرور ساخته شود؟"))return;
    setBusy(true);
    setMessage("در حال تهیه نسخه پشتیبان…");
    try{
      await apiRequest("/admin/backups/equipment",{method:"POST"});
      setMessage("نسخه پشتیبان روی سرور ذخیره شد.");
    }catch{setMessage("نتیجه تأیید نشد. پیش از تلاش مجدد وضعیت سرور را بررسی کنید.");}
    finally{setBusy(false);}
  }
  return <section className="container" style={{paddingBlock:32,maxWidth:760}}>
    <h1>پنل مدیریت</h1>
    {access&&<>
      <p>{access.owner?"مدیر اصلی":"مدیر"} · حساب تأییدشده تلگرام</p>
      <nav aria-label="ابزارهای مدیریت" style={{display:"grid",gap:16,marginBlock:24}}>
        <Link className="button button-primary" href="/admin/shop">مدیریت فروشگاه</Link>
        <Link className="button button-outline" href="/admin/shop/orders">میز سفارش‌ها</Link>
        {access.owner&&<a className="button button-outline" href="/admin/registry">مدیریت مدل‌های هوش مصنوعی</a>}
        <button className="button button-outline" disabled={busy} onClick={backup}>پشتیبان‌گیری از تجهیزات</button>
      </nav>
    </>}
    <p role="status">{message}</p>
  </section>;
}
