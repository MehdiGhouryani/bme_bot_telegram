"use client";

import {useSyncExternalStore} from "react";

function subscribe(update:()=>void){
  window.addEventListener("offline",update);
  window.addEventListener("online",update);
  return ()=>{
    window.removeEventListener("offline",update);
    window.removeEventListener("online",update);
  };
}

export function ConnectionStatus(){
  const online=useSyncExternalStore(subscribe,()=>navigator.onLine,()=>true);
  if(online)return null;
  return <div role="status" style={{padding:"0.65rem 1rem",textAlign:"center",background:"#713500",color:"white"}}>
    ارتباط اینترنت قطع است. بعد از اتصال، وضعیت آخرین درخواست را پیش از ارسال دوباره بررسی کن.
  </div>;
}
