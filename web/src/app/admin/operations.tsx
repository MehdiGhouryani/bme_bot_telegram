"use client";

import {useEffect, useState} from "react";
import {apiRequest} from "@/lib/api";
import styles from "./dashboard.module.css";

type Snapshot = {
  cpu:number|null; memory:number|null; users_wal_kib:number|null; equipment_wal_kib:number|null;
  sample:number; errors:number; p95:number|null; free_mib:number|null;
  bot:boolean|null; restore:{age:number; users:boolean; equipment:boolean}|null;
};
const fa=(n:number|null)=>n===null?"—":n.toLocaleString("fa-IR");

export function Operations(){
  const [data,setData]=useState<Snapshot>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    let timer:number;
    async function refresh(){
      try{
        const result=await apiRequest<Snapshot>("/admin/operations",{signal:controller.signal});
        if(!controller.signal.aborted){setData(result);setFailed(false)}
      }catch{
        if(!controller.signal.aborted){setData(undefined);setFailed(true)}
      }finally{
        if(!controller.signal.aborted)timer=window.setTimeout(refresh,30000);
      }
    }
    void refresh();
    return ()=>{controller.abort();window.clearTimeout(timer)};
  },[]);
  const check=data?.restore;
  return <section className={styles.summary} aria-label="سلامت سامانه">
    <h2>سلامت سامانه</h2>
    {!data?<p role="status">{failed?"دریافت وضعیت ممکن نشد. تلاش دوباره تا ۳۰ ثانیه دیگر":"در حال بررسی…"}</p>:<>
      <p>ربات · {data.bot===null?"سیگنال در دسترس نیست":data.bot?"فعال":"سیگنال قدیمی است"}</p>
      <p>مصرف پردازنده · {fa(data.cpu)}٪　 حافظه · {fa(data.memory)}٪</p>
      <p>حجم WAL به کیلوبایت · کاربران {fa(data.users_wal_kib)} و تجهیزات {fa(data.equipment_wal_kib)}</p>
      <p>کمترین فضای آزاد دیسک داده‌ها · {fa(data.free_mib)} مگابایت</p>
      <p>در {fa(data.sample)} درخواست اخیر این پردازش، {fa(data.errors)} خطای سرور ثبت شده است. زمان پاسخ صدک ۹۵ برابر {fa(data.p95)} میلی‌ثانیه است.</p>
      <h3>آزمون بازیابی روزانه</h3>
      {check?<><p>{fa(Math.floor(check.age/60))} دقیقه پیش {check.age>93600?" · گزارش قدیمی است":""}</p>
        <p>کاربران · {check.users?"موفق":"ناموفق"}　 تجهیزات · {check.equipment?"موفق":"ناموفق"}</p></>:<p>هنوز گزارشی در دسترس نیست.</p>}
    </>}
  </section>
}
