"use client";

import Image from "next/image";
import {useEffect, useRef, useState} from "react";
import {apiRequest} from "@/lib/api";

type Progress={status:string;kind?:"photo"|"video"};

export function MaintenanceMedia({device,kind,save}:{
  device:string;kind?:string;save:(id:string)=>Promise<void>;
}){
  const [file,setFile]=useState<File>();
  const [url,setUrl]=useState("");
  const [ticket,setTicket]=useState("");
  const [ready,setReady]=useState(false);
  const [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef(true);
  useEffect(()=>{
    active.current=true;
    return ()=>{active.current=false};
  },[]);
  useEffect(()=>{
    if(!file)return;
    const link=URL.createObjectURL(file);
    void Promise.resolve().then(()=>setUrl(link));
    return ()=>URL.revokeObjectURL(link);
  },[file]);

  async function check(key:string){
    const path="/admin/equipment/maintenance/media?device="+encodeURIComponent(device)+"&key="+key;
    const result=await apiRequest<Progress>(path,{signal:AbortSignal.timeout(15000)});
    if(!active.current)return;
    if(result.status==="ready"){
      setReady(true);
      setStatus("فایل در تلگرام آماده است. برای ثبت نهایی، بخش و توضیح را بررسی کنید.");
    }else if(["expired","unknown"].includes(result.status)){
      setStatus("نتیجه انتقال مشخص نیست یا مهلت تمام شده است. پیام خصوصی ربات را بررسی کنید.");
    }else setStatus("در انتظار پردازش ربات. چند ثانیه دیگر وضعیت را بررسی کنید.");
  }
  async function stage(){
    if(!file||busy)return;
    if(!confirm("این فایل برای دریافت شناسه رسانه به گفت‌وگوی خصوصی شما با ربات فرستاده شود؟"))return;
    const key=crypto.randomUUID().replaceAll("-","");
    setBusy(true);setTicket(key);setStatus("در حال انتقال…");
    try{
      await apiRequest("/admin/equipment/maintenance/media?device="+encodeURIComponent(device)+"&key="+key,{
        method:"POST",body:file,headers:{"Content-Type":file.type},signal:AbortSignal.timeout(45000),
      });
      if(active.current)await check(key);
    }catch(error){setStatus(error instanceof Error?error.message:"نتیجه انتقال نامشخص است.")}
    finally{setBusy(false)}
  }
  return <fieldset disabled={busy}>
    <legend>{kind?"جایگزینی رسانه با همان نوع":"افزودن رسانه"}</legend>
    <label>عکس JPEG یا PNG، ویدیوی MP4 با کدک H.264 تا ۸ مگابایت
      <input type="file" accept={kind==="photo"?"image/jpeg,image/png":kind==="video"?"video/mp4":"image/jpeg,image/png,video/mp4"}
        onChange={e=>{
          setTicket("");setReady(false);setStatus("");setUrl("");
          const value=e.target.files?.[0];
          if(value&&(value.size>8*1024*1024||!["image/jpeg","image/png","video/mp4"].includes(value.type))){
            setStatus("نوع یا حجم فایل پشتیبانی نمی‌شود.");setFile(undefined);return;
          }
          setFile(value);
        }}/>
    </label>
    {file&&url&&(file.type==="video/mp4"?
      <video style={{maxWidth:"100%"}} src={url} controls muted aria-label="پیش‌نمایش ویدیو"/>:
      <Image src={url} unoptimized alt="پیش‌نمایش رسانه تعمیرات" width={280} height={200} style={{maxWidth:"100%",height:"auto"}}/>)}
    {file&&!ticket&&<button onClick={()=>void stage()}>ارسال خصوصی به حساب خودم</button>}
    {ticket&&!ready&&<button onClick={()=>void check(ticket).catch(()=>setStatus("دریافت وضعیت ممکن نشد."))}>بررسی وضعیت رسانه</button>}
    {ticket&&ready&&<button onClick={()=>void save(ticket)}>ثبت رسانه و توضیح در تعمیرات</button>}
    <p role="status">{status}</p>
  </fieldset>;
}
