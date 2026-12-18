import {apiRequest, ApiError, type EquipmentSummary} from "./api";

type Result = {account:number;items:Pick<EquipmentSummary,"id"|"label">[]};
export const libraryEvent = "bme:library";
export const announce = () => window.dispatchEvent(new Event(libraryEvent));
let account:number|null|undefined;
let saved="[]";
let pending=false;
let failed=false;
let generation=0;
export const currentAccount=()=>account;
export const savedItems=()=>saved;
export const libraryStatus=()=>pending?"pending":failed?"failed":"ready";

export function setLibraryAccount(next:number|null|undefined){
  generation++;
  account=next;
  saved="[]";
  failed=false;
  pending=false;
  announce();
  if(next)void syncBookmarks();
}

export async function syncBookmarks(change?:{device:string;saved:boolean}){
  if(!account || pending)return false;
  const version=generation;
  pending=true;
  announce();
  try{
    const data=await apiRequest<Result>("/bookmarks",{
      method:change?"POST":"GET",
      body:change?JSON.stringify({...change,account}):undefined,
      signal:AbortSignal.timeout(12000),
    });
    if(version!==generation)return false;
    if(data.account!==account){
      window.dispatchEvent(new Event("studentsbme:auth-changed"));
      return false;
    }
    saved=JSON.stringify(data.items);
    failed=false;
    return true;
  }catch(error){
    if(version===generation){
      failed=true;
      if(error instanceof ApiError && [401,403,409].includes(error.status)){
        window.dispatchEvent(new Event("studentsbme:session-expired"));
      }
    }
    return false;
  }finally{
    if(version===generation){pending=false;announce()}
  }
}
