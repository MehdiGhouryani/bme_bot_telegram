"use client";

import Link from "next/link";
import {useEffect, useState} from "react";
import {getWebSession} from "@/lib/telegram-session";
import {apiRequest, ApiError} from "@/lib/api";
import "./shop.css";

const endpoint = "/admin/shop";
const kinds = {category:"دسته",product:"محصول",plan:"طرح",info:"پیام",back:"بازگشت",home:"خانه",details:"توضیحات کامل",summary:"نمایش خلاصه"};
type Item = {
  id:string; title:string; parent:string|null; kind:keyof typeof kinds;
  enabled:boolean; message:string; summary:string; full:string; price:string;
  days:number; hours:number; capacity:number; first:boolean; codex:boolean;
};
type Draft = {intro:string; summary:string; full:string; buttons:Item[]};
type Rich = {text:string;entities:{offset:number;length:number;type:string;url?:string}[]};
type Preview = Record<string,{summary_rich:Rich;full_rich:Rich}>;
function Formatted({value}:{value:Rich}){
  const end=(i:number)=>i<0?0:value.entities[i].offset+value.entities[i].length;
  const nodes=value.entities.map(({offset,length,type,url},i)=>{
    const prefix=value.text.slice(end(i-1),offset);
    const part=value.text.slice(offset,offset+length);
    return <span key={offset}>{prefix}{type==="bold"?<strong>{part}</strong>:
      type==="italic"?<em>{part}</em>:type==="code"?<code>{part}</code>:
      type==="text_link"?<u title={url}>{part}</u>:type==="blockquote"?<q>{part}</q>:<mark>{part}</mark>}</span>;
  });
  return <p>{nodes}{value.text.slice(end(value.entities.length-1))}</p>;
}
type State = {owner:boolean;revision:number;catalog:Draft;preview:Preview;
  history:{actor:number;revision:number;created:number;restored:number|null}[]};

export default function Shop(){
  const [state,setState]=useState<State>();
  const [error,setError]=useState("");
  useEffect(()=>{
    const abort=new AbortController();
    function clear(){abort.abort();setState(undefined);setError("نشست تغییر کرد. صفحه را دوباره باز کنید.");}
    window.addEventListener("studentsbme:auth-changed",clear);
    window.addEventListener("studentsbme:session-expired",clear);
    getWebSession().then(()=>apiRequest<State>(endpoint,{signal:abort.signal})).then(s=>{
      if(!abort.signal.aborted)setState(s);
    }).catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    return ()=>{abort.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)};
  },[]);
  return <section className="container shop">
    <Link href="/admin">بازگشت به پنل مدیریت</Link>
    <h1>مدیریت فروشگاه</h1>
    <Link href="/admin/shop/orders">میز سفارش‌ها و گزارش</Link>
    {state ? <Editor key={state.revision} state={state} saved={setState}/> :
      <p role="status">{error||"بررسی دسترسی…"}</p>}
  </section>;
}

function Editor({state,saved}:{state:State;saved:(s:State|undefined)=>void}){
  const [draft,setDraft]=useState(state.catalog);
  const [preview,setPreview]=useState<Preview|null>(state.preview);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [selected,select]=useState("");
  const [menu,setMenu]=useState<string|null>(null);
  const items=draft.buttons;
  const current=items.find(b=>b.id===menu);
  const children=items.filter(b=>b.parent===(current?.id??null));
  const item=items.find(b=>b.id===selected);
  const changed=JSON.stringify(draft)!==JSON.stringify(state.catalog);
  function update(patch:Partial<Draft>){
    setDraft({...draft,...patch});setPreview(null);setError("");
  }
  function edit(patch:Partial<Item>){
    update({buttons:items.map(b=>b.id===selected?{...b,...patch}:b)});
  }
  function move(i:number,delta:number){
    const copy=items.slice();
    copy.splice(i+delta,0,...copy.splice(i,1));
    update({buttons:copy});
  }
  function add(kind:Item["kind"]){
    const id=crypto.randomUUID().slice(0,12);
    const parent=kind==="category"?null:kind==="product"?
      (item?.kind==="category"?item:items.find(b=>b.kind==="category"))?.id:kind==="plan"?
      (item?.kind==="product"?item:items.find(b=>b.kind==="product"))?.id:
      item&&["category","product","plan"].includes(item.kind)?item.id:null;
    update({buttons:[...items,{id,kind,parent:parent??null,title:kinds[kind]+" جدید",
      enabled:false,message:"",price:"1.00",days:30,hours:24,capacity:0,first:false,codex:false,summary:"",full:""}]});
    select(id);
  }
  async function submit(action:"save"|"preview"|"restore",restore?:number){
    if(action!=="preview"&&!confirm(restore?"بازگشت به نسخه "+restore+" و کنار گذاشتن تغییرات ذخیره‌نشده؟":"نسخه جدید پیش‌نویس ذخیره شود؟"))return;
    setBusy(true);setError("");
    try{
      const options={method:"POST",body:JSON.stringify({revision:state.revision,action,restore,catalog:restore?undefined:draft})};
      if(action==="preview")setPreview(await apiRequest<Preview>(endpoint,options));
      else saved(await apiRequest<State>(endpoint,options));
    }catch(e){
      if(e instanceof ApiError && e.status===401){window.location.reload();return}
      setError(e instanceof Error?e.message:"خطا در ارتباط");
    }finally{setBusy(false)}
  }
  const dirty=items.filter((b,i)=>JSON.stringify(b)!==JSON.stringify(state.catalog.buttons[i])).map(b=>b.title);
  const removed=state.catalog.buttons.filter(b=>!items.some(n=>n.id===b.id));
  return <>
    <p>نسخه {state.revision} · فروش خاموش · {state.owner?"پیش‌نویس داخلی":"فقط مشاهده"}</p>
    <details className="shop-menu">
      <summary>پیش‌نمایش منو و مسیر دکمه‌ها</summary>
      <p>{current?current.title:draft.intro}</p>
      {current?.message&&<p>{current.message}</p>}
      {children.map(b=><button key={b.id} disabled={!b.enabled} onClick={()=>{
        if(b.kind==="home")setMenu(null);
        else if(b.kind==="back")setMenu(current?.parent??null);
        else setMenu(b.id);
      }}>{b.title}{!b.enabled&&" · غیرفعال"}</button>)}
      {current&&<button onClick={()=>setMenu(current.parent)}>یک سطح بالاتر</button>}
    </details>
    <fieldset disabled={busy||!state.owner}>
      <div className="shop-grid">
        <article>
          <h2>دکمه‌ها</h2>
          <select aria-label="افزودن دکمه" value="" onChange={e=>add(e.target.value as Item["kind"])}>
            <option value="" disabled>＋ افزودن دکمه</option>
            {Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select>
          {items.map((b,i)=><div className="shop-row" key={b.id}>
            <button aria-pressed={selected===b.id} onClick={()=>select(b.id)}>{b.title} · {b.enabled?"روشن":"خاموش"}</button>
            <button aria-label={"بالا "+b.title} disabled={!i} onClick={()=>move(i,-1)}>↑</button>
            <button aria-label={"پایین "+b.title} disabled={i===items.length-1} onClick={()=>move(i,1)}>↓</button>
          </div>)}
        </article>
        <article>
          {item&&<>
            <h2>{kinds[item.kind]} · {item.id}</h2>
            <label>عنوان<input value={item.title} onChange={e=>edit({title:e.target.value})}/></label>
            <label>محل نمایش<select value={item.parent??""} onChange={e=>edit({parent:e.target.value||null})}>
              <option value="">منوی اصلی</option>
              {items.filter(b=>b.id!==item.id&&(item.kind==="category"?false:item.kind==="product"?b.kind==="category":item.kind==="plan"?b.kind==="product":["category","product","plan"].includes(b.kind))).map(b=>
                <option key={b.id} value={b.id}>{b.title}</option>)}
            </select></label>
            <label><input type="checkbox" checked={item.enabled} onChange={e=>edit({enabled:e.target.checked})}/> فعال در پیش‌نویس</label>
            {item.kind==="plan"&&<>
              <label>قیمت تتر با دو رقم اعشار<input dir="ltr" value={item.price} onChange={e=>edit({price:e.target.value})}/></label>
              {(["days","hours","capacity"] as const).map((k,i)=><label key={k}>{["مدت (روز)","ضمانت (ساعت)","ظرفیت"][i]}
                <input type="number" value={item[k]} onChange={e=>edit({[k]:Number(e.target.value)})}/></label>)}
              <label><input type="checkbox" checked={item.first} onChange={e=>edit({first:e.target.checked})}/> ضمانت ورود اول</label>
              <label><input type="checkbox" checked={item.codex} onChange={e=>edit({codex:e.target.checked})}/> خدمت Codex</label>
            </>}
            {(["message","summary","full"] as const).map((k,i)=><label key={k}>{["پیام","خلاصه اختصاصی","شرح اختصاصی"][i]}
              <textarea value={item[k]} onChange={e=>edit({[k]:e.target.value})}/></label>)}
            <button disabled={items.some(b=>b.parent===selected)} onClick={()=>{
              update({buttons:items.filter(b=>b.id!==selected)});select("");
            }}>حذف از منو</button>
            <small>برای حذف، ابتدا زیرمجموعه‌ها را جابه‌جا کنید. متن اختصاصی خالی از والد گرفته می‌شود.</small>
          </>}
          <h2>متن‌های مشترک</h2>
          <details><summary>راهنمای قالب و متغیرها</summary>
            <p dir="ltr">[b]bold[/b] [i]italic[/i] [quote]…[/quote] [code]…[/code] [spoiler]…[/spoiler] [link=https://example.com]…[/link]</p>
            <p>قالب‌ها را داخل هم قرار ندهید. متغیرهای خلاصه و شرح</p>
            <p dir="ltr">{"{plan_title} {price_usdt} {subscription_days} {warranty_label} {codex} {total_toman} {rate_toman} {rate_time}"}</p>
          </details>
          {(["intro","summary","full"] as const).map((k,i)=><label key={k}>{["ورودی","خلاصه","شرح کامل"][i]}
            <textarea rows={i?6:2} value={draft[k]} onChange={e=>update({[k]:e.target.value})}/></label>)}
        </article>
      </div>
      {changed&&<p>تغییرات · {[...dirty,...removed.map(b=>"حذف "+b.title),...(["intro","summary","full"] as const).filter(k=>draft[k]!==state.catalog[k])].join("، ")}</p>}
      <button onClick={()=>submit("preview")}>بررسی پیش‌نمایش</button>
      <button disabled={!preview||!changed} onClick={()=>submit("save")}>تأیید و ذخیره</button>
    </fieldset>
    {error&&<p role="alert">{error}</p>}
    {preview&&<><h2>پیش‌نمایش طرح‌ها</h2>
      {Object.entries(preview).map(([id,p])=><details key={id}><summary>{id} · {items.find(b=>b.id===id)?.title}</summary>
        <Formatted value={p.summary_rich}/><hr/><Formatted value={p.full_rich}/></details>)}</>}
    <h2>تاریخچه</h2>
    {state.history.map(h=><div key={h.revision}>نسخه {h.revision} · {h.actor||"سیستم"} · {new Date(h.created*1000).toLocaleString("fa-IR")}
      {h.restored&&" · برگشت از "+h.restored}
      {state.owner&&h.revision!==state.revision&&<button disabled={busy} onClick={()=>submit("restore",h.revision)}>بازگردانی</button>}</div>)}
  </>;
}
