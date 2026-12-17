"use client";
import Link from "next/link";
import {useEffect,useRef,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type Admins={fixed:string[];dynamic:{id:number;added_by:number;added_at:string;fixed:boolean}[]};
export default function Administrators(){
 const [data,setData]=useState<Admins>();const [error,setError]=useState("");const [revision,setRevision]=useState(0);const [busy,setBusy]=useState(false);const alive=useRef(true);
 useEffect(()=>{const c=new AbortController();function clear(){alive.current=false;c.abort();setData(undefined);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<Admins>("/admin/administrators",{signal:c.signal}).then(r=>{if(!c.signal.aborted){setData(r);setError("")}}).catch(()=>{if(!c.signal.aborted)setError("فهرست ادمین‌ها در دسترس نیست.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[revision]);
 async function change(id:number,enabled:boolean){if(!Number.isSafeInteger(id)||id<1){setError("شناسه عددی معتبر وارد کنید.");return}if(!confirm(enabled?"این کاربر ادمین شود؟":"دسترسی ادمین حذف شود؟"))return;
 setBusy(true);setError("");try{await apiRequest("/admin/management",{method:"POST",body:JSON.stringify({action:"admin_role",user_id:id,expected:!enabled,enabled})});if(alive.current){setData(undefined);setRevision(x=>x+1)}}catch(e){if(alive.current)setError(e instanceof Error?e.message:"عملیات ثبت نشد.")}finally{setBusy(false)}}
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>مدیریت ادمین‌ها</h1><p>ادمین‌های تنظیم‌شده در محیط از این صفحه حذف نمی‌شوند. تغییرها برای درخواست‌های بعدی اعمال می‌شوند.</p>{error&&<p role="alert">{error}</p>}{!data&&!error&&<p>در حال دریافت…</p>}{data&&<><h2>ادمین‌های ثابت</h2><ul>{data.fixed.map(id=><li key={id}><bdi>{id}</bdi></li>)}</ul><h2>ادمین‌های افزوده‌شده</h2>{data.dynamic.length?<ul>{data.dynamic.map(row=><li key={row.id}><bdi>{row.id}</bdi> · افزوده‌شده توسط {row.added_by} · {row.added_at} {!row.fixed&&<button disabled={busy} onClick={()=>void change(row.id,false)}>حذف دسترسی</button>}</li>)}</ul>:<p>ادمین افزوده‌شده‌ای وجود ندارد.</p>}
 <form onSubmit={e=>{e.preventDefault();const form=e.currentTarget;const value=String(new FormData(form).get("id")||"");if(!/^\d+$/.test(value)){setError("شناسه عددی معتبر وارد کنید.");return}void change(Number(value),true)}}><label>شناسه عددی تلگرام<input name="id" type="text" inputMode="numeric" maxLength={18} required/></label><button disabled={busy}>افزودن ادمین</button></form></>}</section>;
}
