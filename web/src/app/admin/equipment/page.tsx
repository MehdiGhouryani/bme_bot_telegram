"use client";
import {MaintenanceEditor} from "./maintenance";
import {PhotoEditor} from "./photo-editor";
import Link from "next/link";
import {useEffect,useRef,useState} from "react";
import {apiRequest} from "@/lib/api";
import "../shop/shop.css";

type Item={id:string;label:string};
type List={items:Item[];total:number;page:number};
type Detail={device_id:string;label:string;fields:Record<string,string|null>};
const labels:Record<string,string>={definition:"تعریف",types:"انواع",structure:"ساختار",operation:"عملکرد",related_technologies:"فناوری‌های مرتبط",advantages_disadvantages:"مزایا و معایب",safety:"ایمنی"};
export default function Equipment(){
 const [refresh,reload]=useState(0);
 const [category,setCategory]=useState("");
 const [categories,setCategories]=useState<Item[]>([]);
 useEffect(()=>{
   const c=new AbortController();
   apiRequest<{items:Item[]}>("/equipment/categories",{signal:c.signal})
     .then(result=>{if(!c.signal.aborted)setCategories(result.items)}).catch(()=>{});
   return ()=>c.abort();
 },[]);
 const [query,setQuery]=useState("");const [search,setSearch]=useState("");const [page,setPage]=useState(1);const [list,setList]=useState<List>();
 const [owner,setOwner]=useState(false);const [detail,setDetail]=useState<Detail>();const [field,setField]=useState("");const [text,setText]=useState("");const [error,setError]=useState("");const [message,setMessage]=useState("");const [busy,setBusy]=useState(false);const active=useRef(true);
 useEffect(()=>{const c=new AbortController();function clear(){active.current=false;c.abort();setOwner(false);setList(undefined);setDetail(undefined);setText("");setMessage("");setBusy(false);setError("نشست تغییر کرد.")}
 window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
 apiRequest<{owner:boolean}>("/admin/access",{signal:c.signal}).then(access=>{if(!c.signal.aborted){active.current=true;setOwner(access.owner)};return apiRequest<List>(`/equipment?q=${encodeURIComponent(search)}&page=${page}&page_size=20${category?"&category_id="+encodeURIComponent(category):""}`,{signal:c.signal})}).then(x=>{if(!c.signal.aborted){setList(x);setError("")}}).catch(()=>{if(!c.signal.aborted)setError("فهرست تجهیزات در دسترس نیست.")});
 return()=>{c.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)}},[search,page,category,refresh]);
 async function open(id:string){setBusy(true);setError("");try{const d=await apiRequest<Detail>(`/equipment/${encodeURIComponent(id)}`);if(active.current){setDetail(d);const first=Object.keys(d.fields)[0]||"";setField(first);setText(d.fields[first]||"");setMessage("")}}catch{if(active.current)setError("اطلاعات تجهیز بارگذاری نشد.")}finally{setBusy(false)}}
 async function save(){if(!detail||!field||!confirm("تغییر متن تجهیز ثبت شود؟"))return;setBusy(true);setError("");setMessage("");try{await apiRequest("/admin/equipment/text",{method:"POST",body:JSON.stringify({device:detail.device_id,field,text,expected:detail.fields[field],operation_id:crypto.randomUUID().replaceAll("-","")})});if(active.current){setDetail({...detail,fields:{...detail.fields,[field]:text}});setMessage("تغییر ثبت شد. ثبت گزارش توسط ربات تکمیل می‌شود.")}}catch(e){if(active.current)setError(e instanceof Error?e.message:"نتیجه مشخص نیست. پیش از تلاش مجدد تجهیز را دوباره باز کنید.")}finally{setBusy(false)}}
 return <section className="container shop"><Link href="/admin">بازگشت به مدیریت</Link><h1>مدیریت تجهیزات</h1><p>ویرایش برای مدیر اصلی با نشست تازه فعال است. متن با قالب فعلی ربات ذخیره می‌شود.</p><form onSubmit={e=>{e.preventDefault();if(busy)return;reload(n=>n+1);setMessage("");setList(undefined);setDetail(undefined);setPage(1);setSearch(query)}}><label>جست‌وجوی تجهیز<input value={query} maxLength={120} onChange={e=>setQuery(e.target.value)}/></label>{categories.length>0&&<label>دسته‌بندی<select disabled={busy} value={category} onChange={e=>{
    setCategory(e.target.value);setList(undefined);setDetail(undefined);setPage(1);setMessage("");
  }}><option value="">همه تجهیزات</option>{categories.map(c=><option key={c.id} value={c.id}>{c.label}</option>)}</select></label>}<button disabled={busy}>جست‌وجو</button></form>{error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}{!list&&!error&&<p>در حال دریافت…</p>}{list&&<><p>{list.total} تجهیز</p><ul>{list.items.map(item=><li key={item.id}><button disabled={busy} onClick={()=>void open(item.id)}>{item.label}</button></li>)}</ul><nav aria-label="صفحه‌بندی تجهیزات"><button disabled={busy||page<=1} onClick={()=>{setDetail(undefined);setMessage('');setList(undefined);setPage(x=>x-1)}}>قبلی</button> <span>صفحه {page}</span> <button disabled={busy||page*20>=list.total} onClick={()=>{setDetail(undefined);setMessage('');setList(undefined);setPage(x=>x+1)}}>بعدی</button></nav></>}
 {detail&&<article><h2>{detail.label}</h2><label>بخش<select value={field} disabled={busy} onChange={e=>{setField(e.target.value);setText(detail.fields[e.target.value]||"")}}>{Object.keys(detail.fields).map(key=><option key={key} value={key}>{labels[key]||key}</option>)}</select></label><label>متن<textarea rows={12} value={text} maxLength={16000} readOnly={!owner||busy} onChange={e=>setText(e.target.value)}/></label><h3>پیش‌نمایش متن</h3><p style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{text||"متنی ثبت نشده است."}</p>{owner&&<button disabled={busy||!field||text===(detail.fields[field]||"")} onClick={()=>void save()}>ثبت تغییر</button>}<button disabled={busy} onClick={()=>void open(detail.device_id)}>بارگذاری دوباره</button>
 {owner&&<PhotoEditor key={detail.device_id} device={detail.device_id} busy={busy} onBusy={setBusy}/>}
 {owner&&<MaintenanceEditor key={"maintenance-"+detail.device_id} device={detail.device_id} busy={busy} onBusy={setBusy}/>}
 </article>}</section>;
}
