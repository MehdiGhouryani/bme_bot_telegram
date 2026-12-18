"use client";

import {useEffect, useRef, useState} from "react";
import {MaintenanceMedia} from "./maintenance-media";
import {apiRequest} from "@/lib/api";

type Item={id:number;kind:string;text:string};
type Section={key:string;label:string;custom:boolean;revision:number;version:number;items:Item[]};
type Overview={uploads:boolean;enabled:boolean;version:number;sections:Section[]};
type Action="media"|"enable"|"disable"|"create"|"rename"|"remove"|"add"|"edit"|"delete"|"clear"|"up"|"down";
const endpoint="/admin/equipment/maintenance";

export function MaintenanceEditor({device,busy,onBusy}:{
  device:string;busy:boolean;onBusy:(value:boolean)=>void;
}){
  const [data,setData]=useState<Overview>();
  const [key,setKey]=useState("");
  const [draft,setDraft]=useState("");
  const [edit,setEdit]=useState<number>();
  const [message,setMessage]=useState("");
  const alive=useRef(true);
  const lock=useRef(false);
  const section=data?.sections.find(s=>s.key===key)??data?.sections[0];
  useEffect(()=>{
    alive.current=true;
    return ()=>{alive.current=false};
  },[]);

  async function load(){
    const next=await apiRequest<Overview>(endpoint+"?device="+encodeURIComponent(device),
      {signal:AbortSignal.timeout(15000)});
    if(alive.current){setData(next);setDraft("");setEdit(undefined)}
  }

  async function run(action?:Action,item?:number,upload?:string){
    if(lock.current||busy)return;
    const title=section?.label??"";
    let text=draft;
    if(action==="create"||action==="rename"){
      const value=window.prompt("نام بخش تعمیرات",action==="rename"?title:"");
      if(!value?.trim())return;
      text=value.trim();
    }
    if(action && !confirm(
      action==="clear"?"همه موارد بخش «"+title+"» پاک شوند؟":
      action==="delete"?"این مورد از تعمیرات حذف شود؟":
      action==="remove"?"بخش «"+title+"» حذف شود؟":
      "تغییر در تعمیرات این تجهیز ثبت شود؟"
    ))return;
    lock.current=true;
    onBusy(true);
    setMessage("در حال بررسی…");
    try{
      if(action&&section&&data){
        const expected=["enable","disable"].includes(action)?data.version:
          ["rename","remove"].includes(action)?section.version:section.revision;
        await apiRequest(endpoint,{method:"POST",signal:AbortSignal.timeout(20000),body:JSON.stringify({
          device,action,expected,key:section.key,item,upload,
          text:["create","rename","edit","add","media"].includes(action)?text:"",
          operation_id:crypto.randomUUID().replaceAll("-","")
        })});
      }
      await load();
      if(alive.current)setMessage(action?"تغییر ثبت شد.":"");
    }catch(error){
      if(alive.current)setMessage((error instanceof Error?error.message:"خطای ارتباط")+
        " پیش از تلاش مجدد، وضعیت را دوباره دریافت کنید.");
    }finally{
      lock.current=false;
      if(alive.current)onBusy(false);
    }
  }
  const kind=section?.items.find(i=>i.id===edit)?.kind;
  return <section aria-label="تعمیرات و نگهداری">
    <h3>تعمیرات و نگهداری</h3>
    <button disabled={busy} onClick={()=>void run()}>{data?"دریافت دوباره تعمیرات":"نمایش تعمیرات"}</button>
    <p role="status">{message}</p>
    {data&&section&&<fieldset disabled={busy}>
      <legend>نمایش در ربات · {data.enabled?"فعال":"غیرفعال"}</legend>
      <button onClick={()=>void run(data.enabled?"disable":"enable")}>{data.enabled?"غیرفعال کردن":"فعال کردن"}</button>
      <label>بخش تعمیرات<select value={section.key} onChange={e=>{
        setKey(e.target.value);setEdit(undefined);setDraft("");setMessage("");
      }}>{data.sections.map(s=><option key={s.key} value={s.key}>{s.label} ({s.items.length})</option>)}</select></label>
      <button onClick={()=>void run("create")}>بخش جدید</button>
      <button onClick={()=>void run("rename")}>تغییر نام بخش</button>
      {section.custom&&!section.items.length&&<button onClick={()=>void run("remove")}>حذف بخش خالی</button>}
      <ol>{section.items.map((row,i)=><li key={row.id}>
        <p style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>
          {row.kind==="photo"?"عکس · ":row.kind==="video"?"ویدیو · ":""}{row.text}
        </p>
        <button onClick={()=>{setEdit(row.id);setDraft(row.text)}}>ویرایش متن یا توضیح</button>
        <button disabled={!i} onClick={()=>void run("up",row.id)}>بالا</button>
        <button disabled={i===section.items.length-1} onClick={()=>void run("down",row.id)}>پایین</button>
        <button onClick={()=>void run("delete",row.id)}>حذف مورد</button>
      </li>)}</ol>
      {section.items.length>0&&<button onClick={()=>void run("clear")}>پاک کردن همه موارد این بخش</button>}
      <label>{edit?"ویرایش متن یا توضیح":"متن جدید یا توضیح رسانه"}<textarea rows={5} maxLength={4096}
        value={draft} onChange={e=>setDraft(e.target.value)}/></label>
      <button disabled={!draft.trim()} onClick={()=>void run(edit?"edit":"add",edit)}>{edit?"ذخیره ویرایش":"افزودن متن"}</button>
      {edit&&<button onClick={()=>{setDraft("");setEdit(undefined)}}>لغو ویرایش</button>}
      {data.uploads&&kind!=="text"?<MaintenanceMedia
        key={[section.key,section.revision,edit].join("-")} device={device} kind={kind}
        save={id=>run("media",edit,id)}/>:
        <p>برای ثبت رسانه، از مدیریت ربات یا بخش افزودن رسانه استفاده کنید.</p>}
    </fieldset>}
  </section>;
}
