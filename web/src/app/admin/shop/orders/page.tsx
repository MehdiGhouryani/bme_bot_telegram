"use client";

import Link from "next/link";
import {useCallback,useEffect,useState} from "react";
import {apiRequest} from "@/lib/api";
import {getWebSession} from "@/lib/telegram-session";
import "../shop.css";
import Support from "./support";
import Reviews from "./reviews";

type Event={event_id:number;actor:number;action:string;created:number;payload:Record<string,string|number>;idempotency_key:string};
type Order={code:string;buyer_id:number;plan:string;created:number;quote_expires:number;accepted:number;snapshot:{title:string;toman:number;rial:number;price:string;rate:number;observed:number;source:string};status:string;available_actions:string[];events:Event[]};
type Listing={items:Order[];total:number;page:number;page_size:number;has_more:boolean};
type Report={orders:number;open:number;delivered:number;refunds:number;test_paid_toman:number;test_refunded_toman:number;currency:string;warning:string};
type TicketQueue={items:{ticket_id:number;code:string;buyer:number;created:number}[];has_more:boolean};
const labels:Record<string,string>={order_created:"ثبت سفارش آزمایشی",test_payment_recorded:"ثبت پرداخت ساختگی",test_payment_verified:"تطبیق پرداخت ساختگی",payment_rejected:"رد پرداخت ساختگی",test_delivered:"تحویل ساختگی",warranty_opened:"ثبت درخواست ضمانت",warranty_resolved:"رسیدگی ضمانت",test_refund_requested:"درخواست استرداد ساختگی",test_refund_approved:"تأیید استرداد ساختگی",order_cancelled:"لغو سفارش"};
const actions:Record<string,string>={record_test_payment:"ثبت پرداخت ساختگی",verify_test_payment:"تطبیق پرداخت ساختگی",reject_test_payment:"رد پرداخت ساختگی",mark_test_delivered:"ثبت تحویل ساختگی",open_warranty:"ثبت درخواست ضمانت",resolve_warranty:"رسیدگی به ضمانت",request_test_refund:"درخواست استرداد ساختگی",approve_test_refund:"تأیید استرداد ساختگی",cancel:"لغو سفارش"};

export default function Orders(){
  const [list,setList]=useState<Listing>();const [report,setReport]=useState<Report>();
  const [detail,setDetail]=useState<Order>();const [q,setQ]=useState("");const [query,setQuery]=useState("");
  const [state,setState]=useState("all");const [page,setPage]=useState(0);const [error,setError]=useState("");const [busy,setBusy]=useState(false);
  const [method,setMethod]=useState<"test_card"|"test_crypto">("test_card");const [note,setNote]=useState("");
  const [tickets,setTickets]=useState<TicketQueue>();const [ticketPage,setTicketPage]=useState(0);
  const [ticketRevision,setTicketRevision]=useState(0);
  useEffect(()=>{const abort=new AbortController();const clear=()=>{abort.abort();setTickets(undefined)};
    window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
    apiRequest<TicketQueue>(`/admin/shop/tickets?page=${ticketPage}`,{signal:abort.signal})
      .then(setTickets).catch(()=>{if(!abort.signal.aborted)setError("صف پشتیبانی بارگذاری نشد.")});
    return()=>{abort.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear)};},[ticketPage,detail,ticketRevision]);
  const refresh=useCallback(async()=>{
    const [rows,summary]=await Promise.all([
      apiRequest<Listing>(`/admin/shop/orders?q=${encodeURIComponent(query)}&state=${state}&page=${page}`),
      apiRequest<Report>("/admin/shop/orders/report")]);
    setList(rows);setReport(summary);
    if(detail){const selected=rows.items.find(x=>x.code===detail.code);if(selected)setDetail(selected);}
  },[query,state,page,detail]);
  useEffect(()=>{const abort=new AbortController();let alive=true;
    function clear(){alive=false;abort.abort();setList(undefined);setDetail(undefined);setTickets(undefined);setError("نشست تغییر کرد. دوباره وارد شوید.");}
    window.addEventListener("studentsbme:session-expired",clear);window.addEventListener("studentsbme:auth-changed",clear);
    getWebSession().then(()=>Promise.all([apiRequest<Listing>(`/admin/shop/orders?q=${encodeURIComponent(query)}&state=${state}&page=${page}`,{signal:abort.signal}),apiRequest<Report>("/admin/shop/orders/report",{signal:abort.signal})]))
      .then(([rows,summary])=>{if(alive){setList(rows);setReport(summary);}}).catch(()=>{if(alive)setError("دسترسی ندارید یا دفتر سفارش آماده نیست.");});
    return()=>{alive=false;abort.abort();window.removeEventListener("studentsbme:session-expired",clear);window.removeEventListener("studentsbme:auth-changed",clear);};
  },[page,query,state]);
  async function reload(){setBusy(true);setError("");try{await refresh()}catch(e){setError(e instanceof Error?e.message:"خطا")}finally{setBusy(false)}}
  async function open(code:string){setBusy(true);setError("");try{setDetail(await apiRequest<Order>(`/admin/shop/orders/${encodeURIComponent(code)}`))}catch(e){setError(e instanceof Error?e.message:"سفارش باز نشد")}finally{setBusy(false)}}
  async function act(action:string){
    if(!detail)return;
    const needsNote=["record_test_payment","reject_test_payment","resolve_warranty"].includes(action);
    if(needsNote&&!note.trim()){setError("برای ثبت این اقدام، یادداشت را وارد کنید.");return;}
    if(action==="record_test_payment"&&!(["test_card","test_crypto"].includes(method)))return;
    if(!confirm(`${actions[action]} · ${detail.code}\nحالت شبیه‌سازی`))return;
    setBusy(true);setError("");
    try{
      const saved=await apiRequest<Order>(`/admin/shop/orders/${encodeURIComponent(detail.code)}/actions`,{method:"POST",body:JSON.stringify({action,idempotency_key:crypto.randomUUID().replaceAll("-",""),method:action==="record_test_payment"?method:null,reference:action==="record_test_payment"?`TEST-${crypto.randomUUID().slice(0,12)}`:"",note:needsNote?note.trim():""})});
      setDetail(saved);setNote("");await reload();
    }catch(e){setError(e instanceof Error?e.message:"عملیات ثبت نشد. سفارش را دوباره بخوانید.")}
    finally{setBusy(false)}
  }
  async function search(event:React.FormEvent){event.preventDefault();setQuery(q.trim());setPage(0);setDetail(undefined);}
  return <main className="container shop orders" aria-busy={busy}>
    <Link href="/admin/shop">بازگشت به مدیریت فروشگاه</Link><h1>میز سفارش‌ها</h1>
    <p role="note">این دفتر فقط سفارش‌های آزمایشی را نشان می‌دهد. پرداخت، تحویل و استرداد واقعی انجام نمی‌شود.</p>
    {report&&<section aria-label="گزارش آزمایشی"><h2>خلاصه · {report.currency}</h2><p>{report.warning}</p><div className="order-summary"><span>کل سفارش‌ها {report.orders}</span><span>باز {report.open}</span><span>تحویل آزمایشی {report.delivered}</span><span>استرداد آزمایشی {report.refunds}</span><span>دریافتی شبیه‌سازی‌شده {report.test_paid_toman.toLocaleString("fa-IR")}</span><span>برگشتی شبیه‌سازی‌شده {report.test_refunded_toman.toLocaleString("fa-IR")}</span></div></section>}
    <Reviews open={open} changed={()=>setTicketRevision(x=>x+1)}/>
    <section aria-label="صف پشتیبانی"><h2>درخواست‌های باز پشتیبانی</h2>{!tickets?<p>در حال بارگذاری…</p>:tickets.items.length===0?<p>درخواست بازی وجود ندارد.</p>:<ul>{tickets.items.map(t=><li key={t.ticket_id}><button onClick={()=>void open(t.code)}>{t.code}</button> · درخواست {t.ticket_id} · کاربر {t.buyer}</li>)}</ul>}
      <nav aria-label="صفحه‌بندی پشتیبانی"><button disabled={!ticketPage} onClick={()=>setTicketPage(x=>x-1)}>قبلی</button><span> صفحه {ticketPage+1} </span><button disabled={!tickets?.has_more} onClick={()=>setTicketPage(x=>x+1)}>بعدی</button></nav>
    </section>
    <form className="order-filters" onSubmit={search}><label>جست‌وجو بر اساس کد، شناسه عددی خریدار یا عنوان<input value={q} maxLength={80} onChange={e=>setQ(e.target.value)}/></label><label>وضعیت<select value={state} onChange={e=>{setState(e.target.value);setPage(0)}}>{[["all","همه"],["open","باز"],["paid","پرداخت ساختگی"],["delivered","تحویل"],["refund","استرداد"],["closed","بسته"]].map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label><button>جست‌وجو</button><button type="button" onClick={reload}>تازه‌سازی</button></form>
    {error&&<p role="alert">{error}</p>}
    {!list?<p role="status">در حال بارگذاری…</p>:list.items.length===0?<p>سفارشی برای این فیلتر نیست.</p>:<div className="order-table-wrap"><table><thead><tr><th>کد</th><th>خریدار</th><th>طرح</th><th>مبلغ آزمایشی</th><th>وضعیت</th><th>تاریخ</th></tr></thead><tbody>{list.items.map(o=><tr key={o.code} aria-selected={detail?.code===o.code} onClick={()=>void open(o.code)}><td><button className="link-button">{o.code}</button></td><td dir="ltr">{o.buyer_id}</td><td>{o.snapshot.title}</td><td>{o.snapshot.toman.toLocaleString("fa-IR")} تومان</td><td>{o.status}</td><td>{new Date(o.accepted*1000).toLocaleString("fa-IR")}</td></tr>)}</tbody></table></div>}
    <nav className="order-pages" aria-label="صفحه‌بندی"><button disabled={!page||busy} onClick={()=>setPage(Math.max(0,page-1))}>قبلی</button><span>صفحه {page+1} · {list?.total??0} سفارش</span><button disabled={!list?.has_more||busy} onClick={()=>setPage(page+1)}>بعدی</button></nav>
    {detail&&<section className="order-detail"><h2>{detail.code} · {detail.status}</h2><dl><dt>خریدار</dt><dd dir="ltr">{detail.buyer_id}</dd><dt>طرح</dt><dd>{detail.snapshot.title} · {detail.plan}</dd><dt>مبلغ ثابت‌شده</dt><dd>{detail.snapshot.toman.toLocaleString("fa-IR")} تومان · {detail.snapshot.rial.toLocaleString("fa-IR")} ریال</dd><dt>نرخ و زمان</dt><dd>{detail.snapshot.rate.toLocaleString("fa-IR")} تومان · {new Date(detail.snapshot.observed*1000).toLocaleString("fa-IR")}</dd><dt>روش و مرجع</dt><dd>{detail.events.filter(e=>e.action==="test_payment_recorded").map(e=>`${e.payload.method_label} · ${e.payload.reference}`).join("، ")||"ثبت نشده"}</dd></dl>
      <h3>اقدامات مجاز · صرفاً آزمایشی</h3>
      {detail.available_actions.some(a=>["record_test_payment","reject_test_payment","resolve_warranty"].includes(a))&&<label>یادداشت عملیات آزمایشی
        <textarea value={note} maxLength={300} onChange={e=>setNote(e.target.value)}/></label>}
      {detail.available_actions.includes("record_test_payment")&&<label>روش پرداخت ساختگی
        <select value={method} onChange={e=>setMethod(e.target.value as "test_card"|"test_crypto")}><option value="test_card">کارت ساختگی</option><option value="test_crypto">رمزارز ساختگی</option></select></label>}
      <div className="order-actions">{detail.available_actions.map(a=><button key={a} disabled={busy||(["record_test_payment","reject_test_payment","resolve_warranty"].includes(a)&&!note.trim())} onClick={()=>void act(a)}>{actions[a]||a}</button>)}</div>
      <h3>سابقه ممیزی</h3><ol>{detail.events.map(e=><li key={e.event_id}>{labels[e.action]||e.action} · شناسه مدیر/کاربر {e.actor} · {new Date(e.created*1000).toLocaleString("fa-IR")} {e.payload.note&&`· ${e.payload.note}`} {e.payload.reference&&`· ${e.payload.reference}`}</li>)}</ol>
      <Support key={detail.code} code={detail.code} version={detail.events.length+ticketRevision} onChanged={()=>setTicketRevision(x=>x+1)}/>
    </section>}
  </main>;
}
