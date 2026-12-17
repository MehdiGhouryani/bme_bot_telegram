"use client";

import Link from "next/link";
import {useEffect,useRef,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type User={id:number;username:string|null;banned:number;joined:string|null;last_seen:string|null};
type Page={items:User[];has_more:boolean};
type Counts=Record<string,{count:number;date:string|null;present:boolean}>;
const labels:Record<string,string>={ai:"دستیار",ocr:"تصویر",stt:"صوت",quiz:"آزمون",jozve:"جزوه"};

export default function Users(){
  const alive=useRef(true);
  const [query,setQuery]=useState("");const [search,setSearch]=useState("");const [page,setPage]=useState(0);
  const [data,setData]=useState<Page>();const [selected,setSelected]=useState<User>();
  const [usage,setUsage]=useState<Counts>();const [error,setError]=useState("");const [busy,setBusy]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    function clear(){alive.current=false;controller.abort();setData(undefined);setSelected(undefined);setUsage(undefined);setError("نشست تغییر کرد. دوباره وارد شوید.")}
    window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
    apiRequest<Page>(`/admin/users?q=${encodeURIComponent(search)}&page=${page}`,{signal:controller.signal})
      .then(result=>{if(!controller.signal.aborted){setData(result);setError("")}})
      .catch(()=>{if(!controller.signal.aborted)setError("فهرست کاربران در دسترس نیست.")});
    return ()=>{controller.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)};
  },[search,page]);
  useEffect(()=>{
    if(!selected)return;
    const controller=new AbortController();
    apiRequest<Counts>(`/admin/users/${selected.id}/usage`,{signal:controller.signal})
      .then(result=>{if(!controller.signal.aborted)setUsage(result)}).catch(()=>{if(!controller.signal.aborted)setError("مصرف کاربر در دسترس نیست.")});
    return ()=>controller.abort();
  },[selected]);
  async function toggle(){
    if(!selected||!confirm(selected.banned?"کاربر از مسدودی خارج شود؟":"کاربر مسدود شود؟"))return;
    setBusy(true);setError("");try{await apiRequest("/admin/management",{method:"POST",body:JSON.stringify({action:"ban",user_id:selected.id,expected:!!selected.banned,banned:!selected.banned})});if(!alive.current)return;const updated={...selected,banned:selected.banned?0:1};setSelected(updated);setData(current=>current?{...current,items:current.items.map(item=>item.id===updated.id?updated:item)}:current)}catch(e){setError(e instanceof Error?e.message:"عملیات ثبت نشد.")}finally{setBusy(false)}
  }
  async function reset(){
    if(!selected||!usage||!confirm("مصرف ثبت‌شده این کاربر صفر شود؟ درخواست‌های در حال پردازش باید ابتدا پایان یابند."))return;
    const userId=selected.id;const expected=Object.fromEntries(Object.entries(usage).map(([name,value])=>[name,value.present?value.count:null]));
    setBusy(true);setError("");try{await apiRequest("/admin/management",{method:"POST",body:JSON.stringify({action:"reset",user_id:userId,expected,operation_id:crypto.randomUUID().replaceAll("-","")})});const refreshed=await apiRequest<Counts>(`/admin/users/${userId}/usage`);if(alive.current)setUsage(refreshed)}catch(e){setError(e instanceof Error?e.message:"عملیات ثبت نشد.")}finally{setBusy(false)}
  }
  return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>کاربران</h1>
    <form onSubmit={e=>{e.preventDefault();setSelected(undefined);setData(undefined);setPage(0);setSearch(query)}}>
      <label>جست‌وجو با شناسه یا نام کاربری<input value={query} maxLength={64} onChange={e=>setQuery(e.target.value)}/></label><button>جست‌وجو</button>
    </form>
    {error&&<p role="alert">{error}</p>}
    {!data&&!error&&<p role="status">در حال دریافت کاربران…</p>}
    {data&&<><p>{data.items.length?"کاربر را برای مشاهده مصرف انتخاب کنید.":"کاربری پیدا نشد."}</p>
      <ul>{data.items.map(user=><li key={user.id}><button disabled={busy} onClick={()=>{setUsage(undefined);setSelected(user)}}>{user.username||"بدون نام کاربری"} · {user.id}</button> · {user.banned?"مسدود":"فعال"}</li>)}</ul>
      <nav aria-label="صفحه‌بندی کاربران"><button disabled={page===0} onClick={()=>{setData(undefined);setPage(x=>x-1)}}>قبلی</button> <span>صفحه {page+1}</span> <button disabled={!data.has_more} onClick={()=>{setData(undefined);setPage(x=>x+1)}}>بعدی</button></nav></>}
    {selected&&<article><h2>کاربر {selected.id}</h2><p>عضویت {selected.joined||"نامشخص"} · آخرین فعالیت {selected.last_seen||"نامشخص"}</p>
      <button disabled={busy} onClick={()=>void toggle()}>{selected.banned?"رفع مسدودی":"مسدودسازی"}</button><button disabled={busy||!usage} onClick={()=>void reset()}>ریست مصرف</button><h3>آخرین مصرف ثبت‌شده</h3>{usage?<ul>{Object.entries(usage).map(([key,value])=><li key={key}>{labels[key]||key} · {value.count} · {value.date||"بدون تاریخ"}</li>)}</ul>:<p>در حال دریافت…</p>}</article>}
  </section>;
}
