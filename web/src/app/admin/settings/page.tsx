"use client";
import Link from "next/link";
import {useEffect,useRef,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";
export default function Settings(){
 const alive=useRef(true);
 const [enabled,setEnabled]=useState<boolean>();const [error,setError]=useState("");const [busy,setBusy]=useState(false);
 useEffect(()=>{const c=new AbortController();function clear(){alive.current=false;c.abort();setEnabled(undefined);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<{enabled:boolean}>("/admin/settings/welcome",{signal:c.signal}).then(r=>{if(!c.signal.aborted)setEnabled(r.enabled)}).catch(()=>{if(!c.signal.aborted)setError("تنظیمات برای مدیر اصلی در دسترس نیست.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[]);
 async function toggle(){if(enabled===undefined||!confirm("وضعیت خوشامدگویی تغییر کند؟"))return;setBusy(true);setError("");try{await apiRequest("/admin/management",{method:"POST",body:JSON.stringify({action:"welcome",enabled:!enabled,expected:enabled})});if(alive.current)setEnabled(!enabled)}catch(e){setError(e instanceof Error?e.message:"ثبت ناموفق بود.")}finally{setBusy(false)}}
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>تنظیمات</h1>{error&&<p role="alert">{error}</p>}{enabled===undefined&&!error&&<p>در حال دریافت…</p>}{enabled!==undefined&&<article><h2>خوشامدگویی اعضای گروه</h2><p>وضعیت فعلی {enabled?"فعال":"غیرفعال"}</p><button disabled={busy} onClick={()=>void toggle()}>{enabled?"غیرفعال کردن":"فعال کردن"}</button></article>}</section>;
}
