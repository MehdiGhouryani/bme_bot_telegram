"use client";

import Link from "next/link";
import {useEffect, useState} from "react";
import {apiRequest} from "@/lib/api";
import {getWebSession} from "@/lib/telegram-session";

import {Operations} from "./operations";
import styles from "./dashboard.module.css";

const names:Record<string,string>={ai:"دستیار هوشمند",ocr:"استخراج متن",stt:"تبدیل گفتار",quiz:"آزمون",jozve:"جزوه"};
const number=(n:number)=>n.toLocaleString("fa-IR");
type Overview={users:number;banned:number;days:number;usage:{feature:string;count:number}[]};

export default function Administration(){
  const [access,setAccess]=useState<{owner:boolean}>();
  const [days,setDays]=useState(7);
  const [overview,setOverview]=useState<Overview>();
  const [message,setMessage]=useState("بررسی دسترسی…");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    function clear(){
      controller.abort();
      setAccess(undefined);
      setOverview(undefined);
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
  useEffect(()=>{
    if(!access)return;
    const c=new AbortController();
    apiRequest<Overview>("/admin/overview?days="+days,{signal:c.signal})
      .then(data=>{if(!c.signal.aborted)setOverview(data)})
      .catch(()=>{if(!c.signal.aborted)setMessage("دریافت آمار ممکن نشد.")});
    return ()=>c.abort();
  },[days,access]);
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
  return <section className="container" style={{paddingBlock:32,maxWidth:980}}>
    <h1>پنل مدیریت</h1>
    {access&&<>
      <p>{access.owner?"مدیر اصلی":"مدیر"} · حساب تأییدشده تلگرام</p>
      <section className={styles.summary} aria-label="خلاصه مدیریت">
        <div className={styles.row}><h2>فعالیت کاربران</h2>
          <div className={styles.period}>{[1,7,30,90].map(n=>
            <button key={n} aria-pressed={days===n} onClick={()=>{
              if(days!==n){setOverview(undefined);setMessage("");setDays(n)}
            }}>{number(n)} روز</button>)}</div>
        </div>
        {overview?<><p>کل کاربران {number(overview.users)} · مسدود {number(overview.banned)}</p>
          {overview.usage.length===0?<p>در این بازه فعالیتی ثبت نشده است.</p>:overview.usage.map(item=>
            <div className={styles.stat} key={item.feature}>
              <span>{names[item.feature]??item.feature}</span>
              <meter aria-label={names[item.feature]??item.feature} min={0} max={Math.max(1,...overview.usage.map(v=>v.count))} value={item.count}/>
              <strong>{number(item.count)}</strong>
            </div>)}</>:!message&&<p role="status">دریافت آمار…</p>}
      </section>
      {access.owner&&<Operations/>}
      <nav aria-label="ابزارهای مدیریت" className={styles.tools}>
        <Link className="button button-outline" href="/admin/equipment">مدیریت تجهیزات</Link>
        <Link className="button button-outline" href="/admin/limits">محدودیت‌ها</Link>
        <Link className="button button-outline" href="/admin/users">کاربران و مصرف</Link>
        <Link className="button button-primary" href="/admin/shop">مدیریت فروشگاه آزمایشی</Link>
        <Link className="button button-outline" href="/admin/shop/orders">میز سفارش‌های آزمایشی</Link>
        {access.owner&&<Link className="button button-outline" href="/admin/administrators">مدیریت ادمین‌ها</Link>}
        {access.owner&&<Link className="button button-outline" href="/admin/settings">تنظیمات خوشامدگویی</Link>}
        {access.owner&&<Link className="button button-outline" href="/admin/diagnostics">گزارش مصرف و خطا</Link>}
        {access.owner&&<Link className="button button-outline" href="/admin/broadcasts">ارسال همگانی</Link>}
        {access.owner&&<Link className="button button-outline" href="/admin/history">تاریخچه اقدامات مدیریت</Link>}
        {access.owner&&<a className="button button-outline" href="/admin/registry">مدیریت مدل‌های هوش مصنوعی</a>}
        <button className="button button-outline" disabled={busy} onClick={backup}>پشتیبان‌گیری از تجهیزات</button>
      </nav>
    </>}
    <p role="status">{message}</p>
  </section>;
}
