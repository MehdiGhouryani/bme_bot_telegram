"use client";
import Link from "next/link";
import {useEffect,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type Limit={feature:string;daily:number;cooldown:number;unit:string};
const labels:Record<string,string>={ai:"دستیار",ocr:"تصویر",stt:"صوت",quiz:"آزمون",jozve:"جزوه"};
export default function Limits(){
 const [rows,setRows]=useState<Limit[]>();const [error,setError]=useState("");const [revision,setRevision]=useState(0);const [busy,setBusy]=useState(false);
 useEffect(()=>{const c=new AbortController();function clear(){c.abort();setRows(undefined);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<Limit[]>("/admin/limits",{signal:c.signal}).then(r=>{if(!c.signal.aborted)setRows(r)}).catch(()=>{if(!c.signal.aborted)setError("دریافت محدودیت‌ها ناموفق بود.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[revision]);
 async function save(row:Limit,form:FormData){const daily=Number(form.get("daily")),cooldown=Number(form.get("cooldown"));if(!confirm("محدودیت سراسری تغییر کند؟"))return;
 setBusy(true);setError("");try{await apiRequest("/admin/management",{method:"POST",body:JSON.stringify({action:"limit",feature:row.feature,daily,cooldown,expected_daily:row.daily,expected_cooldown:row.cooldown})});setRows(undefined);setRevision(x=>x+1)}catch(e){setError(e instanceof Error?e.message:"ثبت ناموفق بود.")}finally{setBusy(false)}}
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>محدودیت‌ها</h1><p>مقادیر در ربات و وب مشترک هستند. تغییر فقط با نشست تازه مدیر اصلی مجاز است.</p>{error&&<p role="alert">{error}</p>}{!rows&&!error&&<p>در حال دریافت…</p>}
 {rows?.map(row=><form key={row.feature} onSubmit={e=>{e.preventDefault();void save(row,new FormData(e.currentTarget))}}><article><h2>{labels[row.feature]||row.feature}</h2><label>سقف روزانه ({row.unit==="seconds"?"ثانیه":"تعداد"})<input name="daily" type="number" min="0" max="1000000" defaultValue={row.daily} required/></label><label>فاصله درخواست (ثانیه)<input name="cooldown" type="number" min="0" max="86400" defaultValue={row.cooldown} required/></label><button disabled={busy}>ثبت تغییر</button></article></form>)}</section>;
}
