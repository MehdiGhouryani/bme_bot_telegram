"use client";

import Image from "next/image";
import Link from "next/link";
import {useCallback, useEffect, useRef, useState} from "react";
import {apiRequest,ApiError} from "@/lib/api";
import "../shop/shop.css";

const endpoint="/admin/broadcasts";
type Job={id:string;total:number;state:string;revision:number;created:number;counts:Record<string,number>};
type Feed={enabled:boolean;jobs:Job[]};
type Preview={job:string;total:number;caption:string;image:string|null};
const labels:Record<string,string>={
  draft:"پیش‌نویس",running:"در حال ارسال",paused:"متوقف",done:"پایان‌یافته",cancelled:"لغوشده",
  pending:"در صف",sent:"موفق",failed:"ناموفق",unknown:"نتیجه نامشخص",sending:"در حال ارسال",skipped:"رد شده"
};
const fa=(n:number)=>n.toLocaleString("fa-IR");

async function imageData(file:File){
  if(!["image/jpeg","image/png"].includes(file.type)||file.size>2*1024*1024)
    throw new Error("تصویر JPEG یا PNG تا ۲ مگابایت انتخاب کنید.");
  return new Promise<string>((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(new Error("خواندن فایل ممکن نشد."));
    reader.onload=()=>resolve(String(reader.result).split(",")[1]);
    reader.readAsDataURL(file);
  });
}

export default function Broadcasts(){
  const [feed,setFeed]=useState<Feed>();
  const [preview,setPreview]=useState<Preview>();
  const [caption,setCaption]=useState("");
  const [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false);
  const file=useRef<HTMLInputElement>(null);
  const alive=useRef(true);
  const locked=useRef(false);
  const seq=useRef(0);
  const clear=useCallback(()=>{
    alive.current=false;
    setPreview(undefined);setCaption("");setFeed(undefined);setStatus("ورود با حساب مدیر اصلی لازم است.");
  },[]);
  const refresh=useCallback(async()=>{
    const current=++seq.current;
    try{
      const result=await apiRequest<Feed>(endpoint,{signal:AbortSignal.timeout(12000)});
      if(alive.current&&current===seq.current)setFeed(result);
    }catch(error){
      if(!alive.current||current!==seq.current)return;
      if(error instanceof ApiError&&[401,403].includes(error.status))clear();
      else setStatus("فهرست به‌روز نشد. وضعیت ارسال را دوباره بررسی کنید.");
    }
  },[clear]);
  useEffect(()=>{
    alive.current=true;
    void Promise.resolve().then(refresh);
    const interval=window.setInterval(()=>{if(alive.current&&!locked.current)void refresh()},15000);
    const events=["studentsbme:session-expired","studentsbme:auth-changed"];
    events.forEach(e=>window.addEventListener(e,clear));
    return ()=>{alive.current=false;window.clearInterval(interval);events.forEach(e=>window.removeEventListener(e,clear))};
  },[refresh,clear]);

  async function run(action:string,row?:Job){
    if(locked.current||!alive.current)return;
    if(action==="confirm"&&(!preview||!confirm("ارسال به "+fa(preview.total)+" مخاطب خصوصی آغاز شود؟")))return;
    if(action==="cancel"&&!confirm("پیام‌های ارسال‌شده برنمی‌گردند. بقیه صف لغو شود؟"))return;
    if(action==="resume"&&!confirm("ارسال به مخاطبان باقی‌مانده ادامه یابد؟"))return;
    locked.current=true;setBusy(true);setStatus("");
    try{
      const upload=file.current?.files?.[0];
      const body=action==="preview"?
        {action,job:crypto.randomUUID().replaceAll("-",""),photo:upload?await imageData(upload):null,caption}:
        {action,job:row?.id??preview?.job,revision:row?.revision??0,count:row?.total??preview?.total};
      if(!alive.current)return;
      const result=await apiRequest<Preview>(endpoint,{method:"POST",body:JSON.stringify(body),signal:AbortSignal.timeout(30000)});
      if(!alive.current)return;
      if(action==="preview")setPreview(result);
      else{
        if(action==="confirm"||row?.id===preview?.job){
          setPreview(undefined);setCaption("");if(file.current)file.current.value="";
        }
        setStatus("تغییر صف ثبت شد.");
      }
    }catch(error){
      if(alive.current)setStatus((error instanceof Error?error.message:"نتیجه نامشخص است.")+" وضعیت صف را بررسی کنید.");
    }finally{
      if(alive.current)await refresh();
      locked.current=false;setBusy(false);
    }
  }
  return <section className="container shop">
    <Link href="/admin">بازگشت به مدیریت</Link>
    <h1>ارسال همگانی</h1>
    <p role="status">{status||(!feed?"در حال دریافت…":"")}</p>
    {feed&&!feed.enabled&&<p>ارسال وب روی این سرور فعال نیست.</p>}
    {feed?.enabled&&<>
      <p>فقط کاربران غیرمسدود با گفت‌وگوی خصوصی در فهرست قرار می‌گیرند. برای تغییر صف، ورود مدیر اصلی باید در ۱۵ دقیقه اخیر باشد.</p>
      <fieldset disabled={busy}>
        <label>متن یا توضیح تصویر<textarea rows={5} maxLength={1024} value={caption}
          onChange={e=>{setCaption(e.target.value);setPreview(undefined)}}/></label>
        <label>تصویر اختیاری تا ۲ مگابایت<input type="file" accept="image/png,image/jpeg" ref={file}
          onChange={()=>setPreview(undefined)}/></label>
        <button onClick={()=>void run("preview")}>ساخت پیش‌نمایش</button>
        {preview&&<article>
          <h2>پیش‌نمایش برای {fa(preview.total)} مخاطب</h2>
          {preview.image&&<Image alt="تصویر پیام" src={preview.image} unoptimized width={360} height={240}
            style={{maxWidth:"100%",height:"auto"}}/>}
          <p style={{whiteSpace:"pre-wrap"}}>{preview.caption}</p>
          <button onClick={()=>void run("confirm")}>تأیید و شروع ارسال</button>
        </article>}
        <h2>آخرین ارسال‌ها</h2>
        <button onClick={()=>void refresh()}>دریافت دوباره وضعیت</button>
        {feed.jobs.map(row=><article key={row.id}>
          <h3>{labels[row.state]} · {fa(row.total)} مخاطب</h3>
          <p>{new Date(row.created*1000).toLocaleString("fa-IR")}</p>
          {Object.entries(row.counts).map(([key,n])=><p key={key}>{labels[key]} · {fa(n)}</p>)}
          {row.state==="running"&&<button onClick={()=>void run("pause",row)}>توقف موقت</button>}
          {row.state==="paused"&&<button onClick={()=>void run("resume",row)}>ادامه ارسال</button>}
          {["running","paused","draft"].includes(row.state)&&<button onClick={()=>void run("cancel",row)}>لغو</button>}
        </article>)}
      </fieldset>
      <p>پیام در حال ارسال ممکن است بعد از توقف تحویل شود. موارد با نتیجه نامشخص خودکار تکرار نمی‌شوند.</p>
    </>}
  </section>
}
