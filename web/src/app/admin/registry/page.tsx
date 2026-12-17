"use client";

import Link from "next/link";
import {useEffect, useRef, useState, type FormEvent} from "react";
import {apiRequest} from "@/lib/api";
import {getWebSession} from "@/lib/telegram-session";
import "./registry.css";

type Provider = {id:string; name:string; kind:string; candidate:boolean; active:boolean};
type Model = {id:string; provider:string; route:string; model:string; priority:number; timeout:number; cap:number};
type Registry = {revision:number; providers:Provider[]; models:Model[]};
const endpoint="/admin/registry";
const routes:Record<string,string>={general:"گفتگو",quiz:"آزمون",jozve:"جزوه",vision:"تصویر",audio:"صوت"};

export default function RegistryPage(){
  const [data,setData]=useState<Registry>();
  const [notice,setNotice]=useState("در حال بررسی دسترسی…");
  const [busy,setBusy]=useState(false);
  const [secure,setSecure]=useState(false);
  const current=useRef<AbortController|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    current.current=controller;
    function clear(){
      controller.abort();
      setData(undefined);
      setNotice("نشست تغییر کرد. دوباره وارد شوید.");
    }
    const events=["studentsbme:session-expired","studentsbme:auth-changed"];
    events.forEach(event=>window.addEventListener(event,clear));
    getWebSession().then(()=>apiRequest<Registry>(endpoint,{signal:controller.signal}))
      .then(result=>{
        if(controller.signal.aborted)return;
        setSecure(location.protocol==="https:");
        setData(result);
        setNotice("");
      }).catch(()=>{if(!controller.signal.aborted)setNotice("دسترسی مدیر اصلی یا پایگاه داده آماده نیست.")});
    return ()=>{controller.abort();events.forEach(event=>window.removeEventListener(event,clear))};
  },[]);

  async function save(fields:Record<string,unknown>){
    const signal=current.current?.signal;
    if(!data||busy||signal?.aborted)return;
    setBusy(true);
    setNotice("در حال ثبت…");
    try{
      const result=await apiRequest<Registry>(endpoint,{method:"POST",signal,body:JSON.stringify({...fields,revision:data.revision})});
      if(!signal?.aborted){setData(result);setNotice("تغییرات پیش‌نویس ثبت شد.")}
    }catch(error){
      if(!signal?.aborted)setNotice(error instanceof Error?error.message:"ثبت انجام نشد.");
    }finally{setBusy(false)}
  }

  function submit(e:FormEvent<HTMLFormElement>,action:string,provider?:string){
    e.preventDefault();
    const form=e.currentTarget;
    const values=Object.fromEntries(new FormData(form));
    if(action==="stage")form.reset();
    const numeric=action==="model"?{priority:Number(values.priority),timeout:Number(values.timeout),cap:Number(values.cap)}:{};
    void save({action,provider,...values,...numeric});
  }

  return <section className="container registry">
    <Link href="/admin">بازگشت به مدیریت</Link>
    <h1>مدیریت مدل‌های هوش مصنوعی</h1>
    <p>این نسخه برای آماده‌سازی تنظیمات است. ربات و وب همچنان از تنظیمات قبلی استفاده می‌کنند.</p>
    <p role="status">{notice}</p>
    {data&&<fieldset disabled={busy} key={data.revision}>
      <legend>نسخه {data.revision} · {data.providers.length} سرویس‌دهنده · {data.models.length} مسیر ثبت‌شده</legend>
      <form onSubmit={e=>submit(e,"provider")}>
        <h2>سرویس‌دهنده جدید</h2>
        <div className="registry-grid">
          <label>نام نمایشی<input required name="name" maxLength={60}/></label>
          <label>سرویس<select name="kind" dir="ltr"><option value="openai">OpenAI</option><option value="gemini">Gemini</option><option value="anthropic">Anthropic</option></select></label>
          <button>افزودن سرویس‌دهنده</button>
        </div>
      </form>
      {data.providers.map(p=>{
        const models=data.models.filter(m=>m.provider===p.id);
        return <article key={p.id}>
          <h2><bdi>{p.name}</bdi> · {p.kind}</h2>
          <p>پیش‌نویس غیرفعال · {p.candidate?"کلید در انتظار آزمون":"بدون کلید پیشنهادی"}</p>
          {p.candidate?<button onClick={()=>confirm("کلید پیشنهادی حذف شود؟")&&void save({action:"discard",provider:p.id})}>حذف کلید پیشنهادی</button>
          :secure?<form autoComplete="off" className="registry-grid" onSubmit={e=>submit(e,"stage",p.id)}>
            <label>کلید پیشنهادی<input dir="ltr" name="secret" type="password" autoComplete="new-password" maxLength={4096} required/></label>
            <button>ثبت کلید برای آزمون بعدی</button>
          </form>:<p>ثبت کلید فقط از طریق HTTPS امکان‌پذیر است.</p>}
          {models.map(m=><div className="registry-item" key={m.id+m.route}>
            <strong><bdi>{m.model}</bdi> · {routes[m.route]}</strong>
            <span>اولویت {m.priority} · {m.timeout} ثانیه · {m.cap} توکن</span>
            <button onClick={()=>confirm("مدل از این مسیر حذف شود؟")&&void save({action:"remove_model",provider:p.id,model_id:m.id,route:m.route})}>حذف از مسیر</button>
          </div>)}
          <form onSubmit={e=>submit(e,"model",p.id)}>
            <h3>افزودن مدل به مسیر</h3>
            <div className="registry-grid">
              <label>شناسه مدل<input name="model" dir="ltr" required maxLength={120}/></label>
              <label>مسیر<select name="route">{Object.entries(routes).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
              <label>اولویت<input name="priority" type="number" min={1} max={999} defaultValue={1} required/></label>
              <label>مهلت پاسخ (ثانیه)<input name="timeout" type="number" min={1} max={300} defaultValue={60} required/></label>
              <label>سقف توکن خروجی<input name="cap" type="number" min={1} max={65536} defaultValue={2048} required/></label>
              <button>ثبت مدل</button>
            </div>
          </form>
          {!p.active&&!p.candidate&&!models.length&&<button onClick={()=>confirm("سرویس‌دهنده خالی حذف شود؟")&&void save({action:"remove_provider",provider:p.id})}>حذف سرویس‌دهنده</button>}
        </article>;
      })}
    </fieldset>}
    <button onClick={()=>location.reload()} disabled={busy}>تازه‌سازی فهرست</button>
  </section>;
}
