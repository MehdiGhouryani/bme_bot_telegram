"use client";

import {useEffect, useState} from "react";
import {apiRequest} from "@/lib/api";

type Ticket={ticket_id:number;state:string;buyer:number;created:number;updated:number;updated_by:number};
type Notice={outbox_id:number;state:string;attempts:number};
type Data={tickets:Ticket[];outbox:Notice[]};
const states:Record<string,string>={pending:"در انتظار",leased:"در حال بررسی",done:"ثبت‌شده",review:"نیازمند بررسی"};

export default function Support({code,version,onChanged}:{code:string;version:number;onChanged:()=>void}){
  const [data,setData]=useState<Data>();const [error,setError]=useState("");const [busy,setBusy]=useState(false);
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{const abort=new AbortController();
    apiRequest<Data>(`/admin/shop/orders/${encodeURIComponent(code)}/support`,{signal:abort.signal})
      .then(result=>{setData(result);setError("")}).catch(()=>{if(!abort.signal.aborted)setError("اطلاعات پشتیبانی بارگذاری نشد.")});
    return()=>abort.abort();
  },[code,version,refresh]);
  async function close(id:number){if(!confirm("درخواست پشتیبانی آزمایشی بسته شود؟"))return;
    setBusy(true);setError("");try{await apiRequest(`/admin/shop/tickets/${id}/close`,{method:"POST"});setRefresh(x=>x+1);onChanged()}
    catch(e){setError(e instanceof Error?e.message:"درخواست بسته نشد.")}finally{setBusy(false)}
  }
  return <section aria-label="پشتیبانی و اعلان آزمایشی"><h3>درخواست‌های پشتیبانی</h3>
    {error&&<p role="alert">{error}</p>}{!data?<p>در حال بارگذاری…</p>:<>
      {data.tickets.length===0?<p>درخواستی ثبت نشده است.</p>:<ul>{data.tickets.map(t=><li key={t.ticket_id}>
        درخواست {t.ticket_id} · {t.state==="open"?"باز":"بسته"} · کاربر {t.buyer} · آخرین اقدام {t.updated_by}
        {t.state==="open"&&<button disabled={busy} onClick={()=>void close(t.ticket_id)}>بستن درخواست</button>}
      </li>)}</ul>}
      <h3>صف اعلان آزمایشی</h3><p>این صف به پیام‌رسان متصل نیست.</p>
      {data.outbox.length===0?<p>اعلانی ثبت نشده است.</p>:<ul>{data.outbox.map(n=><li key={n.outbox_id}>اعلان {n.outbox_id} · {states[n.state]||n.state} · تلاش {n.attempts}</li>)}</ul>}
    </>}
  </section>;
}
