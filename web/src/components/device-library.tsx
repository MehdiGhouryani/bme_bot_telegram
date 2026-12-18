"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { equipmentVisuals } from "@/lib/equipment-visuals";
import {currentAccount, libraryEvent as event, libraryStatus, savedItems, syncBookmarks} from "@/lib/library-account";
import type { EquipmentSummary } from "@/lib/api";

type Device = Pick<EquipmentSummary, "id" | "label">;
type Shelf = "saved" | "recent";

const key = (s: Shelf) => "bme.library.v1." + s + (currentAccount() ? "."+currentAccount() : "");
const useAccount=()=>useSyncExternalStore(subscribe,currentAccount,()=>undefined);
const useStatus=()=>useSyncExternalStore(subscribe,libraryStatus,()=>"pending");

export function feedback() {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  try { navigator.vibrate?.(12); } catch { /* Optional on mobile. */ }
}

export function nameOf({id, label}: Device) {
  if (id === "xray") return "رادیوگرافی";
  if (id === "ct_scan") return "سی‌تی اسکن";
  return label.replace(/\s*\([^)]*[A-Za-z][^)]*\)\s*/g, " ").trim() || label;
}

function read(s: Shelf) {
  if(currentAccount()===undefined)return "[]";
  if(s==="saved" && currentAccount())return savedItems();
  try { return localStorage.getItem(key(s)) || "[]"; } catch { return "[]"; }
}

function parse(raw: string): Device[] {
  try {
    const list = JSON.parse(raw);
    return Array.isArray(list) ? list.filter(d => d && Object.hasOwn(equipmentVisuals, d.id)
      && typeof d.id === "string" && typeof d.label === "string") : [];
  } catch { return []; }
}

function write(s: Shelf, devices: Device[]) {
  if(currentAccount()===undefined || (s==="saved" && currentAccount()))return false;
  try {
    localStorage.setItem(key(s), JSON.stringify(devices));
    window.dispatchEvent(new Event(event));
    return true;
  } catch { return false; }
}

function subscribe(update: () => void) {
  window.addEventListener(event, update);
  window.addEventListener("storage", update);
  return () => {
    window.removeEventListener(event, update);
    window.removeEventListener("storage", update);
  };
}

function useShelf(s: Shelf) {
  return parse(useSyncExternalStore(subscribe, () => read(s), () => "[]"));
}

export function DeviceArt({id, size = 32}: {id:string; size?:number}) {
  const visual = equipmentVisuals[id];
  return <svg aria-hidden="true" viewBox="0 0 32 32" width={size} height={size} fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
    <path d={visual?.path ?? "M5 7h22v18H5zM9 16h14m-7-7v14"} />
  </svg>;
}

function Bookmark({device}: {device:Device}) {
  const account=useAccount();
  const status=useStatus();
  const saved = useShelf("saved");
  const active = saved.some(d => d.id === device.id);
  const [failed, setFailed] = useState(false);
  return <>
    <button className="keep-device" type="button" aria-label={"ذخیره " + nameOf(device)} aria-pressed={active}
      disabled={account===undefined || status==="pending"}
      onClick={async () => {
        const {id, label} = device;
        if(account){
          setFailed(!await syncBookmarks(status==="failed"?undefined:{device:id,saved:!active}));
          return;
        }
        const list = parse(read("saved")).filter(d => d.id !== id);
        if (!active) list.unshift({id, label});
        setFailed(!write("saved", list));
        feedback();
      }}>
      <svg aria-hidden="true" width="21" height="23" viewBox="0 0 24 24" fill={active ? "currentColor" : "none"}>
        <path d="M6 3h12a1 1 0 0 1 1 1v17l-7-5-7 5V4a1 1 0 0 1 1-1Z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round"/>
      </svg>
    </button>
    {failed && <small role="alert">ذخیره تأیید نشد. فهرست را دوباره بررسی کن.</small>}
  </>;
}

export function DeviceCard({item, suffix}: {item:EquipmentSummary; suffix:string}) {
  const [failed, setFailed] = useState(false);
  const visual = equipmentVisuals[item.id];
  const id = encodeURIComponent(item.id);
  return <div className="device-tile">
    <Link href={"/equipment/" + id + suffix} prefetch={false} className="equipment-card">
      <span className="device-photo" aria-hidden="true" data-device-icon={visual ? item.id : "fallback"}>
        {!failed && <Image src={"/api/v1/equipment/" + id + "/image"} alt="" width={240} height={180}
          loading="lazy" unoptimized onError={() => setFailed(true)} />}
        <DeviceArt id={item.id} size={62}/>
      </span>
      <div className="equipment-card-copy">
        <h3>{nameOf(item)}</h3>
        <span className="equipment-card-id" lang="en" dir="ltr">{visual?.english ?? item.id.replaceAll("_", " ")}</span>
        <span className="equipment-card-category">{item.category_path.at(-1)}</span>
      </div>
    </Link>
    <Bookmark device={item}/>
  </div>;
}

export function LibraryBar({device, backHref = "/equipment"}: {device?: Device; backHref?:string}) {
  const [shelf, setShelf] = useState<Shelf>("saved");
  const items = useShelf(shelf);
  const account=useAccount();
  const status=useStatus();
  const dialog = useRef<HTMLDialogElement>(null);
  const id = device?.id, label = device?.label;
  useEffect(() => {
    if (account!==undefined && id && label) write("recent", [{id, label}, ...parse(read("recent")).filter(d => d.id !== id)].slice(0,12));
  }, [id, label, account]);

  function open(s: Shelf) {
    if(s==="saved" && account)void syncBookmarks();
    setShelf(s);
    dialog.current?.showModal();
    feedback();
  }
  return <>
    <nav aria-label="میانبرهای کتابخانه" className="library-bar">
      {device ? <><Link href={backHref}>فهرست</Link><Bookmark device={device}/></> :
        <button type="button" onClick={() => document.getElementById("device-query")?.focus()}>جست‌وجو ↑</button>}
      <button type="button" onClick={() => open("saved")}>علاقه‌مندی‌ها</button>
      <button type="button" onClick={() => open("recent")}>اخیر</button>
      {device && <a href="#device-top" aria-label="بالای صفحه">↑</a>}
    </nav>
    <dialog ref={dialog} className="library-sheet" aria-labelledby="shelf-name">
      <div className="sheet-head"><h2 id="shelf-name">{shelf === "saved" ? "علاقه‌مندی‌ها" : "بازدیدهای اخیر"}</h2>
        <button className="button button-outline" onClick={() => dialog.current?.close()}>بستن</button>
      </div>
      <p>{account && shelf==="saved"?"نشانک‌ها با حساب تلگرام تو همگام می‌شوند.":"این فهرست فقط در همین مرورگر ذخیره می‌شود."}</p>
      {account && shelf==="saved" && status==="failed" &&
        <button type="button" onClick={()=>void syncBookmarks()}>همگام‌سازی ناموفق بود، تلاش دوباره</button>}
      {!items.length && <p>{shelf === "saved" ? "برای ذخیره، نشانک روی کارت دستگاه را بزن." : "هنوز دستگاهی مشاهده نکرده‌ای."}</p>}
      {items.map(d => <div key={d.id} className="shelf-item">
        <Link prefetch={false} onClick={() => dialog.current?.close()} href={"/equipment/" + encodeURIComponent(d.id) + backHref.slice("/equipment".length)}>
          <DeviceArt id={d.id}/>{nameOf(d)}
        </Link>
        {shelf === "saved" && <Bookmark device={d}/>}
      </div>)}
      {shelf === "recent" && items.length > 0 &&
        <button className="button button-outline" onClick={() => write("recent", [])}>پاک کردن بازدیدها</button>}
    </dialog>
  </>;
}
