"use client";
import Link from "next/link";
import {useEffect,useRef,useState} from "react";
import {apiRequest,ApiError} from "@/lib/api";
import "../shop/shop.css";

type Model={text:string;revision:string;editable:boolean;enabled:boolean;default_text:string};
const endpoint="/admin/settings/greeting";

export default function Settings(){
  const guard=useRef<AbortController|null>(null);
  const [data,setData]=useState<Model>();
  const [draft,setDraft]=useState("");
  const [message,setMessage]=useState("در حال دریافت…");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    const c=new AbortController();
    guard.current=c;
    function clear(){
      c.abort();setDraft("");setData(undefined);setMessage("برای ادامه دوباره وارد شوید.");
    }
    const events=["studentsbme:session-expired","studentsbme:auth-changed"];
    events.forEach(event=>window.addEventListener(event,clear));
    apiRequest<Model>(endpoint,{signal:c.signal}).then(d=>{
      if(!c.signal.aborted){setData(d);setDraft(d.text);setMessage("")}
    }).catch(()=>{if(!c.signal.aborted)setMessage("دریافت تنظیمات ممکن نشد. دسترسی مدیر اصلی را بررسی کنید.")});
    return ()=>{c.abort();events.forEach(event=>window.removeEventListener(event,clear))};
  },[]);

  async function save(toggle:boolean){
    const signal=guard.current?.signal;
    if(!data||busy||!signal||signal.aborted)return;
    if(!confirm(toggle?"وضعیت ارسال تغییر کند؟":"پیام برای اعضای جدید ثبت شود؟"))return;
    const body=toggle?{action:"welcome",enabled:!data.enabled,expected:data.enabled}
      :{action:"welcome_text",revision:data.revision,text:draft};
    setBusy(true);setMessage("در حال ثبت…");
    try{
      await apiRequest("/admin/management",{method:"POST",body:JSON.stringify(body),signal});
      const next=await apiRequest<Model>(endpoint,{signal});
      if(!signal.aborted){setData(next);setDraft(next.text);setMessage("ثبت شد. آخرین تنظیمات ربات نمایش داده می‌شود.")}
    }catch(e){
      if(!signal.aborted){
        if(e instanceof ApiError&&[401,403].includes(e.status)){setDraft("");setData(undefined)}
        setMessage(e instanceof ApiError&&e.status===409?"پیام تغییر کرده است. متن خود را کپی و صفحه را تازه کنید."
          :e instanceof ApiError&&e.status===422?e.message:"نتیجه تأیید نشد. با نشست تازه وضعیت را بررسی کنید.");
      }
    }finally{if(!signal.aborted)setBusy(false)}
  }
  const dirty=!!data&&draft!==data.text;
  const long=draft.split("{name}").join("🙂".repeat(64)).length>4096;
  return <section className="container shop">
    <Link href="/admin">بازگشت به مدیریت</Link><h1>خوشامدگویی گروه</h1>
    <p role="status">{message}</p>
    {data&&<fieldset disabled={busy}>
      <article><h2>ارسال برای اعضای جدید · {data.enabled?"فعال":"غیرفعال"}</h2>
        <button disabled={dirty} onClick={()=>void save(true)}>{data.enabled?"غیرفعال کردن":"فعال کردن"}</button>
        {dirty&&<small>پیش از تغییر وضعیت، متن را ذخیره یا لغو کنید.</small>}
      </article>
      <div className="shop-grid"><article>
        <label>متن پیام<textarea rows={8} maxLength={4096} readOnly={!data.editable} value={draft}
          onChange={e=>{setDraft(e.target.value);setMessage("")}}/></label>
        {data.editable?<><small>برای درج نام از <bdi>{"{name}"}</bdi> استفاده کنید. فقط متن ساده مجاز است.</small>
          <small>{draft.length.toLocaleString("fa-IR")} از ۴۰۹۶ واحد متن</small>
          {long&&<p role="alert">برای نام عضو فضای بیشتری بگذارید.</p>}
          <button disabled={!dirty||!draft.trim()||long} onClick={()=>void save(false)}>ذخیره پیام</button>{" "}
          <button disabled={!dirty} onClick={()=>setDraft(data.text)}>لغو تغییرات</button>{" "}
          <button onClick={()=>setDraft(data.default_text)}>متن پیش‌فرض</button>
        </>:<p>این پیام قالب ویژه دارد. آن را در پنل تلگرام ویرایش کنید.</p>}
      </article><article><h2>پیش‌نمایش متنی با نام علی</h2>
        <p style={{whiteSpace:"pre-wrap"}}>{draft.split("{name}").join("علی")}</p>
        <small>این پیش‌نمایش پیامی به گروه نمی‌فرستد.</small>
      </article></div>
    </fieldset>}
  </section>;
}
