import type {FormEvent} from "react";

export type Provider = {id:string; name:string; kind:string; candidate:boolean; active:boolean; quarantined:boolean};
export type Model = {
  id:string; provider:string; route:string; model:string; priority:number; timeout:number; cap:number;
  stats?:{calls:number;success_pct:number;mean_ms:number;inputs:number;outputs:number;measured:number;priced:number;usd:number|null}|null;
  enabled:boolean; result?:string; latency?:number; verified?:boolean;
};
type Save=(fields:Record<string,unknown>)=>Promise<void>;
export const routes:Record<string,string>={general:"گفتگو",quiz:"آزمون",jozve:"جزوه",vision:"استخراج متن تصویر",audio:"تبدیل صوت به متن"};
const results:Record<string,string>={
  ok:"اتصال موفق", auth:"کلید یا دسترسی نامعتبر", limited:"محدودیت درخواست", timeout:"پایان مهلت",
  invalid:"پاسخ نامعتبر", blocked:"پاسخ مسدود شد", truncated:"پاسخ ناقص", pending:"در انتظار نتیجه",
  unsupported:"قالب یا مدل پشتیبانی نمی‌شود", empty:"پاسخ خالی",
  interrupted:"آزمون قطع شد", connect:"اتصال برقرار نشد", rejected:"درخواست رد شد",
};

export function RoutePolicy({legacy,save}:{legacy:Record<string,number>;save:Save}){
  return <article>
    <h2>بازگشت به تنظیمات قبلی</h2>
    <p>با خاموش کردن بازگشت، اگر مدل فعالی در دسترس نباشد پاسخ‌گویی آن مسیر متوقف می‌شود.</p>
    {Object.keys(routes).map(route=><div key={route} className="registry-item">
      <strong>{routes[route]}</strong>
      <button aria-pressed={!!legacy[route]} onClick={()=>{
        if(confirm("سیاست بازگشت مسیر "+routes[route]+" تغییر کند؟"))void save({action:"fallback",route,legacy:!legacy[route]});
      }}>بازگشت {routes[route]} · {legacy[route]?"روشن":"خاموش"}</button>
    </div>)}
  </article>;
}

export function ModelControls({model:m,provider:p,secure,save}:{model:Model;provider:Provider;secure:boolean;save:Save}){
  const target={provider:p.id,model_id:m.id,route:m.route};
  const supported=m.route!=="audio"||p.kind!=="anthropic";
  const sample=m.route==="vision"?"تصویر آزمایشی":m.route==="audio"?"صدای مصنوعی":"متن آزمایشی";
  function confirmAction(action:string,prompt:string){
    if(confirm(prompt))void save({...target,action});
  }
  function priority(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const priority=Number(new FormData(e.currentTarget).get("priority"));
    if(priority!==m.priority)void save({...target,action:"priority",priority});
  }
  return <div className="registry-item">
    <strong><bdi>{m.model}</bdi> · {routes[m.route]}</strong>
    <span>{m.enabled?(p.quarantined?"تعلیق دسترسی":"فعال"):"غیرفعال"} · اولویت {m.priority} · {m.timeout} ثانیه {m.route==="audio"&&p.kind==="openai"?"":"· "+m.cap+" توکن"}</span>
    {m.stats&&<div>
      <p>۷ روز اخیر · {m.stats.calls} تلاش ثبت‌شده · موفقیت {m.stats.success_pct}٪ · میانگین {m.stats.mean_ms} میلی‌ثانیه</p>
      <p>توکن ورودی {m.stats.inputs} و خروجی {m.stats.outputs} در {m.stats.measured} پاسخ دارای آمار</p>
      <p>{m.stats.usd===null?"برآورد هزینه در دسترس نیست":
        "هزینه تخمینی "+m.stats.priced+" پاسخ دارای تعرفه · "+m.stats.usd+" دلار"}</p>
    </div>}
    {!supported&&<span>این سرویس از تبدیل صوت پشتیبانی نمی‌کند.</span>}
    {supported&&secure&&<>
      {m.result&&<span role="status">{results[m.result]||"خطای سرویس"} {m.latency!=null&&"· "+m.latency+" میلی‌ثانیه"}
        {m.result==="ok"&&!m.verified&&" · برای فعال‌سازی مجدد آزمون لازم است"}</span>}
      <form className="registry-priority" onSubmit={priority}>
        <label>اولویت جدید<input name="priority" type="number" min={1} max={999} required defaultValue={m.priority}/></label>
        <button>تغییر اولویت</button>
      </form>
      <button disabled={!p.active&&!p.candidate} onClick={()=>confirmAction("probe","یک "+sample+" به سرویس ارسال می‌شود و ممکن است هزینه داشته باشد. ادامه می‌دهید؟")}>
        آزمون {p.candidate?"کلید پیشنهادی":"اتصال"}
      </button>
      {(!m.enabled||p.candidate||p.quarantined)&&<button disabled={!m.verified} onClick={()=>confirmAction("enable",
        p.active&&p.candidate?"کلید قبلی همه مدل‌های این سرویس جایگزین و از پایگاه داده حذف شود؟":"مدل برای این مسیر فعال شود؟")}>
        {p.active&&p.candidate?"جایگزینی کلید و فعال‌سازی":"فعال‌سازی"}
      </button>}
      {m.enabled&&<button onClick={()=>confirmAction("disable","این مدل در مسیر انتخابی غیرفعال شود؟")}>غیرفعال‌سازی</button>}
    </>}
    {!m.enabled&&<button onClick={()=>confirmAction("remove_model","مدل از این مسیر حذف شود؟")}>حذف از مسیر</button>}
  </div>;
}
