"use strict";
i.d(t,{A:()=>Panel});
// Rendered inside the active UniFi Network native interface.
const React=i(602086),h=React.createElement,Button=i(997872).A,Input=i(206725).A;
// HIDDIFY_POLICIES_CORE_BEGIN
// Shared by the native and standalone panels; no UniFi internals are imported.
const HiddifyPolicies=(()=>{
 "use strict";
 const OWNER="hiddify-unifi-policy-batch",MAX_ROWS=5000,MAX_BATCH=500,MAX_JOURNAL=2*1024*1024,MAX_RESPONSE=4*1024*1024;
 const OPERATIONS=["assign","enable","disable","kill-on","kill-off"];
 const STATUSES=["not attempted","pending","applied","already applied","unverified","conflict","restored"];
 const fail=message=>{throw Error(message)};
 const id=value=>typeof value==="string"&&value.length>0&&value.length<=128&&/^[A-Za-z0-9_-]+$/.test(value);
 const validSite=value=>id(value)&&!["network","proxy"].includes(value.toLowerCase());
 const clone=value=>JSON.parse(JSON.stringify(value));
 function equal(a,b){
  const normalize=value=>Array.isArray(value)?value.map(normalize):value&&typeof value==="object"?Object.fromEntries(Object.keys(value).sort().map(key=>[key,normalize(value[key])])):value;
  return JSON.stringify(normalize(a))===JSON.stringify(normalize(b));
 }
 function site(pathname,hash=""){
  if(typeof pathname!=="string"||typeof hash!=="string"||pathname.length+hash.length>8192)fail("Cannot identify the active UniFi site.");
  const found=[...(hash+" "+pathname).matchAll(/(?:^|[\/# ])([A-Za-z0-9_-]+)\/settings\/vpn\/hiddify(?:[/?# ]|$)/g)].map(match=>match[1]);
  if(!found.length||new Set(found).size!==1||!validSite(found[0]))fail("Cannot identify the active UniFi site. Open its Hiddify VPN settings.");
  return found[0];
 }
 function siteFromURL(value,origin){
  if(typeof value!=="string"||value.length>8192||typeof origin!=="string")fail("A native UniFi site URL is required.");
  let url;
  try{url=new URL(value,origin)}catch{fail("Invalid native UniFi site URL.")}
  if(url.origin!==origin||url.username||url.password||/[\\\u0000-\u0020]/.test(value))fail("The native policy URL must use this UniFi console.");
  const found=[...(url.hash+" "+url.pathname).matchAll(/(?:^|[\/# ])([A-Za-z0-9_-]+)\/settings\//g)].map(match=>match[1]);
  if(!found.length||new Set(found).size!==1||!validSite(found[0]))fail("Cannot identify the native policy site.");
  return found[0];
 }
 function unwrap(value){
  const rows=Array.isArray(value)?value:Array.isArray(value?.data)?value.data:Array.isArray(value?.data?.data)?value.data.data:null;
  if(value?.meta?.rc==="error"||value?.data?.meta?.rc==="error")fail("UniFi rejected the request.");
  if(!rows||rows.length>MAX_ROWS||rows.some(row=>!row||typeof row!=="object"||Array.isArray(row)))fail("UniFi returned an unsupported policy inventory.");
  return rows;
 }
 function eligibility(route,operation="assign"){
  if(!route||typeof route!=="object"||Array.isArray(route)||!id(route._id))return "Unsupported policy identifier";
  if(route.attr_no_edit||route.no_edit)return "Protected by UniFi";
  if(!Array.isArray(route.target_devices)||typeof route.enabled!=="boolean"||typeof route.kill_switch_enabled!=="boolean"||!["INTERNET","DOMAIN","IP","REGION"].includes(route.matching_target))return "Unsupported policy format";
  if(!OPERATIONS.includes(operation))return "Unsupported action";
  if(operation==="assign"){
   if(route.next_hop)return "Explicit next-hop: edit this policy in UniFi";
   if(!id(route.network_id))return "Unknown current interface";
   if(route.interface||route.vpn_client_id)return "Additional interface fields: edit this policy in UniFi";
  }
  return "";
 }
 function plan(route,operation,target=""){
  const reason=eligibility(route,operation);if(reason)fail(reason);
  const next=clone(route);
  if(operation==="assign"){if(!id(target))fail("Select an enabled VPN profile.");next.network_id=target}
  else if(operation==="enable"||operation==="disable")next.enabled=operation==="enable";
  else next.kill_switch_enabled=operation==="kill-on";
  return next;
 }
 function destinations(networks){
  if(!Array.isArray(networks))return [];
  const counts=new Map();
  for(const network of networks)if(id(network?._id))counts.set(network._id,(counts.get(network._id)||0)+1);
  return networks.filter(network=>id(network?._id)&&counts.get(network._id)===1&&network.enabled===true&&network.purpose==="vpn-client");
 }
 function randomId(){
  const bytes=new Uint8Array(16);
  if(!globalThis.crypto?.getRandomValues)fail("Secure browser storage is unavailable.");
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes,value=>value.toString(16).padStart(2,"0")).join("");
 }
 function journalKey(siteValue){
  if(!validSite(siteValue))fail("A verified UniFi site is required.");
  return "hiddify-unifi:pbr:v1:"+siteValue;
 }
 function preview({site:siteValue,routes,networks,selected,operation,target=""}){
  journalKey(siteValue);
  if(!OPERATIONS.includes(operation)||!Array.isArray(selected)||selected.length>MAX_BATCH||selected.some(value=>!id(value))||new Set(selected).size!==selected.length)fail("Select supported policies and an action.");
  const list=unwrap(routes);
  if(operation==="assign"&&!destinations(networks).some(network=>network._id===target))fail("Select an enabled VPN profile.");
  const entries=selected.map(identifier=>{
   const matches=list.filter(route=>route._id===identifier);
   if(matches.length!==1)fail("Selection contains a missing or duplicate policy identifier.");
   const before=clone(matches[0]),after=plan(before,operation,target);
   return {before,after,status:"not attempted"};
  }).filter(entry=>!equal(entry.before,entry.after));
  const result={owner:OWNER,schema:1,id:randomId(),site:siteValue,operation,target:operation==="assign"?target:"",entries};
  if(JSON.stringify(result).length>MAX_JOURNAL)fail("This batch is too large to save safely. Select fewer policies.");
  return result;
 }
 function validateJournal(value,siteValue){
  try{
   const keys=["owner","schema","id","site","operation","target","entries"];
   if(!value||typeof value!=="object"||Array.isArray(value)||Object.keys(value).some(key=>!keys.includes(key))||Object.keys(value).length!==keys.length
      ||value.owner!==OWNER||value.schema!==1||typeof value.id!=="string"||!(/^[a-f0-9]{32}$/).test(value.id)||value.site!==siteValue||!validSite(value.site)
      ||!OPERATIONS.includes(value.operation)||!Array.isArray(value.entries)||!value.entries.length||value.entries.length>MAX_BATCH
      ||(value.operation==="assign"?!id(value.target):value.target!=="")||JSON.stringify(value).length>MAX_JOURNAL)throw Error();
   const seen=new Set();
   for(const entry of value.entries){
    if(!entry||typeof entry!=="object"||Array.isArray(entry)||Object.keys(entry).sort().join(",")!=="after,before,status"
       ||!STATUSES.includes(entry.status)||!id(entry.before?._id)||entry.after?._id!==entry.before._id||seen.has(entry.before._id)
       ||equal(entry.before,entry.after)||!equal(plan(entry.before,value.operation,value.target),entry.after))throw Error();
    seen.add(entry.before._id);
   }
   return clone(value);
  }catch{fail("Stored rollback information is invalid. Discard it explicitly before starting a new batch.")}
 }
 function completed(journal){return !!journal?.entries?.length&&journal.entries.every(entry=>["applied","already applied"].includes(entry.status))}
 function journalAfterRefresh(saved,routes){
  if(completed(saved)&&saved.entries.every(entry=>{const matches=routes.filter(route=>route._id===entry.after._id);return matches.length===1&&equal(matches[0],entry.after)}))return null;
  return saved;
 }
 const reset=()=>({search:"",source:"",selected:[],target:"",operation:"assign",preview:null});
 async function run({entries,read,write,persist,rollback=false,guard=()=>{}}){
  for(const entry of entries){
   guard();
   const from=rollback?entry.after:entry.before,to=rollback?entry.before:entry.after;
   const matches=(await read()).filter(route=>route._id===from._id);
   guard();
   if(matches.length!==1||!id(from._id)||from._id!==to._id){entry.status="conflict";persist();fail("Policy identifier is missing or ambiguous.")}
   const current=matches[0];
   if(equal(current,to)){entry.status=rollback?"restored":"already applied";persist();continue}
   if(!equal(current,from)){entry.status="conflict";persist();fail("A policy changed outside this batch. Refresh and review the journal.")}
   entry.status="pending";persist();
   try{
    guard();await write(to);
    const verified=(await read()).filter(route=>route._id===to._id);
    guard();
    if(verified.length!==1||!equal(verified[0],to))fail("Read-back differs from the requested policy.");
    entry.status=rollback?"restored":"applied";persist();
   }catch(error){entry.status="unverified";persist();throw error}
  }
 }
 function createClient(options){
  const siteValue=options.site,key=journalKey(siteValue),fetcher=options.fetch||globalThis.fetch?.bind(globalThis),storage=options.storage||globalThis.localStorage;
  const alive=options.alive||(()=>true),onJournal=options.onJournal||(()=>{}),locks=options.locks===undefined?globalThis.navigator?.locks:options.locks;
  const browserLocation=options.location||globalThis.location,origin=browserLocation?.origin;
  const currentSite=options.currentSite||(()=>{
   if(!browserLocation)return siteValue;
   if(browserLocation.pathname==="/proxy/network/hiddify-native/ui")return siteValue;
   return site(browserLocation.pathname,browserLocation.hash);
  });
  if(typeof fetcher!=="function"||!storage)fail("Policy requests and browser storage must be available.");
  let disposed=false,busy=false,csrf="",invalidRaw=null,invalidDescriptor=null;
  const controllers=new Set(),base="/proxy/network/v2/api/site/"+encodeURIComponent(siteValue)+"/trafficroutes";
  function active(){
   if(disposed||!alive())fail("Policy operation cancelled. Refresh to verify the native state.");
   if(currentSite()!==siteValue||browserLocation&&browserLocation.origin!==origin)fail("The active UniFi site changed. Reopen Policies.");
  }
  function getRaw(){try{return storage.getItem(key)}catch{fail("Browser rollback storage is unavailable. No further policies will be changed.")}}
  function notify(value){try{if(!disposed&&alive())onJournal(value?clone(value):null)}catch{}}
  function sameStored(raw){if(getRaw()!==raw)fail("Rollback information changed in another tab. Refresh before continuing.")}
  function loadStored(){
   const raw=getRaw();
   if(raw===null){invalidRaw=null;invalidDescriptor=null;return {raw,journal:null}}
   try{
    if(typeof raw!=="string"||raw.length>MAX_JOURNAL)throw Error();
    const journal=validateJournal(JSON.parse(raw),siteValue);
    invalidRaw=null;invalidDescriptor=null;return {raw,journal};
   }catch{
    if(raw!==invalidRaw||!invalidDescriptor){invalidRaw=raw;invalidDescriptor={invalid:true,id:randomId(),site:siteValue,entries:[],message:"Stored rollback information is invalid. Discard it explicitly before starting a new batch."}}
    return {raw,journal:clone(invalidDescriptor)};
   }
  }
  function storeJournal(journal,oldRaw){
   sameStored(oldRaw);
   const raw=JSON.stringify(validateJournal(journal,siteValue));
   try{storage.setItem(key,raw)}catch{fail("Could not save rollback information. No further policies will be changed.")}
   sameStored(raw);notify(journal);return raw;
  }
  function removeJournal(oldRaw){
   sameStored(oldRaw);
   try{storage.removeItem(key)}catch{fail("Could not clear rollback information. Refresh before continuing.")}
   notify(null);
  }
  async function request(url,body){
   active();
   const controller=new AbortController();controllers.add(controller);
   const timeout=setTimeout(()=>controller.abort(),body===undefined?15000:30000);
   try{
    const response=await fetcher(url,{credentials:"same-origin",cache:"no-store",method:body===undefined?"GET":"PUT",signal:controller.signal,
     headers:body===undefined?{Accept:"application/json"}:{Accept:"application/json","Content-Type":"application/json","X-CSRF-Token":csrf},
     ...(body===undefined?{}:{body:JSON.stringify(body)})});
    active();
    const token=response.headers.get("X-CSRF-Token");if(token)csrf=token;
    if(!response.ok)fail("UniFi API HTTP "+response.status+".");
    const length=response.headers.get("Content-Length");
    if(length&&Number(length)>MAX_RESPONSE)fail("UniFi response exceeds the policy inventory limit.");
    const text=await response.text();
    active();
    if(controller.signal.aborted)fail("Policy request was cancelled or timed out. Refresh to verify the native state.");
    if(text.length>MAX_RESPONSE)fail("UniFi response exceeds the policy inventory limit.");
    if(body!==undefined&&!text.trim())return null;
    let value;try{value=JSON.parse(text)}catch{fail("UniFi returned an invalid response.")}
    if(value?.meta?.rc==="error"||value?.data?.meta?.rc==="error")fail("UniFi rejected the request.");
    return value;
   }catch(error){
    if(controller.signal.aborted)fail("Policy request was cancelled or timed out. Refresh to verify the native state.");
    if(error instanceof TypeError)fail("Unable to reach UniFi. Refresh to verify the native state.");
    throw error;
   }finally{clearTimeout(timeout);controllers.delete(controller)}
  }
  const read=async()=>unwrap(await request(base));
  async function networks(){
   return unwrap(await request("/proxy/network/api/s/"+encodeURIComponent(siteValue)+"/rest/networkconf")).map(network=>({
    _id:typeof network._id==="string"?network._id:"",id:typeof network._id==="string"?network._id:"",
    name:typeof network.name==="string"?network.name:typeof network._id==="string"?network._id:"Unknown interface",
    enabled:network.enabled===true,purpose:typeof network.purpose==="string"?network.purpose:"",
   }));
  }
  async function result(routes,journal){
   let list=[],network_error="";
   try{list=await networks()}catch(error){active();network_error="VPN profile names and destinations are unavailable. Refresh before reassigning policies."}
   return {routes,networks:list,journal,network_error};
  }
  async function exclusive(action){
   active();if(busy)fail("Another policy operation is running.");busy=true;
   try{
    if(locks?.request)return await locks.request(key,{ifAvailable:true},async lock=>{if(!lock)fail("Another tab is changing policies. Wait and refresh.");active();return action()});
    return await action();
   }finally{busy=false}
  }
  async function refresh(){
   active();if(busy)fail("Wait for the current policy operation before refreshing.");
   const routes=await read(),stored=loadStored();
   let journal=stored.journal;
   if(journal&&!journal.invalid&&journalAfterRefresh(journal,routes)===null){
    // Take the mutation lock before clearing a completed journal: another tab
    // may still be finishing its final read-back.
    const clear=()=>{active();sameStored(stored.raw);removeJournal(stored.raw);journal=null};
    if(locks?.request)await locks.request(key,{ifAvailable:true},lock=>{if(lock)clear()});
    else clear();
   }
   notify(journal);
   return result(routes,journal);
  }
  async function mutate(value,rollback){
   return exclusive(async()=>{
    let journal=validateJournal(value,siteValue),stored=loadStored(),raw=stored.raw;
    if(rollback){
     if(!stored.journal||stored.journal.invalid||!equal(stored.journal,journal))fail("Rollback information changed. Refresh before restoring.");
    }else{
     if(stored.journal)fail("Restore or explicitly discard the existing rollback journal first.");
     if(journal.entries.some(entry=>entry.status!=="not attempted"))fail("Review a new batch before applying changes.");
    }
    const current=await read();
    if(!rollback){
     if(journal.operation==="assign"&&!destinations(await networks()).some(network=>network._id===journal.target))fail("The destination VPN is no longer enabled or available.");
     if(journal.entries.some(entry=>{const matches=current.filter(route=>route._id===entry.before._id);return matches.length!==1||!equal(matches[0],entry.before)}))fail("Policies changed since review. Refresh and review them again.");
    }
    if(!csrf){await request("/proxy/network/hiddify-native/api/state");if(!csrf)fail("No UniFi CSRF token is available. Refresh the page before changing policies.")}
    active();sameStored(raw);
    if(!rollback)raw=storeJournal(journal,raw);
    const guard=()=>{active();sameStored(raw)};
    const entries=rollback?journal.entries.slice().reverse().filter(entry=>!["not attempted","restored"].includes(entry.status)):journal.entries;
    try{
     await run({entries,read,write:route=>request(base+"/"+encodeURIComponent(route._id),route),
      persist:()=>{raw=storeJournal(journal,raw)},guard,rollback});
     const updated=await read();guard();
     if(entries.some(entry=>{const expected=rollback?entry.before:entry.after,matches=updated.filter(route=>route._id===expected._id);return matches.length!==1||!equal(matches[0],expected)}))fail("Final verification failed; rollback information has been retained.");
     removeJournal(raw);
     return result(updated,null);
    }catch(error){
     const saved=loadStored();notify(saved.journal);throw error;
    }
   });
  }
  async function discard(value){
   return exclusive(async()=>{
    const stored=loadStored();
    if(!stored.journal||!equal(stored.journal,value))fail("Rollback information changed. Refresh before discarding it.");
    active();removeJournal(stored.raw);invalidRaw=null;invalidDescriptor=null;
    return null;
   });
  }
  function dispose(){disposed=true;for(const controller of controllers)controller.abort();controllers.clear()}
  return {refresh,apply:value=>mutate(value,false),restore:value=>mutate(value,true),discard,dispose};
 }
 return {site,siteFromURL,id,equal,unwrap,eligibility,plan,destinations,preview,journalKey,validateJournal,journalAfterRefresh,completed,reset,run,createClient};
})();
// HIDDIFY_POLICIES_CORE_END
const API="/proxy/network/hiddify-native/api/";
const UI_VERSION="0.1.0-alpha.6-dev.3";
const STATES={disabled:"Stopped",stopped:"Stopped",connecting:"Connecting…",online:"Online",offline:"Offline",error:"Error",unavailable:"Unavailable",unbound:"Profile missing",creating:"Creating…",deleting:"Deleting…",conflict:"Needs attention"};
const message=error=>String(error?.message||"Unable to complete the operation.").replace(/https?:\/\/[^\s<>]+/gi,"[address hidden]");
const identified=row=>typeof row?.connection_id==="string"&&/^[a-f0-9]{32}$/.test(row.connection_id);
const POLICY_ACTIONS=[["assign","Reassign VPN"],["enable","Enable"],["disable","Disable"],["kill-on","Enable Kill Switch"],["kill-off","Disable Kill Switch"]];
const policyEmpty=site=>({site,routes:[],networks:[],network_error:"",ready:false,loading:false,search:"",source:"",selected:[],target:"",operation:"assign",preview:null,journal:null,confirm:null,error:"",feedback:""});
const policyName=route=>route.description||route.name||route._id||"Unnamed policy";
const policyWarning=operation=>({assign:"Selected traffic will use the destination VPN. Traffic may be interrupted.",enable:"Enabled rules will start routing their matching traffic.",disable:"Disabling a rule can send its traffic outside the VPN.","kill-on":"Traffic matched by these rules will be blocked if the VPN is unavailable.","kill-off":"Disabling Kill Switch can send traffic outside the VPN if it becomes unavailable."}[operation]+" Existing rule conditions are retained; only the listed field changes.");
function policyURL(value){
 if(typeof value!=="string"||!/^\/(?!\/)/.test(value)||/[\\\u0000-\u0020]/.test(value))return "";
 try{const url=new URL(value,location.origin);return url.origin===location.origin?url.pathname+url.search+url.hash:""}catch{return ""}
}
const CSS=`
[data-hid-panel]{font:inherit;color:inherit;padding:12px 20px 20px;font-size:13px;line-height:1.45;box-sizing:border-box}
[data-hid-panel] *{box-sizing:border-box}[data-hid-panel] h2{font-size:15px;margin:0;font-weight:600}[data-hid-panel] h3{font-size:13px;margin:0 0 12px;font-weight:600}
[data-hid-panel] .hid-muted,[data-hid-panel] .hid-note{font-size:12px;opacity:.65}[data-hid-panel] .hid-note{line-height:1.55;margin:10px 0}
[data-hid-panel] .hid-head,[data-hid-panel] .hid-card-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}[data-hid-panel] .hid-head{margin-bottom:16px}
[data-hid-panel] .hid-head p{margin:4px 0 0}[data-hid-panel] .hid-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
[data-hid-panel] .hid-tabs{display:flex;gap:20px;overflow-x:auto;border-bottom:1px solid var(--desktop-color-neutral-04,#dce1e6);margin-bottom:18px}
[data-hid-panel] .hid-tabs button{font:inherit;color:inherit;background:none;border:0;border-bottom:2px solid transparent;padding:0 0 9px;white-space:nowrap;cursor:pointer}
[data-hid-panel] .hid-tabs button[aria-selected=true]{color:var(--desktop-color-ublue-06,#006fff);border-bottom-color:currentColor}
[data-hid-panel] .hid-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:20px;max-width:1120px}[data-hid-panel] .hid-grid.editing{grid-template-columns:minmax(0,1fr) minmax(290px,380px)}
[data-hid-panel] .hid-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px;align-content:start}
[data-hid-panel] .hid-card,[data-hid-panel] .hid-editor,[data-hid-panel] .hid-section{border:1px solid var(--desktop-color-neutral-04,#dce1e6);border-radius:6px;padding:16px;min-width:0}
[data-hid-panel] .hid-card h3{margin:0;overflow-wrap:anywhere}[data-hid-panel] .hid-card .hid-actions{margin-top:16px}[data-hid-panel] .hid-editor{align-self:start}[data-hid-panel] .hid-editor .hid-card-head{margin-bottom:16px}
[data-hid-panel] .hid-field{margin:0 0 14px}[data-hid-panel] .hid-field label{display:block;font-weight:500;font-size:12px;margin-bottom:6px}
[data-hid-panel] .hid-field select{font:inherit;color:inherit;width:100%;min-height:34px;background:transparent;border:1px solid var(--desktop-color-neutral-05,#cfd5dc);border-radius:5px;padding:6px}
[data-hid-panel] .hid-check{display:flex;gap:8px;align-items:center;margin:14px 0;font-size:12px}[data-hid-panel] input[type=checkbox]{margin:0}
[data-hid-panel] .hid-info{display:grid;grid-template-columns:minmax(95px,1fr) minmax(0,1.5fr);gap:10px;font-size:12px;margin:16px 0 0}[data-hid-panel] .hid-info dt{opacity:.65}[data-hid-panel] .hid-info dd{margin:0;text-align:right;overflow-wrap:anywhere}
[data-hid-panel] .hid-status{display:inline-flex;align-items:center;gap:6px;font-size:12px;white-space:nowrap}[data-hid-panel] .hid-status:before{content:"";width:7px;height:7px;border-radius:50%;background:#a5adb5}[data-hid-panel] .hid-status.online:before{background:#27ae60}[data-hid-panel] .hid-status.offline:before,[data-hid-panel] .hid-status.error:before,[data-hid-panel] .hid-status.conflict:before{background:#d95656}[data-hid-panel] .hid-status.connecting:before,[data-hid-panel] .hid-status.creating:before{background:#dfaa33}
[data-hid-panel] .hid-alert{color:#d34b4b;overflow-wrap:anywhere;margin:12px 0}[data-hid-panel] .hid-feedback{font-size:12px;margin:12px 0;overflow-wrap:anywhere}[data-hid-panel] .hid-empty{text-align:center;padding:35px 20px;border:1px dashed var(--desktop-color-neutral-04,#dce1e6);border-radius:6px}
[data-hid-panel] .hid-table{width:100%;border-collapse:collapse;font:inherit}[data-hid-panel] .hid-table th{text-align:left;font-size:12px;font-weight:500;opacity:.65;padding:0 8px 10px}[data-hid-panel] .hid-table td{padding:10px 8px;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);overflow-wrap:anywhere}[data-hid-panel] .hid-stack{display:grid;gap:16px;max-width:980px}[data-hid-panel] .hid-policy{margin:10px 0;padding-top:10px;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6)}[data-hid-panel] a{color:var(--desktop-color-ublue-06,#006fff)}
[data-hid-panel] .hid-policy-workspace{max-width:1120px;gap:12px}[data-hid-panel] .hid-policy-tools{display:flex;align-items:end;gap:12px;flex-wrap:wrap}[data-hid-panel] .hid-policy-tools>.hid-field{flex:1;min-width:170px;margin:0}[data-hid-panel] .hid-policy-tools>button{margin-bottom:1px}[data-hid-panel] .hid-policy-tools input[type=text]{font:inherit;width:100%;min-height:34px;padding:6px;border:1px solid var(--desktop-color-neutral-05,#cfd5dc);border-radius:5px;color:inherit;background:transparent}[data-hid-panel] .hid-table-scroll{overflow:auto}[data-hid-panel] .hid-policy-table td{vertical-align:top}[data-hid-panel] .hid-policy-table th:first-child,[data-hid-panel] .hid-policy-table td:first-child{padding-left:0;width:28px}[data-hid-panel] .hid-policy-table small{display:block;font-size:11px;opacity:.65;margin-top:3px;max-width:340px}[data-hid-panel] .hid-policy-table td:nth-last-child(-n+2){white-space:nowrap}[data-hid-panel] .hid-policy-workspace .hid-actions{margin-top:16px}[data-hid-panel] .hid-policy-workspace>.hid-note,[data-hid-panel] .hid-policy-workspace>.hid-alert,[data-hid-panel] .hid-policy-workspace>.hid-feedback{margin:0}[data-hid-panel] .hid-policy-confirm{border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);padding-top:16px;margin-top:16px}[data-hid-panel] .hid-policy-journal{padding-left:20px;font-size:12px}[data-hid-panel] .hid-policy-journal li{padding:4px 0;overflow-wrap:anywhere}
@media(max-width:850px){[data-hid-panel]{padding:12px}[data-hid-panel] .hid-grid.editing{grid-template-columns:1fr}[data-hid-panel] .hid-editor{grid-row:1}[data-hid-panel] .hid-cards{grid-template-columns:1fr}}
`;
function Panel(){
 const [tab,setTab]=React.useState("connections"),[data,setData]=React.useState(null),[fresh,setFresh]=React.useState(false);
 const [error,setError]=React.useState(""),[readError,setReadError]=React.useState(""),[notice,setNotice]=React.useState(""),[busy,setBusy]=React.useState("");
 const [form,setForm]=React.useState(null),[endpoints,setEndpoints]=React.useState([]),[endpointBusy,setEndpointBusy]=React.useState(false);
 const [deletion,setDeletion]=React.useState(null),[policy,setPolicy]=React.useState(()=>policyEmpty(""));
 const [alias,setAlias]=React.useState(""),[url,setUrl]=React.useState("");
 const mounted=React.useRef(false),locked=React.useRef(false),apiState=React.useRef(null),freshState=React.useRef(false),csrf=React.useRef("");
 const reads=React.useRef(null),controllers=React.useRef(new Set()),endpointRead=React.useRef(null),endpointSeq=React.useRef(0);
 const policyState=React.useRef(policy),policyContext=React.useRef(null);
 const policyFeedbackRef=React.useRef(null),policyReviewRef=React.useRef(null),policyConfirmRef=React.useRef(null);
 const compatible=data?.version===UI_VERSION&&data?.mode==="native-connections";
 const available=fresh&&compatible&&data?.activation_supported===true&&data?.network_api_available===true;
 const rows=Array.isArray(data?.connections)?data.connections:[],subs=Array.isArray(data?.subscriptions)?data.subscriptions:[];
 const selected=form?.slot!=null?rows.find(row=>row.slot===form.slot):null;
 const editValid=!form||form.slot==null||identified(selected)&&selected.connection_id===form.connection_id;
 const policyLink=policyURL(data?.policy_editor_url);
 const btn=(label,action,primary=false,disabled=false)=>h(Button,{type:"button",variant:primary?"primary":"default",disabled:!!busy||disabled,onClick:action},label);
 const field=(label,control)=>h("div",{className:"hid-field"},h("label",null,label),control);
 const options=(items,placeholder)=>[h("option",{value:"",key:"empty"},placeholder),...items.map(item=>h("option",{key:item.value,value:item.value},item.label))];
 const details=items=>h("dl",{className:"hid-info"},...items.flatMap(([label,value])=>[h("dt",{key:label+"a"},label),h("dd",{key:label+"b"},value??"—")]));
 const rowState=row=>fresh?(STATES[row.state]||"Unavailable"):"Unavailable";
 function activePolicySite(){
  const advertised=apiState.current?.site,site=HiddifyPolicies.site(location.pathname||"",location.hash||"");
  if(!HiddifyPolicies.id(advertised)||site!==advertised)throw Error("Open Hiddify in the UniFi site managed by this installation before changing policies.");
  return site;
 }
 let policySite="";try{policySite=activePolicySite()}catch{}
 function changePolicies(patch){const next={...policyState.current,...patch};policyState.current=next;if(mounted.current)setPolicy(next)}
 function disposePolicies(){policyContext.current?.client?.dispose();policyContext.current=null}
 function getPolicyClient(){
  const site=activePolicySite();
  if(policyContext.current?.site===site&&policyContext.current.client)return policyContext.current;
  disposePolicies();
  if(policyState.current.site!==site)changePolicies({...policyEmpty(site),source:policyState.current.site?"":policyState.current.source});
  const context={site,client:null,loading:false};policyContext.current=context;
  try{
   let storage;try{storage=globalThis.localStorage;if(!storage)throw Error()}catch{throw Error("Browser rollback storage is unavailable. Allow site storage, then refresh Policies.")}
   context.client=HiddifyPolicies.createClient({site,fetch,storage,currentSite:activePolicySite,
   alive:()=>mounted.current&&policyContext.current===context,
   onJournal:journal=>changePolicies({journal,confirm:null})})}
  catch(exc){policyContext.current=null;throw exc}
  return context;
 }
 function policyReason(route,state=policyState.current){
  if(!HiddifyPolicies.id(route._id)||state.routes.filter(item=>item._id===route._id).length!==1)return "Unsupported or duplicate policy identifier";
  return HiddifyPolicies.eligibility(route,state.operation);
 }
 function networkName(id,state=policyState.current){
  const network=state.networks.find(item=>item._id===id),name=network?.name;
  return name?(state.networks.filter(item=>item.name===name).length>1?name+" ("+id+")":name):id||"Default / unknown";
 }
 async function loadPolicies(){
  if(!mounted.current||locked.current)return;
  let context;
  try{
   context=getPolicyClient();if(context.loading)return;context.loading=true;
   changePolicies({loading:true,ready:false,preview:null,confirm:null,error:"",feedback:"Loading policies…"});
   const result=await context.client.refresh();
   if(policyContext.current!==context||!mounted.current)return;
   const next={...policyState.current,...result};
   changePolicies({...result,ready:true,selected:next.selected.filter(id=>next.routes.some(route=>route._id===id&&!policyReason(route,next))),feedback:"Loaded "+result.routes.length+" policies"});
  }catch(exc){if(mounted.current&&(!context||policyContext.current===context))changePolicies({ready:false,preview:null,confirm:null,error:message(exc),feedback:""})}
  finally{if(context)context.loading=false;if(mounted.current&&(!context||policyContext.current===context))changePolicies({loading:false})}
 }
 function editPolicies(key,value){
  const current=policyState.current;if(locked.current||current.loading||current.preview)return;
  const patch={[key]:value,preview:null,confirm:null,error:"",feedback:""};
  if(key==="operation"){
   const next={...current,operation:value};patch.selected=current.selected.filter(id=>next.routes.some(route=>route._id===id&&!policyReason(route,next)));
   if(patch.selected.length!==current.selected.length)patch.feedback="Rules that do not support this action were deselected.";
  }
  changePolicies(patch);
 }
 function selectPolicy(id,checked){
  const current=policyState.current,route=current.routes.find(item=>item._id===id);
  if(locked.current||current.loading||current.preview||!route||policyReason(route))return;
  editPolicies("selected",checked?[...new Set([...current.selected,id])]:current.selected.filter(value=>value!==id));
 }
 function reviewPolicies(){
  const current=policyState.current;if(locked.current||!current.ready||current.loading||current.preview||current.journal)return;
  try{
   checkAPI("policies");if(activePolicySite()!==current.site)throw Error("The active UniFi site changed. Refresh policies.");
   const preview=HiddifyPolicies.preview({site:current.site,routes:current.routes,networks:current.networks,selected:current.selected,operation:current.operation,target:current.target});
   changePolicies({preview:preview.entries.length?preview:null,error:"",feedback:preview.entries.length?"":current.operation==="assign"?"All selected policies already use the selected VPN. Choose a different destination to reassign them.":"All selected policies already have the requested setting."});
  }catch(exc){changePolicies({error:message(exc),feedback:""})}
 }
 async function applyPolicies(restore=false){
  const current=policyState.current,context=policyContext.current;
  const plan=restore?current.confirm?.action==="restore"?current.confirm.journal:null:current.preview;
  if(locked.current||!current.ready||!context||!plan||plan.site!==context.site)return;
  try{checkAPI("policies");if(activePolicySite()!==context.site)throw Error("The active UniFi site changed. Refresh policies.")}
  catch(exc){changePolicies({preview:null,confirm:null,error:message(exc)});return}
  locked.current=true;setBusy(restore?"Restoring policy settings…":"Applying policy changes…");
  if(reads.current){reads.current.abort();reads.current=null}
  changePolicies({preview:null,confirm:null,error:"",feedback:""});
  try{
   const result=await (restore?context.client.restore(plan):context.client.apply(plan));
   if(mounted.current&&policyContext.current===context)changePolicies({...result,ready:true,search:"",source:"",selected:[],target:"",operation:"assign",feedback:restore?"Previous policy settings restored and verified.":"All selected changes applied and verified."});
  }catch(exc){
   if(mounted.current&&policyContext.current===context){
    changePolicies({error:"Stopped: "+message(exc),feedback:""});
    try{const result=await context.client.refresh();if(mounted.current&&policyContext.current===context)changePolicies({...result,ready:true})}
    catch{if(mounted.current&&policyContext.current===context)changePolicies({ready:false})}
   }
  }finally{locked.current=false;if(mounted.current){setBusy("");await refresh(true)}}
 }
 function confirmJournal(action){
  const current=policyState.current;if(locked.current||current.loading||!current.journal)return;
  changePolicies({confirm:{action,journal:current.journal},error:""});
 }
 async function discardJournal(){
  const current=policyState.current,context=policyContext.current;if(locked.current||current.confirm?.action!=="discard"||!context)return;
  locked.current=true;setBusy("Discarding rollback information…");
  try{await context.client.discard(current.confirm.journal);if(mounted.current&&policyContext.current===context)changePolicies({journal:null,confirm:null,error:"",feedback:"Rollback information discarded. No policies were changed."})}
  catch(exc){if(mounted.current&&policyContext.current===context)changePolicies({confirm:null,error:message(exc)})}
  finally{locked.current=false;if(mounted.current)setBusy("")}
 }
 function selectTab(value){
  if(locked.current)return;
  if(value!==tab){if(tab==="policies"){disposePolicies();changePolicies({ready:false,loading:false,preview:null,confirm:null})}setTab(value)}
  else if(value==="policies")loadPolicies();
 }
 function checkAPI(path){
  const current=apiState.current;
  if(!freshState.current||current?.version!==UI_VERSION||current?.mode!=="native-connections")throw Error("Refresh Hiddify after completing the application update before making changes.");
  if(path.startsWith("connections/")&&(current.activation_supported!==true||current.network_api_available!==true))throw Error("UniFi connection management is unavailable. Refresh the connection status and try again.");
 }
 async function request(path,payload,controller=new AbortController(),timeout=15000){
  controllers.current.add(controller);
  const timer=setTimeout(()=>controller.abort(),timeout);
  try{
   const response=await fetch(API+path,{method:payload===undefined?"GET":"POST",credentials:"same-origin",cache:"no-store",signal:controller.signal,
    ...(payload===undefined?{}:{headers:{"Content-Type":"application/json","X-CSRF-Token":csrf.current},body:JSON.stringify(payload)})});
   const body=await response.json();
   if(!response.ok)throw Error(body?.error||(response.status===403?"Your UniFi session has expired. Reopen Hiddify from Settings → VPN.":"Unable to complete the request."));
   if(!mounted.current||controller.signal.aborted)throw Error("Request cancelled.");
   const token=response.headers.get("X-CSRF-Token");if(token)csrf.current=token;
   return body;
  }finally{clearTimeout(timer);controllers.current.delete(controller)}
 }
 async function post(path,payload,controller){
  checkAPI(path);
  if(!csrf.current)throw Error("Your UniFi session has expired. Refresh the page.");
  return request(path,payload,controller,path.startsWith("connections/")?120000:30000);
 }
 async function refresh(force=false){
  if(!mounted.current||reads.current||locked.current&&!force)return;
  const controller=new AbortController();reads.current=controller;
  try{
   const body=await request("state",undefined,controller,10000);
   if(reads.current!==controller)return;
   apiState.current=body;freshState.current=true;setData(body);setFresh(true);setReadError("");
  }catch(exc){if(mounted.current&&reads.current===controller){freshState.current=false;setFresh(false);setReadError("Unable to refresh connection status. Check your UniFi session and refresh.")}}
  finally{if(reads.current===controller)reads.current=null}
 }
 async function operation(label,action){
  if(locked.current)return;
  locked.current=true;setBusy(label);setError("");setNotice("");
  if(reads.current){reads.current.abort();reads.current=null}
  try{await action()}catch(exc){if(mounted.current)setError(message(exc))}
  finally{locked.current=false;if(mounted.current){setBusy("");await refresh(true)}}
 }
 async function loadEndpoints(value){
  const seq=++endpointSeq.current;
  endpointRead.current?.abort();setEndpoints([]);setEndpointBusy(!!value);
  if(!value)return;
  const controller=new AbortController();endpointRead.current=controller;
  try{
   const body=await post("endpoints",{alias:value},controller);
   if(seq===endpointSeq.current&&mounted.current)setEndpoints((body.endpoints||[]).filter(item=>typeof item.id==="string"&&typeof item.name==="string"));
  }catch(exc){if(mounted.current&&seq===endpointSeq.current&&!controller.signal.aborted)setError(message(exc))}
  finally{if(mounted.current&&seq===endpointSeq.current)setEndpointBusy(false)}
 }
 function open(row=null){
  selectTab("connections");setError("");setNotice("");setDeletion(null);
  setForm(row?{slot:row.slot,connection_id:row.connection_id,name:row.name,alias:row.alias,endpoint_id:row.endpoint_id,enabled:row.enabled===true}:
   {slot:null,name:"",alias:"",endpoint_id:"",enabled:true});
  loadEndpoints(row?.alias||"");
 }
 function close(){endpointSeq.current++;endpointRead.current?.abort();setForm(null);setEndpointBusy(false)}
 function edit(key,value){setForm(current=>({...current,[key]:value}));setError("")}
 function chooseSubscription(value){setForm(current=>({...current,alias:value,endpoint_id:""}));loadEndpoints(value)}
 async function save(){
  if(form?.slot!=null&&!apiState.current?.connections?.some(row=>row.slot===form.slot&&identified(row)&&row.connection_id===form.connection_id)){setError("The connection changed. Review it before saving.");return}
  if(!form||!editValid||!form.name.trim()||!form.alias||!endpoints.some(item=>item.id===form.endpoint_id)){setError("Enter a connection name and choose a server from the selected subscription.");return}
  const payload={name:form.name.trim(),alias:form.alias,endpoint_id:form.endpoint_id,enabled:form.enabled};
  if(form.slot!=null){payload.slot=form.slot;payload.connection_id=form.connection_id}
  await operation(form.slot==null?"Creating connection…":"Saving connection…",async()=>{
   await post(form.slot==null?"connections/create":"connections/update",payload);
   close();setNotice(payload.slot==null?"Connection saved. Its native profile and status update here. Choose a UniFi policy after creation.":"Connection changes saved. Status will update as they are applied.");
  });
 }
 async function toggle(selected){
  const row=apiState.current?.connections?.find(item=>item.slot===selected.slot&&identified(item)&&item.connection_id===selected.connection_id);
  if(!row){setError("The connection changed. Refresh and review its status.");return}
  await operation(row.enabled?"Stopping "+row.name+"…":"Connecting "+row.name+"…",async()=>{
   await post("connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled:!row.enabled});
   setNotice(row.enabled?"Stop requested. UniFi policies retain their configured Kill Switch behavior.":"Connection requested. Status will update after the server is checked.");
  });
 }
 async function remove(){
  const row=apiState.current?.connections?.find(item=>item.slot===deletion?.slot&&identified(item)&&item.connection_id===deletion?.connection_id);
  if(!row){setError("The connection changed. Review it before deleting.");return}
  if(row.policies_available===false){setError("Policy assignments are unavailable. Refresh before deleting this connection.");return}
  if(row.policies?.length){setError("Reassign or remove this connection's UniFi policies before deleting it.");return}
  await operation("Deleting "+row.name+"…",async()=>{
   await post("connections/delete",{slot:row.slot,connection_id:row.connection_id});setDeletion(null);
   if(form?.slot===row.slot)close();
   setNotice("Deletion requested. The connection disappears after UniFi finishes removing its profile.");
  });
 }
 React.useEffect(()=>{
  mounted.current=true;refresh();const timer=setInterval(()=>refresh(),3000);
  return()=>{mounted.current=false;clearInterval(timer);endpointSeq.current++;disposePolicies();for(const controller of controllers.current)controller.abort();controllers.current.clear()};
 },[]);
 React.useEffect(()=>{
  if(tab!=="policies")return;
  loadPolicies();return()=>disposePolicies();
 },[tab,policySite]);
 React.useEffect(()=>{
  if(tab!=="policies")return;
  const target=policy.confirm?policyConfirmRef.current:policy.preview?policyReviewRef.current:policy.error||policy.feedback&&!policy.feedback.startsWith("Loaded ")&&policy.feedback!=="Loading policies…"?policyFeedbackRef.current:null;
  target?.scrollIntoView?.({block:"nearest",behavior:"smooth"});
 },[tab,policy.preview,policy.confirm,policy.error,policy.feedback]);
 const formReady=form&&form.name.trim()&&form.alias&&endpoints.some(item=>item.id===form.endpoint_id)&&editValid&&!endpointBusy;
 const editor=form&&h("aside",{className:"hid-editor","aria-label":form.slot==null?"Add connection":"Edit connection"},
  h("div",{className:"hid-card-head"},h("h3",null,form.slot==null?"Add connection":"Edit connection"),btn("Close",close)),
  !editValid&&h("p",{className:"hid-alert"},"This native connection is no longer available. Close the editor and refresh."),
  field("Connection name",h(Input,{"aria-label":"Connection name",value:form.name,maxLength:64,disabled:!!busy,onChange:event=>edit("name",event?.target?event.target.value:String(event))})),
  field("Subscription",h("select",{value:form.alias,disabled:!!busy,onChange:event=>chooseSubscription(event.target.value)},options(subs.map(item=>({value:item.alias,label:item.alias})),"Select a subscription"))),
  field("Server",h("select",{value:form.endpoint_id,disabled:!!busy||endpointBusy||!form.alias,onChange:event=>edit("endpoint_id",event.target.value)},
   options(endpoints.map(item=>({value:item.id,label:item.name+" · "+item.protocol})),endpointBusy?"Loading servers…":"Select a server"),
   form.endpoint_id&&!endpoints.some(item=>item.id===form.endpoint_id)&&h("option",{value:form.endpoint_id},"Saved server unavailable · choose another"))),
  !subs.length&&h("p",{className:"hid-note"},"Add a subscription to choose a server."," ",btn("Add a subscription",()=>selectTab("subscriptions"))),
  h("label",{className:"hid-check"},h("input",{type:"checkbox",checked:form.enabled,disabled:!!busy,onChange:event=>edit("enabled",event.target.checked)}),"Enable connection"),
  h("p",{className:"hid-note"},"Devices and networks use this connection only after you assign a UniFi policy. You can manage policies separately after creation."),
  h("div",{className:"hid-actions"},btn("Cancel",close),btn(form.slot==null?"Create connection":"Save changes",save,true,!available||!formReady)));
 const cards=rows.map(row=>h("article",{key:row.slot,className:"hid-card","data-connection":row.slot},
  h("div",{className:"hid-card-head"},h("h3",null,row.name),h("span",{className:"hid-status "+(fresh?row.state:"unavailable"),role:"status"},rowState(row))),
  details([["Server",row.endpoint_name||"Unavailable"],["Subscription",row.alias],["Protocol",row.protocol],["Public IP",fresh&&row.state==="online"?row.public_ip||"—":"—"],["Latency",fresh&&row.state==="online"&&Number.isFinite(row.latency_ms)?row.latency_ms+" ms":"—"]]),
  row.message&&h("p",{className:"hid-note"},message({message:row.message})),
  h("div",{className:"hid-actions"},
   btn(row.enabled?"Stop":"Connect",()=>toggle(row),!row.enabled,!available||!identified(row)||!row.network_id||["creating","deleting"].includes(row.state)),
   btn("Edit",()=>open(row),false,!available||!identified(row)||["creating","deleting"].includes(row.state)),
   btn("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{changePolicies({source:row.network_id||"",search:"",preview:null,confirm:null});selectTab("policies")}),
   btn("Delete",()=>{setDeletion({slot:row.slot,connection_id:row.connection_id,name:row.name});setError("")},false,!available||!identified(row)))));
 const deleteRow=deletion&&rows.find(row=>row.slot===deletion.slot&&identified(row)&&row.connection_id===deletion.connection_id);
 const deleteDialog=deletion&&h("section",{className:"hid-section",role:"alertdialog","aria-label":"Delete connection"},
  h("h3",null,"Delete "+deletion.name+"?"),h("p",{className:"hid-note"},"This removes the saved connection and its native UniFi VPN profile. The subscription is retained."),
  !deleteRow?h("p",{className:"hid-alert"},"The connection changed. Close this confirmation and review the current list."):
   deleteRow.policies_available===false?h("p",{className:"hid-alert"},"Policy assignments are unavailable. Refresh before deleting this connection."):
   deleteRow.policies?.length?h("p",{className:"hid-alert"},"Reassign or remove its UniFi policies before deleting this connection."):null,
  h("div",{className:"hid-actions"},btn("Cancel deletion",()=>setDeletion(null)),btn("Delete connection",remove,true,!available||!deleteRow||deleteRow.policies_available===false||!!deleteRow.policies?.length)));
 const connections=h("div",{className:"hid-stack",style:{maxWidth:1120}},deleteDialog,
  h("div",{className:"hid-grid"+(form?" editing":"")},rows.length?h("div",{className:"hid-cards"},cards):h("div",{className:"hid-empty"},
   h("h3",null,data?"Your first connection":"Loading connections…"),h("p",{className:"hid-note"},"Add a subscription, then choose a server. Hiddify creates a native UniFi VPN profile for each saved connection."),
   btn(subs.length?"Choose a server":"Add a subscription",()=>subs.length?open():selectTab("subscriptions"),true,!fresh||!compatible)),editor));
 const subscriptions=h("div",{className:"hid-stack"},
  h("section",{className:"hid-section"},h("h3",null,"Subscriptions"),subs.length?h("table",{className:"hid-table"},
   h("thead",null,h("tr",null,...["Name","Servers","Updated",""].map(label=>h("th",{key:label},label)))),
   h("tbody",null,...subs.map(item=>h("tr",{key:item.alias},h("td",null,item.alias),h("td",null,item.count),h("td",null,item.updated_utc?new Date(item.updated_utc).toLocaleString():"—"),
    h("td",null,btn("Refresh servers",()=>operation("Refreshing servers…",async()=>{await post("subscription/refresh",{alias:item.alias});if(form?.alias===item.alias)await loadEndpoints(item.alias);setNotice("Subscription refreshed.")}),false,!fresh||!compatible)))))):
   h("p",{className:"hid-note"},"No subscriptions yet.")),
  h("section",{className:"hid-section"},h("h3",null,"Add a subscription"),
   field("Subscription name",h(Input,{"aria-label":"Subscription name",value:alias,maxLength:48,disabled:!!busy,onChange:event=>setAlias(event?.target?event.target.value:String(event))})),
   field("HTTPS subscription URL",h(Input,{"aria-label":"HTTPS subscription URL",type:"password",value:url,autoComplete:"off",disabled:!!busy,onChange:event=>setUrl(event?.target?event.target.value:String(event))})),
   h("p",{className:"hid-note"},"Your subscription URL and credentials are stored privately on the gateway."),
   btn("Add subscription",()=>operation("Importing subscription…",async()=>{const result=await post("subscription/add",{alias:alias.trim(),url:url.trim()});setUrl("");setAlias("");setNotice((result.count??"Subscription")+" servers imported. Add a connection to choose a server.")}),true,!fresh||!compatible||!alias.trim()||!url.trim())));
 const policyVisible=policy.routes.filter(route=>(!policy.source||route.network_id===policy.source)&&[policyName(route),networkName(route.network_id)].join(" ").toLowerCase().includes(policy.search.toLowerCase()));
 const policyWritable=policy.routes.filter(route=>!policyReason(route)),visibleWritable=policyVisible.filter(route=>!policyReason(route));
 const policyDestinations=HiddifyPolicies.destinations(policy.networks);
 const policyAvailable=policy.ready&&fresh&&compatible&&policySite===policy.site&&!!policySite;
 const policyDisabled=!!busy||policy.loading||!policyAvailable||!!policy.preview;
 const selectVisiblePolicies=()=>{
  const ids=visibleWritable.map(route=>route._id),current=policyState.current;
  editPolicies("selected",ids.every(id=>current.selected.includes(id))?current.selected.filter(id=>!ids.includes(id)):[...new Set([...current.selected,...ids])]);
 };
 const changeSummary=(entry,operation)=>operation==="assign"?["Interface",networkName(entry.before.network_id),networkName(entry.after.network_id)]:operation==="enable"||operation==="disable"?["Status",entry.before.enabled?"Enabled":"Disabled",entry.after.enabled?"Enabled":"Disabled"]:["Kill Switch",entry.before.kill_switch_enabled?"On":"Off",entry.after.kill_switch_enabled?"On":"Off"];
 const policies=h("div",{className:"hid-stack hid-policy-workspace"},
  h("div",null,h("h3",null,"Policy-based routing"),h("p",{className:"hid-note"},"Manage native UniFi traffic routes. Create rules and edit their traffic conditions in UniFi Settings → Policy-Based Routing."),policyLink&&h("a",{href:policyLink},"Open UniFi policy editor")),
  h("div",{className:"hid-policy-tools"},
   field("Search",h("input",{type:"text",value:policy.search,placeholder:"Search policies",disabled:policyDisabled,onChange:event=>editPolicies("search",event.target.value)})),
   field("Current interface",h("select",{value:policy.source,disabled:policyDisabled,onChange:event=>editPolicies("source",event.target.value)},options([...new Set([...policy.routes.map(route=>route.network_id),policy.source].filter(Boolean))].map(id=>({value:id,label:networkName(id)})),"All interfaces"))),
   btn(policy.loading?"Refreshing policies…":"Refresh policies",loadPolicies,false,policy.loading||!!policy.preview)),
  h("div",{ref:policyFeedbackRef},policy.error&&h("p",{className:"hid-alert",role:"alert"},policy.error),
   policy.network_error&&h("p",{className:"hid-alert",role:"alert"},"VPN interface inventory unavailable: "+policy.network_error),
   policy.feedback&&h("p",{className:"hid-feedback",role:"status"},policy.feedback)),
  h("div",{className:"hid-table-scroll"},h("table",{className:"hid-table hid-policy-table"},
   h("thead",null,h("tr",null,h("th",null,h("input",{type:"checkbox","aria-label":"Select visible policies",checked:visibleWritable.length>0&&visibleWritable.every(route=>policy.selected.includes(route._id)),disabled:policyDisabled||!visibleWritable.length,onChange:selectVisiblePolicies})),...["Policy","Interface","Status","Kill Switch"].map(label=>h("th",{key:label},label)))),
   h("tbody",null,...policyVisible.map((route,index)=>{const reason=policyReason(route);return h("tr",{key:route._id+"-"+index,"data-policy":route._id},
    h("td",null,h("input",{type:"checkbox","aria-label":"Select "+policyName(route),checked:!reason&&policy.selected.includes(route._id),disabled:policyDisabled||!!reason,title:reason,onChange:event=>selectPolicy(route._id,event.target.checked)})),
    h("td",null,policyName(route),reason&&h("small",null,"Read-only: "+reason)),h("td",null,networkName(route.network_id)),h("td",null,typeof route.enabled==="boolean"?route.enabled?"Enabled":"Disabled":"Unavailable"),h("td",null,typeof route.kill_switch_enabled==="boolean"?route.kill_switch_enabled?"On":"Off":"Unavailable"))})))),
  !policyVisible.length&&h("p",{className:"hid-note"},policy.ready?policy.routes.length?"No matching policies.":"No native policies yet. Create a traffic route in UniFi Settings → Policy-Based Routing, then refresh.":policy.loading?"Loading native policies…":"Policies are unavailable. Refresh to retry."),
  h("p",{className:"hid-note",role:"status"},policy.selected.length+" selected · "+policy.selected.filter(id=>!policyVisible.some(route=>route._id===id)).length+" hidden by filters · "+(policy.routes.length-policyWritable.length)+" read-only"),
  h("div",{className:"hid-policy-tools"},
   field("Action",h("select",{value:policy.operation,disabled:policyDisabled,onChange:event=>editPolicies("operation",event.target.value)},...POLICY_ACTIONS.map(([value,label])=>h("option",{key:value,value},label)))),
   policy.operation==="assign"&&field("Destination VPN",h("select",{value:policy.target,disabled:policyDisabled,onChange:event=>editPolicies("target",event.target.value)},options(policyDestinations.map(network=>({value:network._id,label:network.name+(rows.some(row=>row.network_id===network._id)?" (Hiddify)":"")})),"Select VPN"),policy.target&&!policyDestinations.some(network=>network._id===policy.target)&&h("option",{value:policy.target},"Selected VPN unavailable"))),
   btn("Review changes",reviewPolicies,true,policyDisabled||!policy.selected.length||!!policy.journal||policy.operation==="assign"&&!policyDestinations.some(network=>network._id===policy.target))),
  policy.preview&&h("section",{className:"hid-section",ref:policyReviewRef,"aria-label":"Review policy changes"},h("h3",null,"Confirm "+policy.preview.entries.length+" changes"),h("p",{className:"hid-note"},policyWarning(policy.preview.operation)),
   h("div",{className:"hid-table-scroll"},h("table",{className:"hid-table"},h("thead",null,h("tr",null,...["Policy","Field","Current","After applying"].map(label=>h("th",{key:label},label)))),
    h("tbody",null,...policy.preview.entries.map(entry=>h("tr",{key:entry.before._id},h("td",null,policyName(entry.before)),...changeSummary(entry,policy.preview.operation).map((value,index)=>h("td",{key:index},value))))))),
   h("div",{className:"hid-actions"},btn("Cancel review",()=>changePolicies({preview:null,error:"",feedback:""})),btn("Apply changes",()=>applyPolicies(),true,!policyAvailable))),
  policy.journal&&h("section",{className:"hid-section","aria-label":"Rollback journal"},h("h3",null,"Rollback journal"),
   h("p",{className:"hid-note"},policy.journal.invalid?policy.journal.message:"An incomplete or unverified batch is saved in this browser. Restoration stops if a rule has changed independently."),
   h("ul",{className:"hid-policy-journal"},...policy.journal.entries.map((entry,index)=>h("li",{key:index},policyName(entry.before)+" — "+entry.status))),
   h("div",{className:"hid-actions"},btn("Restore previous settings",()=>confirmJournal("restore"),true,!policyAvailable||policy.loading||!!policy.journal.invalid),btn("Discard journal",()=>confirmJournal("discard"),false,policy.loading||policySite!==policy.site)),
   policy.confirm&&h("div",{className:"hid-policy-confirm",ref:policyConfirmRef,role:"alertdialog","aria-label":policy.confirm.action==="restore"?"Restore previous policy settings":"Discard rollback journal"},
    h("h3",null,policy.confirm.action==="restore"?"Restore previous settings?":"Discard rollback information?"),
    h("p",{className:"hid-note"},policy.confirm.action==="restore"?"Restore the policies in this journal to their previous settings. Traffic may be interrupted. Independently changed rules will not be overwritten.":"This removes the saved recovery information from this browser. No policy settings will be changed."),
    h("div",{className:"hid-actions"},btn("Cancel",()=>changePolicies({confirm:null})),btn(policy.confirm.action==="restore"?"Confirm restore":"Confirm discard",()=>policy.confirm.action==="restore"?applyPolicies(true):discardJournal(),true,policy.confirm.action==="restore"&&!policyAvailable)))));
 const diagnostics=h("section",{className:"hid-section",style:{maxWidth:720}},h("h3",null,"Diagnostics"),
  details([["Interface version",UI_VERSION],["Backend version",data?.version],["UniFi API",data?.network_api_available?"Available":"Unavailable"],["Native interface",data?.native_ui?.state||"Unavailable"],["Status updates",fresh?"Current · every 3 seconds":"Unavailable"]]),
  h("p",{className:"hid-note"},"Connection health and policy assignments are shown in Connections and Policies."));
 return h("div",{"data-hid-panel":""},h("style",null,CSS),
  h("div",{className:"hid-head"},h("div",null,h("h2",null,"Hiddify Client"),h("p",{className:"hid-muted"},"Native VPN connections")),
   h("div",{className:"hid-actions"},btn("Refresh",()=>tab==="policies"?loadPolicies():refresh(),false,tab==="policies"&&(policy.loading||!!policy.preview)),btn("Add connection",()=>open(),true,!available))),
  h("div",{className:"hid-tabs",role:"tablist","aria-label":"Hiddify"},["connections","subscriptions","policies","diagnostics"].map(value=>h("button",{key:value,type:"button",role:"tab","aria-selected":tab===value,disabled:!!busy,onClick:()=>selectTab(value)},value[0].toUpperCase()+value.slice(1)))),
  data&&!compatible&&h("p",{className:"hid-alert",role:"alert"},"The interface and backend need the same application update. Complete the update and reload this page."),
  readError&&h("p",{className:"hid-alert",role:"alert"},readError),error&&h("p",{className:"hid-alert",role:"alert"},error),
  (busy||notice)&&h("p",{className:"hid-feedback",role:"status"},busy||notice),
  tab==="connections"?connections:tab==="subscriptions"?subscriptions:tab==="policies"?policies:diagnostics);
}
