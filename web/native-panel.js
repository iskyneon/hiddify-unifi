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
const UI_VERSION="0.3.5";
const STATES={disabled:"Stopped",stopped:"Stopped",connecting:"Connecting…",online:"Online",failover:"Failover",offline:"Offline",error:"Error",unavailable:"Unavailable",unbound:"Profile missing",creating:"Creating…",deleting:"Deleting…",conflict:"Needs attention"};
const HISTORY_STATES={online:"Online",failover:"Failover",offline:"Offline",disabled:"Disabled",unknown:"No data"};
const JOB_ACTIVE=["queued","running","cancelling"];
const selectionActive=job=>JOB_ACTIVE.includes(job?.state);
const selectionMatches=(job,row)=>!!row?.connection_id&&(job?.connection_id||job?.result?.connection_id)===row.connection_id;
const selectionTitle=job=>({completed:"Server selection completed",cancelled:"Server selection cancelled",failed:"Server selection failed",cancelling:"Cancelling server selection…"}[job?.state]||({queued:"Waiting to select a server…",selecting:"Selecting a server…",applying:"Applying connection…"}[job?.phase])||"Preparing server selection…");
const actionId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),value=>value.toString(16).padStart(2,"0")).join("");
const compatibleEndpoint=endpoint=>endpoint?.compatible!==false;
const displaySubscription=item=>item.name||item.alias;
function endpointProtocol(endpoint){
 const names={vless:"VLESS",vmess:"VMess",trojan:"Trojan",shadowsocks:"Shadowsocks",shadowsocksr:"ShadowsocksR",hysteria:"Hysteria",hysteria2:"Hysteria 2",tuic:"TUIC",socks:"SOCKS",http:"HTTP",ssh:"SSH",anytls:"AnyTLS",snell:"Snell",mieru:"Mieru",wireguard:"WireGuard",naive:"Naive",shadowtls:"ShadowTLS",ws:"WS",xhttp:"XHTTP",grpc:"gRPC",httpupgrade:"HTTPUpgrade",quic:"QUIC",tcp:"TCP",udp:"UDP",tls:"TLS",reality:"REALITY"};
 const optional=(value,omitted)=>typeof value==="string"&&!omitted.includes(value.toLowerCase())?value:"";
 return [endpoint?.protocol,optional(endpoint?.transport,["unknown","default"]),optional(endpoint?.security,["unknown","none"])].filter(value=>typeof value==="string"&&value).map(value=>names[value.toLowerCase()]||value).join(" · ")||"Unknown";
}
function diagnosticRecheck(job,subscriptions){
 if(!job)return "";
 if(!job.subscription_revision)return "These saved results need rechecking — run Test servers again.";
 return subscriptions.find(item=>item.alias===job.alias)?.revision===job.subscription_revision?"":"Subscription changed — run Test servers again.";
}
const timeText=stamp=>Number.isFinite(stamp)?new Date(stamp*1000).toLocaleString():"—";
function timelineSegments(start,end,segments){
 if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start)return [];
 const result=[];let cursor=start;
 for(const segment of (Array.isArray(segments)?segments:[]).slice().sort((a,b)=>a.start-b.start)){
  if(!Number.isFinite(segment.start)||!Number.isFinite(segment.end))continue;
  const left=Math.max(cursor,start,segment.start),right=Math.min(end,segment.end);if(right<=left)continue;
  if(left>cursor)result.push({start:cursor,end:left,state:"unknown"});
  result.push({start:left,end:right,state:HISTORY_STATES[segment.state]?segment.state:"unknown"});cursor=right;
 }
 if(cursor<end)result.push({start:cursor,end,state:"unknown"});return result;
}
const latencyClock=stamp=>new Date(stamp*1000).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",second:"2-digit"});
function latencySeries(history,connectionId){
 const series=history?.connections?.find(item=>item.connection_id===connectionId)?.latency;
 if(!Number.isFinite(series?.start)||!Number.isFinite(series?.end)||series.end<=series.start)return null;
 const seen=new Set(),samples=(Array.isArray(series.points)?series.points:[]).filter(point=>{
  if(!Number.isFinite(point?.timestamp)||point.timestamp<series.start||point.timestamp>series.end||seen.has(point.timestamp))return false;
  seen.add(point.timestamp);return true;
 }).sort((a,b)=>a.timestamp-b.timestamp).slice(-100);
 const measured=samples.filter(point=>Number.isFinite(point.latency_ms)&&point.latency_ms>=0);
 const ceiling=Math.max(10,Math.ceil(Math.max(0,...measured.map(point=>point.latency_ms))*1.25/10)*10),points=[],runs=[];
 let previous=null;
 for(const sample of samples){
  if(!Number.isFinite(sample.latency_ms)||sample.latency_ms<0){previous=null;continue}
  const point={...sample,x:600*(sample.timestamp-series.start)/(series.end-series.start),y:45-42*sample.latency_ms/ceiling};points.push(point);
  if(previous&&Number.isFinite(series.gap_seconds)&&series.gap_seconds>0&&sample.timestamp-previous.timestamp<=series.gap_seconds)runs.at(-1).push(point);
  else runs.push([point]);
  previous=point;
 }
 return {start:series.start,end:series.end,ceiling,points,runs};
}
function rankedResults(job){
 const order={healthy:0,checking:1,queued:2,failed:3,skipped:4,cancelled:5};
 return (job?.results||[]).slice().sort((a,b)=>(order[a.state]??9)-(order[b.state]??9)||(a.state==="healthy"?(Number.isFinite(a.latency_ms)?a.latency_ms:Infinity)-(Number.isFinite(b.latency_ms)?b.latency_ms:Infinity):0)||String(a.name).localeCompare(String(b.name)));
}
function settingsValues(draft){
 const result={...draft};for(const key of ["health_interval","health_timeout","failure_threshold","failover_cooldown"])result[key]=Number(result[key]);
 const limits={health_interval:[5,120],health_timeout:[2,30],failure_threshold:[1,10],failover_cooldown:[15,600]};
 for(const [key,[low,high]] of Object.entries(limits))if(!Number.isInteger(result[key])||result[key]<low||result[key]>high)throw Error("Enter valid monitoring values within the displayed ranges.");
 if(result.health_timeout>result.health_interval)throw Error("The timeout must not exceed the check interval.");
 let url;try{url=new URL(result.health_url)}catch{throw Error("Enter a valid HTTPS health check URL.")}
 if(url.protocol!=="https:"||url.username||url.password)throw Error("Enter an HTTPS health check URL without credentials.");return result;
}
function subscriptionAlias(name,subscriptions){
 const base=name.toLowerCase().replace(/[^a-z0-9_-]+/g,"-").replace(/^[^a-z0-9]+|[-_]+$/g,"").slice(0,40)||"subscription";
 let value=base,index=2;while(subscriptions.some(item=>item.alias===value))value=base+"-"+index++;return value;
}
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
[data-hid-panel] .hid-latency{margin:12px 0 14px}[data-hid-panel] .hid-latency-head{display:flex;justify-content:space-between;gap:10px;font-size:12px;margin-bottom:8px}[data-hid-panel] .hid-latency-value{color:var(--desktop-color-ublue-06,#006fff);font-variant-numeric:tabular-nums}[data-hid-panel] .hid-latency-plot{display:grid;grid-template-columns:44px minmax(0,1fr);gap:6px}[data-hid-panel] .hid-latency-y{height:48px;display:flex;flex-direction:column;justify-content:space-between;align-items:end;font-size:10px;opacity:.6;line-height:1;font-variant-numeric:tabular-nums}[data-hid-panel] .hid-latency-drawing{position:relative;min-width:0}[data-hid-panel] .hid-latency svg{display:block;width:100%;height:48px;overflow:visible}[data-hid-panel] .hid-latency-grid{stroke:currentColor;opacity:.12}[data-hid-panel] .hid-latency-area{fill:var(--desktop-color-ublue-06,#006fff);opacity:.08}[data-hid-panel] .hid-latency-line{fill:none;stroke:var(--desktop-color-ublue-06,#006fff);stroke-width:1.25}[data-hid-panel] .hid-latency-point{fill:var(--desktop-color-ublue-06,#006fff)}[data-hid-panel] .hid-latency-empty{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:11px;opacity:.65}[data-hid-panel] .hid-latency-foot{display:flex;justify-content:space-between;gap:8px;margin:5px 0 0 50px;font-size:10px;opacity:.6;font-variant-numeric:tabular-nums}
[data-hid-panel]{font:inherit;color:inherit;padding:12px 20px 20px;font-size:13px;line-height:1.45;box-sizing:border-box;width:100%;min-width:0}
[data-hid-panel] *{box-sizing:border-box}[data-hid-panel] h2{font-size:15px;margin:0;font-weight:600}[data-hid-panel] h3{font-size:13px;margin:0 0 12px;font-weight:600}
[data-hid-panel] .hid-muted,[data-hid-panel] .hid-note{font-size:12px;opacity:.65}[data-hid-panel] .hid-note{line-height:1.55;margin:10px 0}
[data-hid-panel] .hid-head,[data-hid-panel] .hid-card-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}[data-hid-panel] .hid-head{margin-bottom:16px}
[data-hid-panel] .hid-head p{margin:4px 0 0}[data-hid-panel] .hid-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
[data-hid-panel] .hid-button:disabled,[data-hid-panel] .hid-gear:disabled{opacity:.35;cursor:default}
[data-hid-panel] .hid-tabs{display:flex;gap:20px;overflow-x:auto;border-bottom:1px solid var(--desktop-color-neutral-04,#dce1e6);margin-bottom:18px}
[data-hid-panel] .hid-tabs button{font:inherit;color:inherit;background:none;border:0;border-bottom:2px solid transparent;padding:0 0 9px;white-space:nowrap;cursor:pointer}
[data-hid-panel] .hid-tabs button[aria-selected=true]{color:var(--desktop-color-ublue-06,#006fff);border-bottom-color:currentColor}
[data-hid-panel] .hid-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:20px;min-width:0;width:100%}[data-hid-panel] .hid-grid.editing{grid-template-columns:minmax(0,1fr) minmax(290px,380px)}
[data-hid-panel] .hid-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px;align-content:start}
[data-hid-panel] .hid-card,[data-hid-panel] .hid-editor,[data-hid-panel] .hid-section{border:1px solid var(--desktop-color-neutral-04,#dce1e6);border-radius:6px;padding:16px;min-width:0}
[data-hid-panel] .hid-card h3{margin:0;overflow-wrap:anywhere}[data-hid-panel] .hid-card .hid-actions{margin-top:16px}[data-hid-panel] .hid-editor{align-self:start}[data-hid-panel] .hid-editor .hid-card-head{margin-bottom:16px}
[data-hid-panel] .hid-field{margin:0 0 14px}[data-hid-panel] .hid-field label{display:block;font-weight:500;font-size:12px;margin-bottom:6px}
[data-hid-panel] .hid-field select{font:inherit;color:inherit;width:100%;min-height:34px;background:transparent;border:1px solid var(--desktop-color-neutral-05,#cfd5dc);border-radius:5px;padding:6px}
[data-hid-panel] .hid-check{display:flex;gap:8px;align-items:center;margin:14px 0;font-size:12px}[data-hid-panel] input[type=checkbox]{margin:0}
[data-hid-panel] .hid-info{display:grid;grid-template-columns:minmax(95px,1fr) minmax(0,1.5fr);gap:10px;font-size:12px;margin:16px 0 0}[data-hid-panel] .hid-info dt{opacity:.65}[data-hid-panel] .hid-info dd{margin:0;text-align:right;overflow-wrap:anywhere}
[data-hid-panel] .hid-status{display:inline-flex;align-items:center;gap:6px;font-size:12px;white-space:nowrap}[data-hid-panel] .hid-status:before{content:"";width:7px;height:7px;border-radius:50%;background:#a5adb5}[data-hid-panel] .hid-status.online:before{background:#27ae60}[data-hid-panel] .hid-status.offline:before,[data-hid-panel] .hid-status.error:before,[data-hid-panel] .hid-status.conflict:before{background:#d95656}[data-hid-panel] .hid-status.connecting:before,[data-hid-panel] .hid-status.creating:before{background:#dfaa33}
[data-hid-panel] .hid-alert{color:#d34b4b;overflow-wrap:anywhere;margin:12px 0}[data-hid-panel] .hid-feedback{font-size:12px;margin:12px 0;overflow-wrap:anywhere}[data-hid-panel] .hid-empty{text-align:center;padding:35px 20px;border:1px dashed var(--desktop-color-neutral-04,#dce1e6);border-radius:6px}
[data-hid-panel] .hid-table{width:100%;border-collapse:collapse;font:inherit}[data-hid-panel] .hid-table th{text-align:left;font-size:12px;font-weight:500;opacity:.65;padding:0 8px 10px}[data-hid-panel] .hid-table td{padding:10px 8px;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);overflow-wrap:anywhere}[data-hid-panel] .hid-stack{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;min-width:0;width:100%}[data-hid-panel] .hid-policy{margin:10px 0;padding-top:10px;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6)}[data-hid-panel] a{color:var(--desktop-color-ublue-06,#006fff)}
[data-hid-panel] .hid-policy-workspace{gap:12px}[data-hid-panel] .hid-policy-tools{display:flex;align-items:end;gap:12px;flex-wrap:wrap}[data-hid-panel] .hid-policy-tools>.hid-field{flex:1;min-width:170px;margin:0}[data-hid-panel] .hid-policy-tools>button{margin-bottom:1px}[data-hid-panel] .hid-policy-tools input[type=text]{font:inherit;width:100%;min-height:34px;padding:6px;border:1px solid var(--desktop-color-neutral-05,#cfd5dc);border-radius:5px;color:inherit;background:transparent}[data-hid-panel] .hid-table-scroll{min-width:0;overflow:auto}[data-hid-panel] .hid-policy-table td{vertical-align:top}[data-hid-panel] .hid-policy-table th:first-child,[data-hid-panel] .hid-policy-table td:first-child{padding-left:0;width:28px}[data-hid-panel] .hid-policy-table small{display:block;font-size:11px;opacity:.65;margin-top:3px;max-width:340px}[data-hid-panel] .hid-policy-table td:nth-last-child(-n+2){white-space:nowrap}[data-hid-panel] .hid-policy-workspace .hid-actions{margin-top:16px}[data-hid-panel] .hid-policy-workspace>.hid-note,[data-hid-panel] .hid-policy-workspace>.hid-alert,[data-hid-panel] .hid-policy-workspace>.hid-feedback{margin:0}[data-hid-panel] .hid-policy-confirm{border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);padding-top:16px;margin-top:16px}[data-hid-panel] .hid-policy-journal{padding-left:20px;font-size:12px}[data-hid-panel] .hid-policy-journal li{padding:4px 0;overflow-wrap:anywhere}
[data-hid-panel] .hid-selection{border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);padding-top:12px;margin-top:12px}[data-hid-panel] .hid-selection strong{font-size:12px}[data-hid-panel] .hid-cards{grid-template-columns:1fr}[data-hid-panel] .hid-gear{width:30px;height:30px;display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--desktop-color-neutral-04,#dce1e6);border-radius:5px;background:none;color:var(--desktop-color-ublue-06,#006fff);font-size:17px;cursor:pointer}[data-hid-panel] .hid-gear[aria-pressed=true]{color:var(--desktop-color-ublue-06,#006fff);border-color:currentColor}[data-hid-panel] .hid-pool{font-size:12px;margin:6px 0 14px}[data-hid-panel] .hid-pool summary{opacity:.7;cursor:pointer}[data-hid-panel] .hid-pool-options{display:grid;gap:7px;max-height:210px;overflow:auto}[data-hid-panel] .hid-pool-options label{display:flex;align-items:start;gap:7px}[data-hid-panel] .hid-pool-options small{opacity:.65;margin-left:4px}[data-hid-panel] .hid-settings-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 16px}[data-hid-panel] .hid-events{list-style:none;padding:0;margin:0}[data-hid-panel] .hid-events li{display:grid;grid-template-columns:155px minmax(0,1fr);gap:15px;padding:12px 0;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6)}[data-hid-panel] .hid-events time{font-size:12px;opacity:.65}[data-hid-panel] .hid-events p{font-size:12px;margin:3px 0;overflow-wrap:anywhere}[data-hid-panel] .hid-status.failover:before{background:#268aff}[data-hid-panel] .hid-history{margin-top:8px;min-width:0}[data-hid-panel] .hid-range{display:flex;gap:5px}[data-hid-panel] .hid-range button{border:0;background:none;color:inherit;opacity:.65;font:inherit;font-size:12px;padding:4px 7px;border-radius:3px;cursor:pointer}[data-hid-panel] .hid-range button[aria-pressed=true]{opacity:1;color:var(--desktop-color-ublue-06,#006fff);background:rgba(0,111,255,.07)}[data-hid-panel] .hid-history-axis{display:flex;justify-content:space-between;font-size:10px;opacity:.6;margin:12px 0 9px}[data-hid-panel] .hid-history-row{margin:12px 0}[data-hid-panel] .hid-history-row-head{display:flex;justify-content:space-between;gap:10px;font-size:12px;margin-bottom:5px}[data-hid-panel] .hid-history-track{height:7px;display:flex;background:#b6bcc4;overflow:hidden;border-radius:2px}[data-hid-panel] .hid-history-track>span{display:block;min-width:0;height:100%}[data-hid-panel] .hid-history-track>.online{background:#35bf69}[data-hid-panel] .hid-history-track>.failover{background:#268aff}[data-hid-panel] .hid-history-track>.offline{background:#e04c54}[data-hid-panel] .hid-history-track>.disabled{background:#e0e3e7}[data-hid-panel] .hid-history-track>.unknown{background:#b6bcc4}[data-hid-panel] .hid-history-legend{display:flex;gap:13px;flex-wrap:wrap;margin-top:14px;font-size:10px;opacity:.65}[data-hid-panel] .hid-history-legend span:before{content:"";display:inline-block;width:6px;height:6px;border-radius:1px;margin-right:4px;background:#b6bcc4}[data-hid-panel] .hid-history-legend .online:before{background:#35bf69}[data-hid-panel] .hid-history-legend .failover:before{background:#268aff}[data-hid-panel] .hid-history-legend .offline:before{background:#e04c54}[data-hid-panel] .hid-history-legend .disabled:before{background:#e0e3e7}
@media(max-width:600px){[data-hid-panel] .hid-settings-grid{grid-template-columns:1fr}[data-hid-panel] .hid-events li{grid-template-columns:1fr;gap:4px}[data-hid-panel] .hid-history-axis span:nth-child(even){display:none}}
@media(max-width:850px){[data-hid-panel]{padding:12px}[data-hid-panel] .hid-grid.editing{grid-template-columns:1fr}[data-hid-panel] .hid-editor{grid-row:1}[data-hid-panel] .hid-selection{border-top:1px solid var(--desktop-color-neutral-04,#dce1e6);padding-top:12px;margin-top:12px}[data-hid-panel] .hid-selection strong{font-size:12px}[data-hid-panel] .hid-cards{grid-template-columns:1fr}}
`;
function Panel(){
 const [tab,setTab]=React.useState("connections"),[data,setData]=React.useState(null),[fresh,setFresh]=React.useState(false);
 const [error,setError]=React.useState(""),[readError,setReadError]=React.useState(""),[notice,setNotice]=React.useState(""),[busy,setBusy]=React.useState("");
 const [form,setForm]=React.useState(null),[endpoints,setEndpoints]=React.useState([]),[endpointBusy,setEndpointBusy]=React.useState(false);
 const [deletion,setDeletion]=React.useState(null),[policy,setPolicy]=React.useState(()=>policyEmpty(""));
 const [connectionJob,setConnectionJob]=React.useState(null),[connectionPending,setConnectionPending]=React.useState({});
 const jobState=React.useRef(null),jobEpoch=React.useRef(0),pendingState=React.useRef({}),editorSeq=React.useRef(0);
 const [alias,setAlias]=React.useState(""),[url,setUrl]=React.useState("");
 const [extra,setExtra]=React.useState({history:null,hours:24,historyError:"",events:[],eventsError:"",eventsLoaded:false,settings:null,settingsDraft:null,settingsError:"",settingsLoading:false,diagnosticAlias:"",diagnosticEndpoints:[],diagnosticAll:true,diagnosticCandidates:[],diagnosticJob:null,diagnosticSeenId:"",diagnosticRestored:false,diagnosticError:"",diagnosticLoading:false,subscriptionEdit:null,subscriptionDelete:null});
 const extraState=React.useRef(extra),extraReads=React.useRef(new Map()),tabState=React.useRef("connections");
 const diagnosticInventory=React.useRef({key:"",pending:"",generation:0});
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
 const btn=(label,action,variant="primary",disabled=false)=>h(Button,{type:"button",className:"hid-button",variant,disabled:!!busy||disabled,onClick:action},label);
 const field=(label,control)=>{const id="hiddify-field-"+label.toLowerCase().replace(/[^a-z0-9]+/g,"-");return h("div",{className:"hid-field"},h("label",{htmlFor:id},label),React.cloneElement(control,{...(control.type===Input?{width:"100%"}:{}),id,"aria-label":label}))};
 const options=(items,placeholder)=>[h("option",{value:"",key:"empty"},placeholder),...items.map(item=>h("option",{key:item.value,value:item.value},item.label))];
 const details=items=>h("dl",{className:"hid-info"},...items.flatMap(([label,value])=>[h("dt",{key:label+"a"},label),h("dd",{key:label+"b"},value??"—")]));
 const rowState=row=>fresh?(STATES[row.state]||"Unavailable"):"Unavailable";
 const targetPending=row=>!!pendingState.current[row?.connection_id||"create"];
 const targetJob=row=>selectionMatches(jobState.current,row)&&selectionActive(jobState.current)?jobState.current:null;
 function adoptSelection(job){
  const previous=jobState.current;
  if(job&&job.job_id===previous?.job_id&&((!selectionActive(previous)&&selectionActive(job))||(previous.state==="cancelling"&&["queued","running"].includes(job.state))))return;
  jobState.current=job||null;setConnectionJob(job||null);
 }
 function changePending(key,value){const next={...pendingState.current};if(value)next[key]=value;else delete next[key];pendingState.current=next;if(mounted.current)setConnectionPending(next)}
 async function connectionAction(key,label,path,payload,onSuccess,enqueue=false){
  if(locked.current||pendingState.current[key])return;
  const body=enqueue?{...payload,request_id:actionId()}:payload;
  changePending(key,{label,name:payload.name,request_id:body.request_id});setError("");setNotice("");
  try{
   checkAPI(path);if(!csrf.current)throw Error("Your UniFi session has expired. Refresh the page.");
   const result=await request(path,body,new AbortController(),30000);
   if(result?.operation){jobEpoch.current++;adoptSelection(result.operation)}
   else if(path==="connections/operation/cancel"){jobEpoch.current++;adoptSelection(result)}
   onSuccess?.(result);
  }catch(exc){if(mounted.current)setError(message(exc))}
  finally{changePending(key,null);if(mounted.current){if(reads.current){reads.current.abort();reads.current=null}await refresh(true)}}
 }
 async function cancelSelection(selectedJob){
  const job=jobState.current;
  if(!job||job.job_id!==selectedJob.job_id||!selectionActive(job)||job.cancellable!==true)return;
  await connectionAction("job:"+job.job_id,"Cancelling server selection…","connections/operation/cancel",{job_id:job.job_id});
 }
 function changeExtra(patch){const next={...extraState.current,...patch};extraState.current=next;if(mounted.current)setExtra(next)}
 function cancelExtra(key){extraReads.current.get(key)?.abort();extraReads.current.delete(key)}
 async function extraRequest(key,path,payload,onSuccess,errorKey,replace=false){
  if(!mounted.current||locked.current||!freshState.current||apiState.current?.version!==UI_VERSION)return;
  if(extraReads.current.has(key)){if(!replace)return;extraReads.current.get(key).abort()}
  const controller=new AbortController();extraReads.current.set(key,controller);
  try{const result=await post(path,payload,controller);if(mounted.current&&extraReads.current.get(key)===controller){onSuccess(result);if(errorKey)changeExtra({[errorKey]:""})}}
  catch(exc){if(mounted.current&&extraReads.current.get(key)===controller&&errorKey)changeExtra({[errorKey]:message(exc)})}
  finally{if(extraReads.current.get(key)===controller)extraReads.current.delete(key)}
 }
 function loadHistory(hours=extraState.current.hours,replace=false){
  return extraRequest("history","history",{hours},result=>changeExtra({history:result}),"historyError",replace);
 }
 function chooseHours(hours){changeExtra({hours,historyError:""});loadHistory(hours,true)}
 function loadEvents(){return extraRequest("events","events/list",{limit:100},result=>changeExtra({events:Array.isArray(result.events)?result.events:[],eventsLoaded:true}),"eventsError")}
 async function loadSettings(replace=false){
  if(extraState.current.settingsDraft&&!replace)return;
  changeExtra({settingsLoading:true});
  await extraRequest("settings","settings/get",{},result=>changeExtra({settings:result,settingsDraft:{...result.settings}}),"settingsError",replace);
  if(mounted.current)changeExtra({settingsLoading:false});
 }
 async function saveSettings(){
  const current=extraState.current;if(!current.settings||!current.settingsDraft)return;
  let settings;try{settings=settingsValues(current.settingsDraft)}catch(exc){changeExtra({settingsError:message(exc)});return}
  await operation("Saving monitoring settings…",async()=>{const result=await post("settings/update",{revision:current.settings.revision,settings});changeExtra({settings:result,settingsDraft:{...result.settings},settingsError:""});setNotice("Monitoring settings saved.")});
 }
 function loadDiagnosticStatus(){
  return extraRequest("diagnostic-status","diagnostics/status",{},result=>{
   const current=extraState.current,identifier=result?.job_id||"",changed=!current.diagnosticRestored||identifier!==current.diagnosticSeenId;
   const candidates=Array.isArray(result?.candidate_ids)?result.candidate_ids:[];
   changeExtra({diagnosticSeenId:identifier,diagnosticRestored:true,
    ...(changed||!result||current.diagnosticJob?.job_id===identifier?{diagnosticJob:result}:{}),
    ...(changed&&result?{diagnosticAlias:result.alias,diagnosticAll:candidates.length===0,diagnosticCandidates:[...candidates]}:{})});
   if(changed&&result)loadDiagnosticEndpoints(result.alias);
  },"diagnosticError");
 }
 async function loadDiagnosticEndpoints(value){
  if(!mounted.current||locked.current||!freshState.current||apiState.current?.version!==UI_VERSION)return;
  const inventory=diagnosticInventory.current,key=diagnosticKey(value);
  if(key&&(inventory.key===key||inventory.pending===key))return;
  const generation=++inventory.generation;inventory.key="";inventory.pending=key;cancelExtra("diagnostic-endpoints");
  changeExtra({diagnosticEndpoints:[],diagnosticLoading:!!key});if(!key)return;
  await extraRequest("diagnostic-endpoints","endpoints",{alias:value},result=>{
   const current=extraState.current;
   if(current.diagnosticAlias!==value||inventory.generation!==generation||diagnosticKey(value)!==key)return;
   const endpoints=(result.endpoints||[]).filter(endpoint=>typeof endpoint.id==="string"&&typeof endpoint.name==="string"),allowed=new Set(endpoints.filter(compatibleEndpoint).map(endpoint=>endpoint.id));
   inventory.key=key;changeExtra({diagnosticEndpoints:endpoints,diagnosticCandidates:current.diagnosticAll?[]:current.diagnosticCandidates.filter(id=>allowed.has(id))});
  },"diagnosticError",true);
  if(inventory.generation===generation){inventory.pending="";changeExtra({diagnosticLoading:false})}
 }
 function diagnosticKey(value){const subscription=apiState.current?.subscriptions?.find(item=>item.alias===value);return value&&subscription?JSON.stringify([value,subscription.revision||""]):""}
 function syncDiagnosticEndpoints(){if(extraState.current.diagnosticAlias)loadDiagnosticEndpoints(extraState.current.diagnosticAlias)}
 function chooseDiagnostic(value){
  if(JOB_ACTIVE.includes(extraState.current.diagnosticJob?.state))return;
  cancelExtra("diagnostic-status");cancelExtra("diagnostic-endpoints");
  Object.assign(diagnosticInventory.current,{key:"",pending:"",generation:diagnosticInventory.current.generation+1});
  changeExtra({diagnosticAlias:value,diagnosticEndpoints:[],diagnosticLoading:false,diagnosticAll:true,diagnosticCandidates:[],diagnosticJob:null,diagnosticRestored:true,diagnosticError:""});loadDiagnosticEndpoints(value);
 }
 async function startDiagnostic(){
  const current=extraState.current,count=current.diagnosticAll?current.diagnosticEndpoints.filter(compatibleEndpoint).length:current.diagnosticCandidates.length;
  if(!current.diagnosticAlias||current.diagnosticLoading||diagnosticInventory.current.key!==diagnosticKey(current.diagnosticAlias)||JOB_ACTIVE.includes(current.diagnosticJob?.state)||count<1||count>100)return;cancelExtra("diagnostic-status");
  await operation("Starting server checks…",async()=>{const job=await post("diagnostics/start",{alias:current.diagnosticAlias,candidate_ids:current.diagnosticAll?[]:current.diagnosticCandidates});changeExtra({diagnosticJob:job,diagnosticSeenId:job.job_id,diagnosticRestored:true,diagnosticError:""})});
 }
 async function cancelDiagnostic(){
  const job=extraState.current.diagnosticJob;if(!job||!JOB_ACTIVE.includes(job.state))return;
  cancelExtra("diagnostic-status");
  await operation("Cancelling server checks…",async()=>{const result=await post("diagnostics/cancel",{job_id:job.job_id});changeExtra({diagnosticJob:result,diagnosticError:""})});
 }
 function pollExtras(){
  const current=tabState.current;
  if(current==="connections")loadHistory();else if(current==="events")loadEvents();else if(current==="diagnostics")loadDiagnosticStatus();else if(current==="settings"&&!extraState.current.settingsDraft)loadSettings();
 }
 function subscriptionInUse(alias){return apiState.current?.subscriptions?.find(item=>item.alias===alias)?.used_by||[]}
 function editSubscription(item){changeExtra({subscriptionDelete:null,subscriptionEdit:{alias:item.alias,name:displaySubscription(item),url:"",revision:item.revision}});setError("")}
 async function saveSubscription(){
  const current=extraState.current.subscriptionEdit,record=apiState.current?.subscriptions?.find(item=>item.alias===current?.alias);
  if(!current||!record||record.revision!==current.revision){setError("The subscription changed. Reopen it before saving.");return}
  if(!current.name.trim()){setError("Enter a subscription display name.");return}
  await operation("Saving subscription…",async()=>{await post("subscription/update",{alias:current.alias,name:current.name.trim(),url:current.url.trim(),revision:current.revision});changeExtra({subscriptionEdit:null});setNotice("Subscription saved.");if(form?.alias===current.alias)await loadEndpoints(current.alias)});
 }
 async function deleteSubscription(){
  const current=extraState.current.subscriptionDelete,record=apiState.current?.subscriptions?.find(item=>item.alias===current?.alias);
  if(!current||!record||record.revision!==current.revision){setError("The subscription changed. Review it before deleting.");return}
  if(subscriptionInUse(current.alias).length){setError("This subscription is used by a connection. Change or remove that connection first.");return}
  await operation("Deleting subscription…",async()=>{await post("subscription/delete",{alias:current.alias,revision:current.revision});changeExtra({subscriptionDelete:null,subscriptionEdit:extraState.current.subscriptionEdit?.alias===current.alias?null:extraState.current.subscriptionEdit});setNotice("Subscription deleted.")});
 }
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
  tabState.current=value;
  if(value!==tab){if(tab==="policies"){disposePolicies();changePolicies({ready:false,loading:false,preview:null,confirm:null})}setTab(value)}
  else if(value==="policies")loadPolicies();
 }
 function checkAPI(path){
  const current=apiState.current;
  if(!freshState.current||current?.version!==UI_VERSION||current?.mode!=="native-connections")throw Error("Refresh Hiddify after completing the application update before making changes.");
  if(path.startsWith("connections/")&&!path.startsWith("connections/operation/")&&(current.activation_supported!==true||current.network_api_available!==true))throw Error("UniFi connection management is unavailable. Refresh the connection status and try again.");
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
  return request(path,payload,controller,path.startsWith("connections/")?180000:30000);
 }
 async function refresh(force=false){
  if(!mounted.current||reads.current||locked.current&&!force)return;
  const controller=new AbortController(),epoch=jobEpoch.current;reads.current=controller;
  try{
   const body=await request("state",undefined,controller,10000);
   if(reads.current!==controller)return;
   apiState.current=body;freshState.current=true;setData(body);setFresh(true);setReadError("");if(epoch===jobEpoch.current)adoptSelection(body.connection_operation);syncDiagnosticEndpoints();pollExtras();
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
  if(targetPending(row)||row&&targetJob(row))return;
  editorSeq.current++;
  selectTab("connections");setError("");setNotice("");setDeletion(null);
  setForm(row?{slot:row.slot,connection_id:row.connection_id,name:row.name,nameEdited:true,alias:row.alias,endpoint_id:row.endpoint_id,enabled:row.enabled===true,selection_mode:row.selection_mode||"manual",candidate_ids:row.candidate_ids||[],poolAll:!row.candidate_ids?.length}:
   {slot:null,name:"",nameEdited:false,alias:"",endpoint_id:"",enabled:true,selection_mode:"manual",candidate_ids:[],poolAll:true});
  loadEndpoints(row?.alias||"");
 }
 function close(){editorSeq.current++;endpointSeq.current++;endpointRead.current?.abort();setForm(null);setEndpointBusy(false)}
 function edit(key,value){setForm(current=>({...current,[key]:value,...(key==="name"?{nameEdited:true}:{})}));setError("")}
 function chooseServer(value){const endpoint=endpoints.find(item=>item.id===value);setForm(current=>({...current,endpoint_id:value,...(!current.nameEdited&&endpoint?{name:Array.from(endpoint.name).slice(0,64).join("")}:{})}));setError("")}
 function chooseSubscription(value){setForm(current=>({...current,alias:value,endpoint_id:"",candidate_ids:[],poolAll:true}));loadEndpoints(value)}
 function changeConnectionPool(id,checked){setForm(current=>{const list=current.poolAll?endpoints.filter(compatibleEndpoint).map(item=>item.id):current.candidate_ids;return {...current,poolAll:false,candidate_ids:checked?[...new Set([...list,id])]:list.filter(value=>value!==id)}})}
 async function save(){
  if(targetPending(form)||targetJob(form))return;
  if(form?.slot!=null&&!apiState.current?.connections?.some(row=>row.slot===form.slot&&identified(row)&&row.connection_id===form.connection_id)){setError("The connection changed. Review it before saving.");return}
  if(!form||!formReady){setError("Enter a connection name and choose a compatible server or an automatic server pool.");return}
  const payload={name:form.name.trim(),alias:form.alias,endpoint_id:form.endpoint_id,enabled:form.enabled,selection_mode:form.selection_mode,candidate_ids:form.selection_mode==="automatic"&&!form.poolAll?form.candidate_ids:[]};
  if(form.slot!=null){payload.slot=form.slot;payload.connection_id=form.connection_id}
  if(payload.selection_mode==="automatic"&&payload.enabled){
   const editor=editorSeq.current;
   await connectionAction(payload.connection_id||"create","Requesting server selection…",payload.slot==null?"connections/create":"connections/update",payload,result=>{
    if(editorSeq.current===editor)close();
    if(!result?.operation)setNotice("Connection changes saved. Status will update as they are applied.");
   },true);return;
  }
  await operation(form.slot==null?"Creating connection…":"Saving connection…",async()=>{
   await post(form.slot==null?"connections/create":"connections/update",payload);
   close();setNotice(payload.slot==null?"Connection saved. Its native profile and status update here. Choose a UniFi policy after creation.":"Connection changes saved. Status will update as they are applied.");
  });
 }
 async function toggle(selected){
  const row=apiState.current?.connections?.find(item=>item.slot===selected.slot&&identified(item)&&item.connection_id===selected.connection_id);
  if(!row){setError("The connection changed. Refresh and review its status.");return}
  const job=targetJob(row),enabled=job?false:!row.enabled;
  if(targetPending(row)||job&&job.cancellable!==true)return;
  if(job||row.selection_mode==="automatic"){
   await connectionAction(row.connection_id,enabled?"Requesting server selection…":"Stopping connection…","connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled},result=>{
    if(!result?.operation)setNotice("Stop requested. UniFi policies retain their configured Kill Switch behavior.");
   },enabled);return;
  }
  await operation(row.enabled?"Stopping "+row.name+"…":"Connecting "+row.name+"…",async()=>{
   await post("connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled:!row.enabled});
   setNotice(row.enabled?"Stop requested. UniFi policies retain their configured Kill Switch behavior.":"Connection requested. Status will update after the server is checked.");
  });
 }
 async function remove(){
  const row=apiState.current?.connections?.find(item=>item.slot===deletion?.slot&&identified(item)&&item.connection_id===deletion?.connection_id);
  if(!row){setError("The connection changed. Review it before deleting.");return}
  if(targetPending(row)||targetJob(row)){setError("Finish or cancel this connection's server selection before deleting it.");return}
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
  return()=>{mounted.current=false;clearInterval(timer);endpointSeq.current++;disposePolicies();for(const controller of controllers.current)controller.abort();controllers.current.clear();extraReads.current.clear()};
 },[]);
 React.useEffect(()=>{pollExtras()},[tab]);
 React.useEffect(()=>{
  if(tab!=="policies")return;
  loadPolicies();return()=>disposePolicies();
 },[tab,policySite]);
 React.useEffect(()=>{
  if(tab!=="policies")return;
  const target=policy.confirm?policyConfirmRef.current:policy.preview?policyReviewRef.current:policy.error||policy.feedback&&!policy.feedback.startsWith("Loaded ")&&policy.feedback!=="Loading policies…"?policyFeedbackRef.current:null;
  target?.scrollIntoView?.({block:"nearest",behavior:"smooth"});
 },[tab,policy.preview,policy.confirm,policy.error,policy.feedback]);
 const poolSize=form?.poolAll?endpoints.filter(compatibleEndpoint).length:form?.candidate_ids.length||0;
 const formBusy=!!busy||targetPending(form)||!!targetJob(form);
 const formReady=form&&!formBusy&&form.name.trim()&&form.alias&&editValid&&!endpointBusy&&(form.selection_mode!=="automatic"||poolSize>0&&poolSize<=100)&&(form.selection_mode==="automatic"&&form.enabled||endpoints.some(item=>item.id===form.endpoint_id&&compatibleEndpoint(item)))&&(form.selection_mode!=="automatic"||form.poolAll||form.candidate_ids.length>0&&form.candidate_ids.every(id=>endpoints.some(item=>item.id===id&&compatibleEndpoint(item))))&&(form.selection_mode!=="automatic"||form.enabled||form.poolAll||form.candidate_ids.includes(form.endpoint_id));
 const selectionView=job=>h("section",{className:"hid-selection","data-operation":job.job_id,"aria-label":"Server selection","aria-live":"polite"},
  h("strong",null,selectionTitle(job)),job.message&&h("p",{className:job.state==="failed"?"hid-alert":"hid-note"},message({message:job.message})),
  Number.isInteger(job.total)&&job.total>0&&h("p",{className:"hid-note"},Math.max(0,Math.min(job.total,job.tested||0))+" of "+job.total+" servers checked · "+Math.max(0,job.healthy||0)+" healthy"),
  selectionActive(job)&&job.cancellable===true&&btn("Cancel selection",()=>cancelSelection(job),"primary",!fresh||!compatible||!!connectionPending["job:"+job.job_id]));
 const editor=form&&h("aside",{className:"hid-editor","aria-label":form.slot==null?"Add connection":"Edit connection"},
  h("div",{className:"hid-card-head"},h("h3",null,form.slot==null?"Add connection":"Edit connection"),btn("Close",close,"primary",!!busy||targetPending(form))),
  targetPending(form)&&h("p",{className:"hid-note",role:"status"},"Requesting server selection…"),
  !editValid&&h("p",{className:"hid-alert"},"This native connection is no longer available. Close the editor and refresh."),
  field("Connection name",h(Input,{"aria-label":"Connection name",value:form.name,maxLength:64,disabled:formBusy,onChange:event=>edit("name",event?.target?event.target.value:String(event))})),
  field("Subscription",h("select",{value:form.alias,disabled:formBusy,onChange:event=>chooseSubscription(event.target.value)},options(subs.map(item=>({value:item.alias,label:displaySubscription(item)})),"Select a subscription"))),
  field("Server selection",h("select",{value:form.selection_mode,disabled:formBusy,onChange:event=>edit("selection_mode",event.target.value)},h("option",{value:"manual"},"Manual"),h("option",{value:"automatic"},"Automatic"))),
  form.selection_mode==="automatic"&&h("p",{className:"hid-note"},"Choose the fastest healthy server and switch to another server after repeated failures. The native VPN profile and its policies stay in place."),
  form.selection_mode==="automatic"&&poolSize>100&&h("p",{className:"hid-alert"},"Select up to 100 compatible servers in the server pool."),
  (form.selection_mode==="manual"||!form.enabled)&&field(form.selection_mode==="automatic"?"Initial server":"Server",h("select",{value:form.endpoint_id,disabled:formBusy||endpointBusy||!form.alias,onChange:event=>chooseServer(event.target.value)},
   h("option",{value:""},endpointBusy?"Loading servers…":"Select a server"),...endpoints.map(item=>h("option",{key:item.id,value:item.id,disabled:!compatibleEndpoint(item)},item.name+" · "+endpointProtocol(item)+(compatibleEndpoint(item)?"":" · Unsupported"))),
   form.endpoint_id&&!endpoints.some(item=>item.id===form.endpoint_id)&&h("option",{value:form.endpoint_id},"Saved server unavailable · choose another"))),
  form.selection_mode==="automatic"&&h("details",{className:"hid-pool"},h("summary",null,"Server pool · "+(form.poolAll?"All compatible servers":form.candidate_ids.length+" selected")),
   h("label",{className:"hid-check"},h("input",{type:"checkbox",checked:form.poolAll,disabled:formBusy||endpointBusy,onChange:event=>setForm(current=>({...current,poolAll:event.target.checked,candidate_ids:event.target.checked?[]:endpoints.filter(compatibleEndpoint).map(item=>item.id)}))}),"Use all compatible servers"),
   h("div",{className:"hid-pool-options"},...endpoints.map(item=>h("label",{key:item.id},h("input",{type:"checkbox","aria-label":"Use "+item.name,checked:compatibleEndpoint(item)&&(form.poolAll||form.candidate_ids.includes(item.id)),disabled:formBusy||!compatibleEndpoint(item),onChange:event=>changeConnectionPool(item.id,event.target.checked)}),item.name,h("small",null,compatibleEndpoint(item)?endpointProtocol(item):"Unsupported"))))),
  !subs.length&&h("p",{className:"hid-note"},"Add a subscription to choose a server."," ",btn("Add a subscription",()=>selectTab("subscriptions"))),
  h("label",{className:"hid-check"},h("input",{type:"checkbox",checked:form.enabled,disabled:formBusy,onChange:event=>edit("enabled",event.target.checked)}),"Enable connection"),
  h("p",{className:"hid-note"},"Devices and networks use this connection only after you assign a UniFi policy. You can manage policies separately after creation."),
  h("div",{className:"hid-actions"},btn("Cancel",close,"primary",!!busy||targetPending(form)),btn(form.slot==null?"Create connection":"Save changes",save,"primary",!available||!formReady)));
 const latencyView=row=>{
  const series=latencySeries(extra.history,row.connection_id),current=fresh&&["online","failover"].includes(row.state)&&Number.isFinite(row.latency_ms)?row.latency_ms+" ms":"—";
  return h("section",{className:"hid-latency","data-latency":row.connection_id,"aria-label":row.name+" latency history"},
   h("div",{className:"hid-latency-head"},h("span",{title:"HTTPS probe latency through the selected server. Only saved measurements are plotted."},"Latency"),h("span",{className:"hid-latency-value"},current)),
   h("div",{className:"hid-latency-plot"},h("div",{className:"hid-latency-y","aria-hidden":true},h("span",null,series?.points.length?series.ceiling+" ms":"—"),h("span",null,"0")),
    h("div",{className:"hid-latency-drawing"},h("svg",{viewBox:"0 0 600 48",preserveAspectRatio:"none",role:"img","aria-label":row.name+" latency over the last 5 minutes · "+(series?.points.length||0)+" recorded measurements"},
     ...[3,45].map(y=>h("line",{key:"grid"+y,className:"hid-latency-grid",x1:0,x2:600,y1:y,y2:y,"vectorEffect":"non-scaling-stroke"})),
     ...(series?.runs||[]).filter(run=>run.length>1).flatMap((run,index)=>{
      const points=run.map(point=>point.x+","+point.y).join(" ");
      return [h("polygon",{key:"area"+index,className:"hid-latency-area",points:run[0].x+",45 "+points+" "+run.at(-1).x+",45"}),h("polyline",{key:"line"+index,className:"hid-latency-line","data-latency-line":index,points,vectorEffect:"non-scaling-stroke"})];
     }),
     ...(series?.points||[]).map(point=>h("circle",{key:point.timestamp,className:"hid-latency-point",cx:point.x,cy:point.y,r:2,"data-latency-timestamp":point.timestamp,"data-latency-value":point.latency_ms},h("title",null,point.latency_ms+" ms · "+timeText(point.timestamp))))),
     !series?.points.length&&h("span",{className:"hid-latency-empty"},"No latency measurements yet."))),
   h("div",{className:"hid-latency-foot"},h("span",null,series?latencyClock(series.start):"—"),h("span",null,extra.historyError||!fresh?"Updates unavailable":"Last 5 minutes"),h("span",null,series?latencyClock(series.end):"—")));
 };
 const cards=rows.map(row=>h("article",{key:row.slot,className:"hid-card","data-connection":row.slot},
  h("div",{className:"hid-card-head"},h("h3",null,row.name),h("span",{className:"hid-status "+(fresh?row.state:"unavailable"),role:"status"},rowState(row))),
  details([["Server",row.endpoint_name||"Unavailable"],["Subscription",displaySubscription(subs.find(item=>item.alias===row.alias)||{alias:row.alias})],["Selection",row.selection_mode==="automatic"?"Automatic"+(row.failover_state&&row.failover_state!=="idle"?" · "+row.failover_state:""):"Manual"],["Public IP",fresh&&["online","failover"].includes(row.state)?row.public_ip||"—":"—"]]),
  latencyView(row),
  row.message&&h("p",{className:"hid-note"},message({message:row.message})),
  selectionMatches(connectionJob,row)&&selectionView(connectionJob),
  connectionPending[row.connection_id]&&h("p",{className:"hid-note",role:"status"},connectionPending[row.connection_id].label),
  h("div",{className:"hid-actions"},
   btn(row.enabled||targetJob(row)?"Stop":"Connect",()=>toggle(row),row.enabled||targetJob(row)?"danger":"primary",!available||!identified(row)||targetPending(row)||(targetJob(row)?targetJob(row).cancellable!==true:!row.network_id||["creating","deleting"].includes(row.state))),
   btn("Edit",()=>open(row),"primary",!available||!identified(row)||targetPending(row)||!!targetJob(row)||["creating","deleting"].includes(row.state)),
   btn("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{changePolicies({source:row.network_id||"",search:"",preview:null,confirm:null});selectTab("policies")}),
   btn("Delete",()=>{setDeletion({slot:row.slot,connection_id:row.connection_id,name:row.name});setError("")},"danger",!available||!identified(row)||targetPending(row)||!!targetJob(row)))));
 const deleteRow=deletion&&rows.find(row=>row.slot===deletion.slot&&identified(row)&&row.connection_id===deletion.connection_id);
 const deleteDialog=deletion&&h("section",{className:"hid-section",role:"alertdialog","aria-label":"Delete connection"},
  h("h3",null,"Delete "+deletion.name+"?"),h("p",{className:"hid-note"},"This removes the saved connection and its native UniFi VPN profile. The subscription is retained."),
  !deleteRow?h("p",{className:"hid-alert"},"The connection changed. Close this confirmation and review the current list."):
   deleteRow.policies_available===false?h("p",{className:"hid-alert"},"Policy assignments are unavailable. Refresh before deleting this connection."):
   deleteRow.policies?.length?h("p",{className:"hid-alert"},"Reassign or remove its UniFi policies before deleting this connection."):null,
  h("div",{className:"hid-actions"},btn("Cancel deletion",()=>setDeletion(null)),btn("Delete connection",remove,"danger",!available||!deleteRow||targetPending(deleteRow)||!!targetJob(deleteRow)||deleteRow.policies_available===false||!!deleteRow.policies?.length)));
 const history=extra.history,historyRows=history?.connections?.length?history.connections:rows.map(row=>({connection_id:row.connection_id,name:row.name,segments:[],availability:null}));
 const historyView=h("section",{className:"hid-history","aria-label":"Health Check"},h("div",{className:"hid-card-head"},h("h3",null,"Health Check"),h("div",{className:"hid-range",role:"group","aria-label":"History range"},...[1,24].map(hours=>h("button",{key:hours,type:"button","aria-pressed":extra.hours===hours,disabled:!!busy,onClick:()=>chooseHours(hours)},hours+" h")))),
  extra.historyError&&h("p",{className:"hid-alert",role:"alert"},extra.historyError),
  history&&h("div",{className:"hid-history-axis"},...[0,.25,.5,.75,1].map(fraction=>h("span",{key:fraction},new Date((history.start+(history.end-history.start)*fraction)*1000).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})))),
  ...historyRows.map(row=>h("div",{className:"hid-history-row",key:row.connection_id,"data-history":row.connection_id},h("div",{className:"hid-history-row-head"},h("span",null,row.name),h("span",{title:"Availability over observed active periods"},Number.isFinite(row.availability)&&row.observed_seconds>0?row.availability.toFixed(1)+"%":"No data")),
   h("div",{className:"hid-history-track",role:"img","aria-label":row.name+" recorded health"},...timelineSegments(history?.start,history?.end,row.segments).map((segment,index)=>h("span",{key:index,className:segment.state,"data-health-state":segment.state,style:{width:(segment.end-segment.start)/(history.end-history.start)*100+"%"},title:HISTORY_STATES[segment.state]+" · "+timeText(segment.start)+" – "+timeText(segment.end)}))))),
  !historyRows.length&&h("p",{className:"hid-note"},"No connection history recorded yet."),historyRows.some(row=>row.summarized)&&h("p",{className:"hid-note"},"Timeline grouped into intervals; mixed intervals are shown as No data. Availability uses the original observations."),h("div",{className:"hid-history-legend"},...Object.entries(HISTORY_STATES).map(([state,label])=>h("span",{key:state,className:state},label))),h("p",{className:"hid-note"},"Recorded connection health. Gray gaps indicate missing measurements. Hover over a segment for its time and state."));
 const detachedJob=connectionJob&&!rows.some(row=>selectionMatches(connectionJob,row));
 const connections=h("div",{className:"hid-stack"},deleteDialog,
  data?.connection_operation_error&&h("p",{className:"hid-alert",role:"alert"},message({message:data.connection_operation_error})),
  detachedJob&&h("article",{className:"hid-card"},h("h3",null,connectionJob.name||"New connection"),selectionView(connectionJob)),
  h("div",{className:"hid-grid"+(form?" editing":"")},rows.length?h("div",{className:"hid-cards"},cards):detachedJob?null:h("div",{className:"hid-empty"},
   h("h3",null,data?"Your first connection":"Loading connections…"),h("p",{className:"hid-note"},"Add a subscription, then choose a server. Hiddify creates a native UniFi VPN profile for each saved connection."),
   btn(subs.length?"Choose a server":"Add a subscription",()=>subs.length?open():selectTab("subscriptions"),"primary",!fresh||!compatible)),editor),historyView);
 const subscriptions=h("div",{className:"hid-stack"},
  h("section",{className:"hid-section"},h("h3",null,"Subscriptions"),subs.length?h("table",{className:"hid-table"},
   h("thead",null,h("tr",null,...["Name","Servers","Used by","Updated",""].map(label=>h("th",{key:label},label)))),
   h("tbody",null,...subs.map(item=>h("tr",{key:item.alias,"data-subscription":item.alias},h("td",null,displaySubscription(item)),h("td",null,item.count),h("td",null,(item.used_by||[]).map(row=>row.name).join(", ")||"—"),h("td",null,item.updated_utc?new Date(item.updated_utc).toLocaleString():timeText(item.updated)),
    h("td",null,h("div",{className:"hid-actions"},btn("Refresh servers",()=>operation("Refreshing servers…",async()=>{await post("subscription/refresh",{alias:item.alias});if(form?.alias===item.alias)await loadEndpoints(item.alias);setNotice("Subscription refreshed.")}),"primary",!fresh||!compatible),btn("Edit subscription",()=>editSubscription(item),"primary",!fresh||!compatible),btn("Delete subscription",()=>changeExtra({subscriptionDelete:{alias:item.alias,name:displaySubscription(item),revision:item.revision},subscriptionEdit:null}),"danger",!fresh||!compatible||!!item.used_by?.length))))))):
   h("p",{className:"hid-note"},"No subscriptions yet.")),
  extra.subscriptionEdit&&h("section",{className:"hid-section"},h("h3",null,"Edit subscription"),
   field("Display name",h(Input,{value:extra.subscriptionEdit.name,maxLength:80,disabled:!!busy,onChange:event=>changeExtra({subscriptionEdit:{...extraState.current.subscriptionEdit,name:event?.target?event.target.value:String(event)}})})),
   field("Replacement subscription URL",h(Input,{type:"password",value:extra.subscriptionEdit.url,autoComplete:"off",disabled:!!busy,onChange:event=>changeExtra({subscriptionEdit:{...extraState.current.subscriptionEdit,url:event?.target?event.target.value:String(event)}})})),
   h("p",{className:"hid-note"},"Leave the URL blank to retain the stored subscription. The existing private URL is never displayed."),h("div",{className:"hid-actions"},btn("Cancel edit",()=>changeExtra({subscriptionEdit:null})),btn("Save subscription",saveSubscription,"primary",!fresh||!compatible||!extra.subscriptionEdit.name.trim()))),
  extra.subscriptionDelete&&h("section",{className:"hid-section",role:"alertdialog","aria-label":"Delete subscription"},h("h3",null,"Delete "+extra.subscriptionDelete.name+"?"),
   h("p",{className:"hid-note"},subscriptionInUse(extra.subscriptionDelete.alias).length?"This subscription is used by a connection. Change or remove that connection first.":"This removes the subscription and its stored servers."),
   h("div",{className:"hid-actions"},btn("Cancel deletion",()=>changeExtra({subscriptionDelete:null})),btn("Delete subscription",deleteSubscription,"danger",!fresh||!compatible||!!subscriptionInUse(extra.subscriptionDelete.alias).length))),
  h("section",{className:"hid-section"},h("h3",null,"Add a subscription"),
   field("Subscription name",h(Input,{"aria-label":"Subscription name",value:alias,maxLength:80,disabled:!!busy,onChange:event=>setAlias(event?.target?event.target.value:String(event))})),
   field("HTTPS subscription URL",h(Input,{"aria-label":"HTTPS subscription URL",type:"password",value:url,autoComplete:"off",disabled:!!busy,onChange:event=>setUrl(event?.target?event.target.value:String(event))})),
   h("p",{className:"hid-note"},"Your subscription URL and credentials are stored privately on the gateway."),
   btn("Add subscription",()=>operation("Importing subscription…",async()=>{const result=await post("subscription/add",{alias:subscriptionAlias(alias.trim(),subs),name:alias.trim(),url:url.trim()});setUrl("");setAlias("");setNotice((result.count??"Subscription")+" servers imported. Add a connection to choose a server.")}),"primary",!fresh||!compatible||!alias.trim()||!url.trim())));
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
   btn(policy.loading?"Refreshing policies…":"Refresh policies",loadPolicies,"primary",policy.loading||!!policy.preview)),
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
   btn("Review changes",reviewPolicies,"primary",policyDisabled||!policy.selected.length||!!policy.journal||policy.operation==="assign"&&!policyDestinations.some(network=>network._id===policy.target))),
  policy.preview&&h("section",{className:"hid-section",ref:policyReviewRef,"aria-label":"Review policy changes"},h("h3",null,"Confirm "+policy.preview.entries.length+" changes"),h("p",{className:"hid-note"},policyWarning(policy.preview.operation)),
   h("div",{className:"hid-table-scroll"},h("table",{className:"hid-table"},h("thead",null,h("tr",null,...["Policy","Field","Current","After applying"].map(label=>h("th",{key:label},label)))),
    h("tbody",null,...policy.preview.entries.map(entry=>h("tr",{key:entry.before._id},h("td",null,policyName(entry.before)),...changeSummary(entry,policy.preview.operation).map((value,index)=>h("td",{key:index},value))))))),
   h("div",{className:"hid-actions"},btn("Cancel review",()=>changePolicies({preview:null,error:"",feedback:""})),btn("Apply changes",()=>applyPolicies(),["disable","kill-off"].includes(policy.preview.operation)?"danger":"primary",!policyAvailable))),
  policy.journal&&h("section",{className:"hid-section","aria-label":"Rollback journal"},h("h3",null,"Rollback journal"),
   h("p",{className:"hid-note"},policy.journal.invalid?policy.journal.message:"An incomplete or unverified batch is saved in this browser. Restoration stops if a rule has changed independently."),
   h("ul",{className:"hid-policy-journal"},...policy.journal.entries.map((entry,index)=>h("li",{key:index},policyName(entry.before)+" — "+entry.status))),
   h("div",{className:"hid-actions"},btn("Restore previous settings",()=>confirmJournal("restore"),"primary",!policyAvailable||policy.loading||!!policy.journal.invalid),btn("Discard journal",()=>confirmJournal("discard"),"danger",policy.loading||policySite!==policy.site)),
   policy.confirm&&h("div",{className:"hid-policy-confirm",ref:policyConfirmRef,role:"alertdialog","aria-label":policy.confirm.action==="restore"?"Restore previous policy settings":"Discard rollback journal"},
    h("h3",null,policy.confirm.action==="restore"?"Restore previous settings?":"Discard rollback information?"),
    h("p",{className:"hid-note"},policy.confirm.action==="restore"?"Restore the policies in this journal to their previous settings. Traffic may be interrupted. Independently changed rules will not be overwritten.":"This removes the saved recovery information from this browser. No policy settings will be changed."),
    h("div",{className:"hid-actions"},btn("Cancel",()=>changePolicies({confirm:null})),btn(policy.confirm.action==="restore"?"Confirm restore":"Confirm discard",()=>policy.confirm.action==="restore"?applyPolicies(true):discardJournal(),policy.confirm.action==="discard"?"danger":"primary",policy.confirm.action==="restore"&&!policyAvailable)))));
 const events=h("div",{className:"hid-stack"},h("h3",null,"Events"),extra.eventsError&&h("p",{className:"hid-alert",role:"alert"},extra.eventsError),
  extra.events.length?h("ul",{className:"hid-events"},...extra.events.slice().sort((a,b)=>b.timestamp-a.timestamp).map((event,index)=>h("li",{key:event.id||index},h("time",null,timeText(event.timestamp)),h("div",null,h("strong",null,event.name||"Hiddify"),h("p",null,message({message:event.message||event.kind})))))):h("p",{className:"hid-note"},extra.eventsLoaded?"No events recorded yet.":"Loading events…"));
 const job=extra.diagnosticJob,jobActive=JOB_ACTIVE.includes(job?.state),jobResults=rankedResults(job),recheck=diagnosticRecheck(job,subs);
 const diagnosticStatus=job?({queued:"Waiting to test servers…",running:"Testing servers…",cancelling:"Cancelling server checks…",cancelled:"Server checks cancelled.",completed:"HTTPS tests complete. Results ranked by response time.",failed:"Server checks failed."}[job.state]||job.state)+" "+jobResults.filter(item=>!["queued","checking"].includes(item.state)).length+" / "+jobResults.length+" finished.":"Choose a subscription to test its servers.";
 const diagnostics=h("div",{className:"hid-stack"},h("div",null,h("h3",null,"Diagnostics"),h("p",{className:"hid-note"},"Test subscription servers with real HTTPS requests. Healthy servers are sorted by median response time. These checks do not change a connection or its policies.")),
  h("div",{className:"hid-policy-tools"},field("Test subscription",h("select",{value:extra.diagnosticAlias,disabled:!!busy||jobActive,onChange:event=>chooseDiagnostic(event.target.value)},options(subs.map(item=>({value:item.alias,label:displaySubscription(item)})),"Select a subscription"))),
   btn("Test servers",startDiagnostic,"primary",!fresh||!compatible||jobActive||extra.diagnosticLoading||!extra.diagnosticAlias||(extra.diagnosticAll?extra.diagnosticEndpoints.filter(compatibleEndpoint).length:extra.diagnosticCandidates.length)<1||(extra.diagnosticAll?extra.diagnosticEndpoints.filter(compatibleEndpoint).length:extra.diagnosticCandidates.length)>100),btn("Cancel test",cancelDiagnostic,"primary",!fresh||!compatible||!jobActive||job?.state==="cancelling")),
  h("p",{className:"hid-note"},"Test up to 100 compatible servers at a time. Narrow the test pool for larger subscriptions."),
  h("details",{className:"hid-pool"},h("summary",null,"Test pool · "+(extra.diagnosticAll?"All compatible servers":extra.diagnosticCandidates.length+" selected")),
   h("label",{className:"hid-check"},h("input",{type:"checkbox",checked:extra.diagnosticAll,disabled:!!busy||jobActive||extra.diagnosticLoading,onChange:event=>changeExtra({diagnosticAll:event.target.checked,diagnosticCandidates:event.target.checked?[]:extra.diagnosticEndpoints.filter(compatibleEndpoint).map(item=>item.id)})}),"Test all compatible servers"),
   h("div",{className:"hid-pool-options"},...extra.diagnosticEndpoints.map(item=>h("label",{key:item.id},h("input",{type:"checkbox","aria-label":"Test "+item.name,checked:compatibleEndpoint(item)&&(extra.diagnosticAll||extra.diagnosticCandidates.includes(item.id)),disabled:!!busy||jobActive||!compatibleEndpoint(item),onChange:event=>{const current=extraState.current,list=current.diagnosticAll?current.diagnosticEndpoints.filter(compatibleEndpoint).map(endpoint=>endpoint.id):current.diagnosticCandidates;changeExtra({diagnosticAll:false,diagnosticCandidates:event.target.checked?[...new Set([...list,item.id])]:list.filter(id=>id!==item.id)})}}),item.name,h("small",null,compatibleEndpoint(item)?endpointProtocol(item):item.reason||"Unsupported"))))),
  extra.diagnosticError&&h("p",{className:"hid-alert",role:"alert"},extra.diagnosticError),recheck&&h("p",{className:"hid-alert",role:"status"},recheck),h("p",{className:"hid-feedback",role:"status"},diagnosticStatus),job?.error_code&&h("p",{className:"hid-alert"},String(job.error_code).replace(/_/g," ")),
  h("div",{className:"hid-table-scroll"},h("table",{className:"hid-table"},h("thead",null,h("tr",null,...["Server","Protocol","Status","Latency","Samples","Details"].map(label=>h("th",{key:label},label)))),h("tbody",null,...jobResults.map(item=>h("tr",{key:item.endpoint_id||item.id,"data-result":item.endpoint_id||item.id},
   h("td",null,item.name),h("td",null,endpointProtocol(item)),h("td",null,{queued:"Queued",checking:"Checking…",healthy:"Healthy",failed:"Failed",cancelled:"Cancelled",skipped:"Skipped"}[item.state]||"Unavailable"),h("td",null,item.healthy&&Number.isFinite(item.latency_ms)?item.latency_ms+" ms":"—"),h("td",null,(item.success_count||0)+" / "+(item.requested_samples||item.sample_count||3)),h("td",null,item.error_code?String(item.error_code).replace(/_/g," "):"—")))))));
 const settingsDraft=extra.settingsDraft;
 const settings=h("div",{className:"hid-stack"},h("section",{className:"hid-section"},h("h3",null,"Health checks"),h("p",{className:"hid-note"},"These settings control connection monitoring and automatic server selection."),
  extra.settingsError&&h("p",{className:"hid-alert",role:"alert"},extra.settingsError),
  settingsDraft?h(React.Fragment,null,field("Health check URL",h(Input,{type:"url",value:settingsDraft.health_url,autoComplete:"off",disabled:!!busy||extra.settingsLoading,onChange:event=>changeExtra({settingsDraft:{...extraState.current.settingsDraft,health_url:event?.target?event.target.value:String(event)}})})),
   h("div",{className:"hid-settings-grid"},...[ ["Check interval (seconds)","health_interval",5,120],["Timeout (seconds)","health_timeout",2,30],["Failures before switching","failure_threshold",1,10],["Switch cooldown (seconds)","failover_cooldown",15,600] ].map(([label,key,min,max])=>h("div",{key},field(label,h(Input,{type:"number",value:settingsDraft[key],min,max,disabled:!!busy||extra.settingsLoading,onChange:event=>changeExtra({settingsDraft:{...extraState.current.settingsDraft,[key]:event?.target?event.target.value:String(event)}})})),h("small",{className:"hid-muted"},min+"–"+max)))),
   h("p",{className:"hid-note"},"A cooldown prevents repeated switches while a new server settles. Manual connections keep their selected server.")):
   h("p",{className:"hid-note"},extra.settingsLoading?"Loading settings…":"Settings are unavailable."),
  h("div",{className:"hid-actions"},btn("Reload settings",()=>loadSettings(true),"primary",extra.settingsLoading),btn("Save settings",saveSettings,"primary",!fresh||!compatible||!settingsDraft||extra.settingsLoading))),
  h("section",{className:"hid-section"},h("h3",null,"About"),details([["Release channel","Release"],["Interface version",UI_VERSION],["Backend version",data?.version],["Hiddify Core",extra.settings?.core_version],["UniFi API",data?.network_api_available?"Available":"Unavailable"],["Native interface",data?.native_ui?.state||"Unavailable"],["Status updates",fresh?"Current · every 3 seconds":"Unavailable"]]),h("p",{className:"hid-note"},"Hiddify UniFi connects subscription servers to native UniFi VPN profiles and policy-based routing.")));
 return h("div",{"data-hid-panel":""},h("style",null,CSS),
  h("div",{className:"hid-head"},h("div",null,h("h2",null,"Hiddify Client"),h("p",{className:"hid-muted"},"Hiddify subscriptions and connections.")),
   h("div",{className:"hid-actions"},btn("Add connection",()=>open(),"primary",!available),h("button",{type:"button",className:"hid-gear","aria-label":"Settings",title:"Settings","aria-pressed":tab==="settings",disabled:!!busy,onClick:()=>selectTab(tab==="settings"?"connections":"settings")},"⚙"))),
  h("div",{className:"hid-tabs",role:"tablist","aria-label":"Hiddify"},["connections","subscriptions","events","policies","diagnostics"].map(value=>h("button",{key:value,type:"button",role:"tab","aria-selected":tab===value,disabled:!!busy,onClick:()=>selectTab(value)},value[0].toUpperCase()+value.slice(1)))),
  data&&!compatible&&h("p",{className:"hid-alert",role:"alert"},"The interface and backend need the same application update. Complete the update and reload this page."),
  readError&&h("p",{className:"hid-alert",role:"alert"},readError),error&&h("p",{className:"hid-alert",role:"alert"},error),
  (busy||notice)&&h("p",{className:"hid-feedback",role:"status"},busy||notice),
  tab==="connections"?connections:tab==="subscriptions"?subscriptions:tab==="events"?events:tab==="policies"?policies:tab==="settings"?settings:diagnostics);
}
