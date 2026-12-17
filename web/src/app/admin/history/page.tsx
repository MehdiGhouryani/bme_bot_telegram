"use client";
import Link from "next/link";
import {useEffect,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type History={items:{actor:number;action:string;target:string;time:string}[];has_more:boolean};
const labels:Record<string,string>={ban_user:"مسدودسازی",unban_user:"رفع مسدودی",update_feature_limit:"تغییر محدودیت",reset_user_usage:"ریست مصرف",set_welcome_text:"تغییر متن خوشامدگویی (طول قبلی و جدید)",set_welcome_enabled:"تنظیم خوشامدگویی",admin_added:"افزودن ادمین",admin_removed:"حذف ادمین"};
export default function HistoryPage(){
 const [page,setPage]=useState(0);const [data,setData]=useState<History>();const [error,setError]=useState("");
 useEffect(()=>{const c=new AbortController();function clear(){c.abort();setData(undefined);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<History>(`/admin/management/history?page=${page}`,{signal:c.signal}).then(r=>{if(!c.signal.aborted)setData(r)}).catch(()=>{if(!c.signal.aborted)setError("تاریخچه فقط برای مدیر اصلی در دسترس است.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[page]);
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>تاریخچه اقدامات کاربران و محدودیت‌ها</h1>{error&&<p role="alert">{error}</p>}{!data&&!error&&<p>در حال دریافت…</p>}{data&&<>{!data.items.length?<p>اقدامی ثبت نشده است.</p>:<ul>{data.items.map((row,i)=><li key={i}><strong>{labels[row.action]||row.action}</strong> · مدیر {row.actor} · <bdi>{row.target}</bdi> · {row.time}</li>)}</ul>}<nav aria-label="صفحه‌بندی تاریخچه"><button disabled={!page} onClick={()=>{setData(undefined);setPage(x=>x-1)}}>قبلی</button> <span>صفحه {page+1}</span> <button disabled={!data.has_more} onClick={()=>{setData(undefined);setPage(x=>x+1)}}>بعدی</button></nav></>}</section>;
}
