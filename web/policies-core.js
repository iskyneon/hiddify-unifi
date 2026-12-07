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
