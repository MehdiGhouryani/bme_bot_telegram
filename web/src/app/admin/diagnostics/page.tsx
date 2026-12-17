"use client";
import Link from "next/link";
import {useEffect,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type Report={days:number;usage:{feature:string;requests:number;input_tokens:number;output_tokens:number;usage_missing:number;truncated:number}[];errors:{groups:number;occurrences:number;recent:{fingerprint:string;count:number;first_seen:string;last_seen:string}[]}};
export default function Diagnostics(){
 const [days,setDays]=useState(7);const [report,setReport]=useState<Report>();const [error,setError]=useState("");
 useEffect(()=>{const c=new AbortController();function clear(){c.abort();setReport(undefined);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<Report>(`/admin/diagnostics?days=${days}`,{signal:c.signal}).then(r=>{if(!c.signal.aborted){setReport(r);setError("")}}).catch(()=>{if(!c.signal.aborted)setError("گزارش برای مدیر اصلی در دسترس نیست یا دیتابیس آماده نیست.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[days]);
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>گزارش مصرف و خطا</h1><label>بازه گزارش مصرف<select value={days} onChange={e=>{setReport(undefined);setDays(Number(e.target.value))}}><option value={7}>۷ روز</option><option value={30}>۳۰ روز</option><option value={90}>۹۰ روز</option></select></label>
 {error&&<p role="alert">{error}</p>}{!report&&!error&&<p>در حال دریافت…</p>}{report&&<><article><h2>مصرف ثبت‌شده مدل‌ها</h2><p>توکن‌ها بر اساس گزارش ارائه‌دهنده هستند و برای برخی درخواست‌ها ممکن است ثبت نشده باشند.</p>{!report.usage.length?<p>داده‌ای در این بازه ثبت نشده است.</p>:<ul>{report.usage.map(item=><li key={item.feature}>{item.feature} · درخواست {item.requests} · ورودی {item.input_tokens} · خروجی {item.output_tokens} · مصرف نامشخص {item.usage_missing} · پاسخ ناقص {item.truncated}</li>)}</ul>}</article>
 <article><h2>خطاهای ثبت‌شده</h2><p>گروه‌های خطا {report.errors.groups} · تعداد وقوع {report.errors.occurrences}</p><p>۲۵ خطای اخیر بدون متن خطا و اطلاعات خصوصی نمایش داده می‌شوند.</p>{!report.errors.recent.length?<p>خطایی ثبت نشده است.</p>:<ul>{report.errors.recent.map(item=><li key={item.fingerprint}><bdi>{item.fingerprint}</bdi> · {item.count} بار · آخرین رخداد {item.last_seen}</li>)}</ul>}</article></>}</section>;
}
