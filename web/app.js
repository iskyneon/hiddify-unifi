"use strict";
// Managed native VPN connections. Remote values are rendered only as text.
(() => {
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
  const API="/proxy/network/hiddify-native/api/",UI_VERSION="0.3.3";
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
  const $=id=>document.getElementById(id);
  const policyEmpty=site=>({site,routes:[],networks:[],network_error:"",ready:false,loading:false,search:"",source:"",selected:[],target:"",operation:"assign",preview:null,journal:null,confirm:null,error:"",feedback:""});
  const policyName=route=>route.description||route.name||route._id||"Unnamed policy";
  const policyWarning=operation=>({assign:"Selected traffic will use the destination VPN. Traffic may be interrupted.",enable:"Enabled rules will start routing their matching traffic.",disable:"Disabling a rule can send its traffic outside the VPN.","kill-on":"Traffic matched by these rules will be blocked if the VPN is unavailable.","kill-off":"Disabling Kill Switch can send traffic outside the VPN if it becomes unavailable."}[operation]+" Existing rule conditions are retained; only the listed field changes.");
  let snapshot=null,csrf="",fresh=false,busy="",form=null,deletion=null,endpoints=[],endpointsAlias="",endpointBusy=false;
  let active=true,poll=null,reading=null,endpointRead=null,endpointSeq=0,subscriptionSignature="",diagnosticSubscriptionSignature="";
  let policy=policyEmpty(""),policyContext=null,currentTab="connections";
  let connectionJob=null,connectionPending={},jobEpoch=0,editorSeq=0;
  let extra={history:null,hours:24,historyError:"",events:[],eventsError:"",eventsLoaded:false,settings:null,settingsDraft:null,settingsError:"",settingsLoading:false,diagnosticAlias:"",diagnosticEndpoints:[],diagnosticAll:true,diagnosticCandidates:[],diagnosticJob:null,diagnosticSeenId:"",diagnosticRestored:false,diagnosticError:"",diagnosticLoading:false,subscriptionEdit:null,subscriptionDelete:null};
  const extraReads=new Map();
  const diagnosticInventory={key:"",pending:"",generation:0};
  const policySelectSignatures=new Map();
  const controllers=new Set();
  const rows=()=>Array.isArray(snapshot?.connections)?snapshot.connections:[];
  const subscriptions=()=>Array.isArray(snapshot?.subscriptions)?snapshot.subscriptions:[];
  const compatible=()=>snapshot?.version===UI_VERSION&&snapshot?.mode==="native-connections";
  const available=()=>fresh&&compatible()&&snapshot?.activation_supported===true&&snapshot?.network_api_available===true;
  const message=error=>String(error?.message||"Unable to complete the operation.").replace(/https?:\/\/[^\s<>]+/gi,"[address hidden]");
  const identified=row=>typeof row?.connection_id==="string"&&/^[a-f0-9]{32}$/.test(row.connection_id);
  const targetPending=row=>!!connectionPending[row?.connection_id||"create"];
  const targetJob=row=>selectionMatches(connectionJob,row)&&selectionActive(connectionJob)?connectionJob:null;
  function adoptSelection(job){
    if(job&&job.job_id===connectionJob?.job_id&&((!selectionActive(connectionJob)&&selectionActive(job))||(connectionJob.state==="cancelling"&&["queued","running"].includes(job.state))))return;
    connectionJob=job||null;
  }
  async function connectionAction(key,label,path,payload,onSuccess,enqueue=false){
    if(busy||connectionPending[key])return;
    const body=enqueue?{...payload,request_id:actionId()}:payload;
    connectionPending[key]={label,name:payload.name,request_id:body.request_id};feedback("error","");feedback("notice","");render();
    try{
      checkAPI(path);if(!csrf)throw Error("Your UniFi session has expired. Refresh the page.");
      const result=await request(path,body,new AbortController(),30000);
      if(result?.operation){jobEpoch++;adoptSelection(result.operation)}
      else if(path==="connections/operation/cancel"){jobEpoch++;adoptSelection(result)}
      onSuccess?.(result);
    }catch(error){if(active)feedback("error",message(error))}
    finally{delete connectionPending[key];if(active){render();if(reading){reading.abort();reading=null}await load(true)}}
  }
  async function cancelSelection(selectedJob){
    const job=connectionJob;if(!job||job.job_id!==selectedJob.job_id||!selectionActive(job)||job.cancellable!==true)return;
    await connectionAction("job:"+job.job_id,"Cancelling server selection…","connections/operation/cancel",{job_id:job.job_id});
  }
  const text=(id,value)=>{$(id).textContent=String(value??"—")};
  const feedback=(id,value)=>{$(id).hidden=!value;$(id).textContent=value||""};
  const node=(tag,value,className)=>{const item=document.createElement(tag);if(value!=null)item.textContent=String(value);if(className)item.className=className;return item};
  function button(label,action,disabled=false,primary=false,id=""){
    const item=node("button",label,"button"+(primary?" primary":""));item.type="button";item.disabled=!!busy||disabled;
    if(id)item.id=id;item.addEventListener("click",action);return item;
  }
  function select(id,items,placeholder,value=$(id).value,missing=""){
    const element=$(id);element.replaceChildren(new Option(placeholder,""));
    for(const item of items){const option=new Option(String(item.label),String(item.value));option.disabled=!!item.disabled;element.add(option)}
    if(value&&!items.some(item=>String(item.value)===String(value))&&missing)element.add(new Option(missing,String(value)));
    element.value=value&&(items.some(item=>String(item.value)===String(value))||missing)?String(value):"";
  }
  function tab(name){
    if(busy)return;
    const changed=currentTab!==name;
    if(changed&&currentTab==="policies"){disposePolicies();policy={...policy,ready:false,loading:false,preview:null,confirm:null}}
    currentTab=name;
    for(const item of document.querySelectorAll("[data-tab]")){
      const current=item.dataset.tab===name;item.classList.toggle("active",current);
      if(current)item.setAttribute("aria-current","page");else item.removeAttribute("aria-current");
    }
    for(const item of document.querySelectorAll(".screen"))item.hidden=item.id!=="screen-"+name;
    if(name==="policies")loadPolicies();
    pollExtras();
  }
  function policyURL(value){
    if(typeof value!=="string"||!/^\/(?!\/)/.test(value)||/[\\\u0000-\u0020]/.test(value))return "";
    try{const url=new URL(value,location.origin);return url.origin===location.origin?url.pathname+url.search+url.hash:""}catch{return ""}
  }
  function checkAPI(path){
    if(!fresh||!compatible())throw Error("Refresh Hiddify after completing the application update before making changes.");
    if(path.startsWith("connections/")&&!path.startsWith("connections/operation/")&&!available())throw Error("UniFi connection management is unavailable. Refresh the connection status and try again.");
  }
  function changeExtra(patch){extra={...extra,...patch};if(active){renderExtras();if("history" in patch||"historyError" in patch)renderCards();controls()}}
  function cancelExtra(key){extraReads.get(key)?.abort();extraReads.delete(key)}
  async function extraRequest(key,path,payload,onSuccess,errorKey,replace=false){
    if(!active||busy||!fresh||!compatible())return;
    if(extraReads.has(key)){if(!replace)return;extraReads.get(key).abort()}
    const controller=new AbortController();extraReads.set(key,controller);
    try{const result=await post(path,payload,controller);if(active&&extraReads.get(key)===controller){onSuccess(result);if(errorKey)changeExtra({[errorKey]:""})}}
    catch(error){if(active&&extraReads.get(key)===controller&&errorKey)changeExtra({[errorKey]:message(error)})}
    finally{if(extraReads.get(key)===controller)extraReads.delete(key)}
  }
  function loadHistory(hours=extra.hours,replace=false){return extraRequest("history","history",{hours},result=>changeExtra({history:result}),"historyError",replace)}
  function chooseHours(hours){changeExtra({hours,historyError:""});loadHistory(hours,true)}
  function loadEvents(){return extraRequest("events","events/list",{limit:100},result=>changeExtra({events:Array.isArray(result.events)?result.events:[],eventsLoaded:true}),"eventsError")}
  async function loadSettings(replace=false){
    if(extra.settingsDraft&&!replace)return;changeExtra({settingsLoading:true});
    await extraRequest("settings","settings/get",{},result=>changeExtra({settings:result,settingsDraft:{...result.settings}}),"settingsError",replace);
    if(active)changeExtra({settingsLoading:false});
  }
  async function saveSettings(event){
    event.preventDefault();if(!extra.settings||!extra.settingsDraft)return;
    let settings;try{settings=settingsValues(extra.settingsDraft)}catch(error){changeExtra({settingsError:message(error)});return}
    await operation("Saving monitoring settings…",async()=>{const result=await post("settings/update",{revision:extra.settings.revision,settings});changeExtra({settings:result,settingsDraft:{...result.settings},settingsError:""});feedback("notice","Monitoring settings saved.")});
  }
  function loadDiagnosticStatus(){
    return extraRequest("diagnostic-status","diagnostics/status",{},result=>{
      const identifier=result?.job_id||"",changed=!extra.diagnosticRestored||identifier!==extra.diagnosticSeenId;
      const candidates=Array.isArray(result?.candidate_ids)?result.candidate_ids:[];
      changeExtra({diagnosticSeenId:identifier,diagnosticRestored:true,
        ...(changed||!result||extra.diagnosticJob?.job_id===identifier?{diagnosticJob:result}:{}),
        ...(changed&&result?{diagnosticAlias:result.alias,diagnosticAll:candidates.length===0,diagnosticCandidates:[...candidates]}:{})});
      if(changed&&result)loadDiagnosticEndpoints(result.alias);
    },"diagnosticError");
  }
  async function loadDiagnosticEndpoints(value){
    if(!active||busy||!fresh||!compatible())return;
    const inventory=diagnosticInventory,key=diagnosticKey(value);
    if(key&&(inventory.key===key||inventory.pending===key))return;
    const generation=++inventory.generation;inventory.key="";inventory.pending=key;cancelExtra("diagnostic-endpoints");
    changeExtra({diagnosticEndpoints:[],diagnosticLoading:!!key});if(!key)return;
    await extraRequest("diagnostic-endpoints","endpoints",{alias:value},result=>{
      if(extra.diagnosticAlias!==value||inventory.generation!==generation||diagnosticKey(value)!==key)return;
      const endpoints=(result.endpoints||[]).filter(endpoint=>typeof endpoint.id==="string"&&typeof endpoint.name==="string"),allowed=new Set(endpoints.filter(compatibleEndpoint).map(endpoint=>endpoint.id));
      inventory.key=key;changeExtra({diagnosticEndpoints:endpoints,diagnosticCandidates:extra.diagnosticAll?[]:extra.diagnosticCandidates.filter(id=>allowed.has(id))});
    },"diagnosticError",true);
    if(inventory.generation===generation){inventory.pending="";changeExtra({diagnosticLoading:false})}
  }
  function diagnosticKey(value){const subscription=subscriptions().find(item=>item.alias===value);return value&&subscription?JSON.stringify([value,subscription.revision||""]):""}
  function syncDiagnosticEndpoints(){if(extra.diagnosticAlias)loadDiagnosticEndpoints(extra.diagnosticAlias)}
  function chooseDiagnostic(value){
    if(JOB_ACTIVE.includes(extra.diagnosticJob?.state))return;
    cancelExtra("diagnostic-status");cancelExtra("diagnostic-endpoints");
    Object.assign(diagnosticInventory,{key:"",pending:"",generation:diagnosticInventory.generation+1});
    changeExtra({diagnosticAlias:value,diagnosticEndpoints:[],diagnosticLoading:false,diagnosticAll:true,diagnosticCandidates:[],diagnosticJob:null,diagnosticRestored:true,diagnosticError:""});loadDiagnosticEndpoints(value);
  }
  async function startDiagnostic(){
    const count=extra.diagnosticAll?extra.diagnosticEndpoints.filter(compatibleEndpoint).length:extra.diagnosticCandidates.length;
    if(!extra.diagnosticAlias||extra.diagnosticLoading||diagnosticInventory.key!==diagnosticKey(extra.diagnosticAlias)||JOB_ACTIVE.includes(extra.diagnosticJob?.state)||count<1||count>100)return;cancelExtra("diagnostic-status");
    const payload={alias:extra.diagnosticAlias,candidate_ids:extra.diagnosticAll?[]:extra.diagnosticCandidates};
    await operation("Starting server checks…",async()=>{const job=await post("diagnostics/start",payload);changeExtra({diagnosticJob:job,diagnosticSeenId:job.job_id,diagnosticRestored:true,diagnosticError:""});feedback("notice","")});
  }
  async function cancelDiagnostic(){
    const job=extra.diagnosticJob;if(!job||!JOB_ACTIVE.includes(job.state))return;
    cancelExtra("diagnostic-status");
    await operation("Cancelling server checks…",async()=>{const result=await post("diagnostics/cancel",{job_id:job.job_id});changeExtra({diagnosticJob:result,diagnosticError:""});feedback("notice","")});
  }
  function pollExtras(){
    if(currentTab==="connections")loadHistory();else if(currentTab==="events")loadEvents();else if(currentTab==="diagnostics")loadDiagnosticStatus();else if(currentTab==="settings"&&!extra.settingsDraft)loadSettings();
  }
  function subscriptionInUse(alias){return snapshot?.subscriptions?.find(item=>item.alias===alias)?.used_by||[]}
  function editSubscription(item){changeExtra({subscriptionDelete:null,subscriptionEdit:{alias:item.alias,name:displaySubscription(item),url:"",revision:item.revision}});feedback("error","")}
  async function saveSubscription(event){
    event.preventDefault();const current=extra.subscriptionEdit,record=subscriptions().find(item=>item.alias===current?.alias);
    if(!current||!record||record.revision!==current.revision){feedback("error","The subscription changed. Reopen it before saving.");return}
    if(!current.name.trim()){feedback("error","Enter a subscription display name.");return}
    await operation("Saving subscription…",async()=>{await post("subscription/update",{alias:current.alias,name:current.name.trim(),url:current.url.trim(),revision:current.revision});changeExtra({subscriptionEdit:null});feedback("notice","Subscription saved.");if(form&&$("connection-subscription").value===current.alias)await loadEndpoints(current.alias,$("connection-endpoint").value)});
  }
  async function deleteSubscription(){
    const current=extra.subscriptionDelete,record=subscriptions().find(item=>item.alias===current?.alias);
    if(!current||!record||record.revision!==current.revision){feedback("error","The subscription changed. Review it before deleting.");return}
    if(subscriptionInUse(current.alias).length){feedback("error","This subscription is used by a connection. Change or remove that connection first.");return}
    await operation("Deleting subscription…",async()=>{await post("subscription/delete",{alias:current.alias,revision:current.revision});changeExtra({subscriptionDelete:null,subscriptionEdit:extra.subscriptionEdit?.alias===current.alias?null:extra.subscriptionEdit});feedback("notice","Subscription deleted.")});
  }
  function activePolicySite(){
    if(!HiddifyPolicies.id(snapshot?.site))throw Error("The UniFi site is unavailable. Refresh Hiddify before changing policies.");
    return snapshot.site;
  }
  function changePolicies(patch){policy={...policy,...patch};if(active){renderPolicies();controls()}}
  function disposePolicies(){policyContext?.client?.dispose();policyContext=null}
  function getPolicyClient(){
    const site=activePolicySite();
    if(policyContext?.site===site&&policyContext.client)return policyContext;
    disposePolicies();
    if(policy.site!==site)policy={...policyEmpty(site),source:policy.site?"":policy.source};
    const context={site,client:null,loading:false};policyContext=context;
    try{
      let storage;try{storage=globalThis.localStorage;if(!storage)throw Error()}catch{throw Error("Browser rollback storage is unavailable. Allow site storage, then refresh Policies.")}
      context.client=HiddifyPolicies.createClient({site,fetch,storage,currentSite:activePolicySite,
      alive:()=>active&&policyContext===context,onJournal:journal=>changePolicies({journal,confirm:null})})}
    catch(error){policyContext=null;throw error}
    return context;
  }
  function policyReason(route,state=policy){
    if(!HiddifyPolicies.id(route._id)||state.routes.filter(item=>item._id===route._id).length!==1)return "Unsupported or duplicate policy identifier";
    return HiddifyPolicies.eligibility(route,state.operation);
  }
  function networkName(id,state=policy){
    const network=state.networks.find(item=>item._id===id),name=network?.name;
    return name?(state.networks.filter(item=>item.name===name).length>1?name+" ("+id+")":name):id||"Default / unknown";
  }
  function visiblePolicies(){return policy.routes.filter(route=>(!policy.source||route.network_id===policy.source)&&[policyName(route),networkName(route.network_id)].join(" ").toLowerCase().includes(policy.search.toLowerCase()))}
  function policiesAvailable(){let site="";try{site=activePolicySite()}catch{}return policy.ready&&fresh&&compatible()&&site===policy.site&&!!site}
  async function loadPolicies(){
    if(!active||busy)return;
    let context;
    try{
      context=getPolicyClient();if(context.loading)return;context.loading=true;
      changePolicies({loading:true,ready:false,preview:null,confirm:null,error:"",feedback:"Loading policies…"});
      const result=await context.client.refresh();
      if(policyContext!==context||!active)return;
      const next={...policy,...result};
      changePolicies({...result,ready:true,selected:next.selected.filter(id=>next.routes.some(route=>route._id===id&&!policyReason(route,next))),feedback:"Loaded "+result.routes.length+" policies"});
    }catch(error){if(active&&(!context||policyContext===context))changePolicies({ready:false,preview:null,confirm:null,error:message(error),feedback:""})}
    finally{if(context)context.loading=false;if(active&&(!context||policyContext===context))changePolicies({loading:false})}
  }
  function editPolicies(key,value){
    if(busy||policy.loading||policy.preview)return;
    const patch={[key]:value,preview:null,confirm:null,error:"",feedback:""};
    if(key==="operation"){
      const next={...policy,operation:value};patch.selected=policy.selected.filter(id=>next.routes.some(route=>route._id===id&&!policyReason(route,next)));
      if(patch.selected.length!==policy.selected.length)patch.feedback="Rules that do not support this action were deselected.";
    }
    changePolicies(patch);
  }
  function selectPolicy(id,checked){
    const route=policy.routes.find(item=>item._id===id);
    if(busy||policy.loading||policy.preview||!route||policyReason(route))return;
    editPolicies("selected",checked?[...new Set([...policy.selected,id])]:policy.selected.filter(value=>value!==id));
  }
  function reviewPolicies(){
    if(busy||!policy.ready||policy.loading||policy.preview||policy.journal)return;
    try{
      checkAPI("policies");if(activePolicySite()!==policy.site)throw Error("The active UniFi site changed. Refresh policies.");
      const preview=HiddifyPolicies.preview({site:policy.site,routes:policy.routes,networks:policy.networks,selected:policy.selected,operation:policy.operation,target:policy.target});
      changePolicies({preview:preview.entries.length?preview:null,error:"",feedback:preview.entries.length?"":policy.operation==="assign"?"All selected policies already use the selected VPN. Choose a different destination to reassign them.":"All selected policies already have the requested setting."});
    }catch(error){changePolicies({error:message(error),feedback:""})}
    $(policy.preview?"policy-preview":policy.error?"policy-error":"policy-feedback").scrollIntoView?.({block:"nearest",behavior:"smooth"});
  }
  async function applyPolicies(restore=false){
    const context=policyContext,plan=restore?policy.confirm?.action==="restore"?policy.confirm.journal:null:policy.preview;
    if(busy||!policy.ready||!context||!plan||plan.site!==context.site)return;
    try{checkAPI("policies");if(activePolicySite()!==context.site)throw Error("The active UniFi site changed. Refresh policies.")}
    catch(error){changePolicies({preview:null,confirm:null,error:message(error)});return}
    busy=restore?"Restoring policy settings…":"Applying policy changes…";
    if(reading){reading.abort();reading=null}
    policy={...policy,preview:null,confirm:null,error:"",feedback:busy};render();
    try{
      const result=await (restore?context.client.restore(plan):context.client.apply(plan));
      if(active&&policyContext===context)changePolicies({...result,ready:true,search:"",source:"",selected:[],target:"",operation:"assign",feedback:restore?"Previous policy settings restored and verified.":"All selected changes applied and verified."});
    }catch(error){
      if(active&&policyContext===context){
        changePolicies({error:"Stopped: "+message(error),feedback:""});
        try{const result=await context.client.refresh();if(active&&policyContext===context)changePolicies({...result,ready:true})}
        catch{if(active&&policyContext===context)changePolicies({ready:false})}
      }
    }finally{busy="";if(active){render();await load(true)}}
  }
  function confirmJournal(action){if(busy||policy.loading||!policy.journal)return;changePolicies({confirm:{action,journal:policy.journal},error:""});$("policy-journal-confirm").scrollIntoView?.({block:"nearest",behavior:"smooth"})}
  async function discardJournal(){
    if(busy||policy.confirm?.action!=="discard"||!policyContext)return;
    const context=policyContext,journal=policy.confirm.journal;busy="Discarding rollback information…";render();
    try{await context.client.discard(journal);if(active&&policyContext===context)changePolicies({journal:null,confirm:null,error:"",feedback:"Rollback information discarded. No policies were changed."})}
    catch(error){if(active&&policyContext===context)changePolicies({confirm:null,error:message(error)})}
    finally{busy="";if(active)render()}
  }
  async function request(path,payload,controller=new AbortController(),timeout=15000){
    controllers.add(controller);const timer=setTimeout(()=>controller.abort(),timeout);
    try{
      const response=await fetch(API+path,{method:payload===undefined?"GET":"POST",credentials:"same-origin",cache:"no-store",signal:controller.signal,
        ...(payload===undefined?{}:{headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},body:JSON.stringify(payload)})});
      const body=await response.json();
      if(!response.ok)throw Error(body?.error||(response.status===403?"Your UniFi session has expired. Reopen Hiddify from Settings → VPN.":"Unable to complete the request."));
      if(!active||controller.signal.aborted)throw Error("Request cancelled.");
      const token=response.headers.get("X-CSRF-Token");if(token)csrf=token;
      return body;
    }finally{clearTimeout(timer);controllers.delete(controller)}
  }
  async function post(path,payload,controller){
    checkAPI(path);if(!csrf)throw Error("Your UniFi session has expired. Refresh the page.");
    return request(path,payload,controller,path.startsWith("connections/")?180000:30000);
  }
  async function load(force=false){
    if(!active||reading||busy&&!force)return;
    const controller=new AbortController(),epoch=jobEpoch;reading=controller;
    try{
      const result=await request("state",undefined,controller,10000);
      if(reading!==controller)return;
      const previousSite=snapshot?.site;snapshot=result;fresh=true;feedback("read-error","");if(epoch===jobEpoch)adoptSelection(result.connection_operation);
      if(previousSite!==result.site&&policyContext){disposePolicies();policy=policyEmpty("");if(currentTab==="policies")loadPolicies()}
      render();syncDiagnosticEndpoints();pollExtras();
    }catch(error){if(active&&reading===controller){fresh=false;feedback("read-error","Unable to refresh connection status. Check your UniFi session and refresh.");render()}}
    finally{if(reading===controller){reading=null;controls()}}
  }
  async function operation(label,action){
    if(busy)return;
    busy=label;feedback("error","");feedback("notice",label);
    if(reading){reading.abort();reading=null}
    render();
    try{await action()}catch(error){if(active){feedback("error",message(error));feedback("notice","")}}
    finally{busy="";if(active){render();await load(true)}}
  }
  function facts(items){
    const list=node("dl",null,"facts");
    for(const [name,value] of items)list.append(node("dt",name),node("dd",value??"—"));
    return list;
  }
  function selectionView(job){
    const section=node("section",null,"selection-progress");section.dataset.operation=job.job_id;section.setAttribute("aria-label","Server selection");section.setAttribute("aria-live","polite");
    section.append(node("strong",selectionTitle(job)));if(job.message)section.append(node("p",message({message:job.message}),job.state==="failed"?"alert":"muted"));
    if(Number.isInteger(job.total)&&job.total>0)section.append(node("p",Math.max(0,Math.min(job.total,job.tested||0))+" of "+job.total+" servers checked · "+Math.max(0,job.healthy||0)+" healthy","muted"));
    if(selectionActive(job)&&job.cancellable===true)section.append(button("Cancel selection",()=>cancelSelection(job),!fresh||!compatible()||!!connectionPending["job:"+job.job_id]));
    return section;
  }
  function latencyView(row){
    const series=latencySeries(extra.history,row.connection_id),current=fresh&&["online","failover"].includes(row.state)&&Number.isFinite(row.latency_ms)?row.latency_ms+" ms":"—";
    const section=node("section",null,"latency");section.dataset.latency=row.connection_id;section.setAttribute("aria-label",row.name+" latency history");
    const head=node("div",null,"latency-head"),label=node("span","Latency");label.title="HTTPS probe latency through the selected server. Only saved measurements are plotted.";
    head.append(label,node("span",current,"latency-value"));section.append(head);
    const plot=node("div",null,"latency-plot"),axis=node("div",null,"latency-y"),drawing=node("div",null,"latency-drawing");axis.setAttribute("aria-hidden","true");axis.append(node("span",series?.points.length?series.ceiling+" ms":"—"),node("span","0"));
    const svgNode=(tag,attributes)=>{const item=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const [key,value] of Object.entries(attributes||{}))item.setAttribute(key,String(value));return item};
    const svg=svgNode("svg",{viewBox:"0 0 600 48",preserveAspectRatio:"none",role:"img","aria-label":row.name+" latency over the last 5 minutes · "+(series?.points.length||0)+" recorded measurements"});
    for(const y of [3,45])svg.append(svgNode("line",{class:"latency-grid",x1:0,x2:600,y1:y,y2:y,"vector-effect":"non-scaling-stroke"}));
    for(const [index,run] of (series?.runs||[]).filter(run=>run.length>1).entries()){
      const points=run.map(point=>point.x+","+point.y).join(" ");
      svg.append(svgNode("polygon",{class:"latency-area",points:run[0].x+",45 "+points+" "+run.at(-1).x+",45"}),svgNode("polyline",{class:"latency-line","data-latency-line":index,points,"vector-effect":"non-scaling-stroke"}));
    }
    for(const point of series?.points||[]){
      const circle=svgNode("circle",{class:"latency-point",cx:point.x,cy:point.y,r:2,"data-latency-timestamp":point.timestamp,"data-latency-value":point.latency_ms}),title=svgNode("title");title.textContent=point.latency_ms+" ms · "+timeText(point.timestamp);circle.append(title);svg.append(circle);
    }
    drawing.append(svg);if(!series?.points.length)drawing.append(node("span","No latency measurements yet.","latency-empty"));plot.append(axis,drawing);section.append(plot);
    const foot=node("div",null,"latency-foot");foot.append(node("span",series?latencyClock(series.start):"—"),node("span",extra.historyError||!fresh?"Updates unavailable":"Last 5 minutes"),node("span",series?latencyClock(series.end):"—"));section.append(foot);
    return section;
  }
  function renderCards(){
    const container=$("connection-cards"),focused=document.activeElement?.id;
    container.replaceChildren();
    if(connectionJob&&!rows().some(row=>selectionMatches(connectionJob,row))){const card=node("article",null,"card");card.append(node("h2",connectionJob.name||"New connection"),selectionView(connectionJob));container.append(card)}
    for(const row of rows()){
      const card=node("article",null,"card");card.dataset.connection=String(row.slot);
      const head=node("div",null,"card-head");head.append(node("h2",row.name),node("span",fresh?STATES[row.state]||"Unavailable":"Unavailable","status "+(fresh?row.state:"unavailable")));
      card.append(head,facts([["Server",row.endpoint_name||"Unavailable"],["Subscription",displaySubscription(subscriptions().find(item=>item.alias===row.alias)||{alias:row.alias})],["Selection",row.selection_mode==="automatic"?"Automatic"+(row.failover_state&&row.failover_state!=="idle"?" · "+row.failover_state:""):"Manual"],
        ["Public IP",fresh&&["online","failover"].includes(row.state)?row.public_ip||"—":"—"]]),latencyView(row));
      if(row.message)card.append(node("p",message({message:row.message}),"muted"));
      if(selectionMatches(connectionJob,row))card.append(selectionView(connectionJob));
      if(connectionPending[row.connection_id])card.append(node("p",connectionPending[row.connection_id].label,"muted"));
      const actions=node("div",null,"actions"),pending=["creating","deleting"].includes(row.state),prefix="connection-"+row.slot+"-",job=targetJob(row);
      actions.append(button(row.enabled||job?"Stop":"Connect",()=>toggle(row),!available()||!identified(row)||targetPending(row)||(job?job.cancellable!==true:pending||!row.network_id),!row.enabled&&!job,prefix+"toggle"),
        button("Edit",()=>open(row),!available()||!identified(row)||pending||targetPending(row)||!!job,false,prefix+"edit"),
        button("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{changePolicies({source:row.network_id||"",search:"",preview:null,confirm:null});tab("policies")},false,false,prefix+"policies"),
        button("Delete",()=>{deletion={slot:row.slot,connection_id:row.connection_id,name:row.name};feedback("error","");renderDelete()},!available()||!identified(row)||targetPending(row)||!!job,false,prefix+"delete"));
      card.append(actions);container.append(card);
    }
    $("connections-empty").hidden=rows().length!==0||!!connectionJob;
    text("empty-action",subscriptions().length?"Choose a server":"Add a subscription");
    if(focused?.startsWith("connection-")&&focused!=="connection-name"&&document.activeElement?.id!==focused)$(focused)?.focus({preventScroll:true});
  }
  function renderSubscriptions(){
    const container=$("subscription-rows");container.replaceChildren();
    for(const item of subscriptions()){
      const row=node("tr"),action=node("td"),actions=node("div",null,"actions");row.dataset.subscription=item.alias;
      actions.append(button("Refresh servers",()=>refreshSubscription(item.alias),!fresh||!compatible()),button("Edit subscription",()=>editSubscription(item),!fresh||!compatible()),button("Delete subscription",()=>changeExtra({subscriptionDelete:{alias:item.alias,name:displaySubscription(item),revision:item.revision},subscriptionEdit:null}),!fresh||!compatible()||!!item.used_by?.length));action.append(actions);
      row.append(node("td",displaySubscription(item)),node("td",item.count),node("td",(item.used_by||[]).map(row=>row.name).join(", ")||"—"),node("td",item.updated_utc?new Date(item.updated_utc).toLocaleString():timeText(item.updated)),action);container.append(row);
    }
    $("subscriptions-empty").hidden=subscriptions().length!==0;
    const signature=JSON.stringify(subscriptions().map(item=>[item.alias,item.name]));
    if(signature!==subscriptionSignature){
      subscriptionSignature=signature;
      select("connection-subscription",subscriptions().map(item=>({value:item.alias,label:displaySubscription(item)})),"Select a subscription",$("connection-subscription").value,"Saved subscription unavailable");
    }
  }
  function renderPolicies(){
    const link=policyURL(snapshot?.policy_editor_url);$("policy-editor-link").hidden=!link;
    if(link)$("policy-editor-link").setAttribute("href",link);else $("policy-editor-link").removeAttribute("href");
    const visible=visiblePolicies(),writable=policy.routes.filter(route=>!policyReason(route)),visibleWritable=visible.filter(route=>!policyReason(route));
    const destinations=HiddifyPolicies.destinations(policy.networks),disabled=!!busy||policy.loading||!policiesAvailable()||!!policy.preview;
    function policyOptions(id,items,placeholder,value,missing=""){
      const signature=JSON.stringify([items,placeholder,missing,missing?value:""]);
      if(policySelectSignatures.get(id)!==signature){select(id,items,placeholder,value,missing);policySelectSignatures.set(id,signature)}
      else $(id).value=value;
    }
    $("policy-search").value=policy.search;$("policy-search").disabled=disabled;
    policyOptions("policy-source",[...new Set([...policy.routes.map(route=>route.network_id),policy.source].filter(Boolean))].map(id=>({value:id,label:networkName(id)})),"All interfaces",policy.source);
    $("policy-source").disabled=disabled;
    policyOptions("policy-target",destinations.map(network=>({value:network._id,label:network.name+(rows().some(row=>row.network_id===network._id)?" (Hiddify)":"")})),"Select VPN",policy.target,policy.target&&!destinations.some(network=>network._id===policy.target)?"Selected VPN unavailable":"");
    $("policy-target").disabled=disabled;$("policy-target-field").hidden=policy.operation!=="assign";
    $("policy-operation").value=policy.operation;$("policy-operation").disabled=disabled;
    $("policy-refresh").disabled=!!busy||policy.loading||!!policy.preview;text("policy-refresh",policy.loading?"Refreshing policies…":"Refresh policies");
    feedback("policy-error",[policy.error,policy.network_error?"VPN interface inventory unavailable: "+policy.network_error:""].filter(Boolean).join(" "));
    feedback("policy-feedback",policy.feedback);
    const container=$("policy-rows"),focused=document.activeElement?.id;container.replaceChildren();
    for(const route of visible){
      const reason=policyReason(route),row=node("tr"),cell=node("td"),check=node("input");row.dataset.policy=route._id;
      check.type="checkbox";check.setAttribute("aria-label","Select "+policyName(route));check.id="policy-row-"+route._id;
      check.checked=!reason&&policy.selected.includes(route._id);check.disabled=disabled||!!reason;check.title=reason;
      check.addEventListener("change",()=>selectPolicy(route._id,check.checked));cell.append(check);
      const name=node("td",policyName(route));if(reason)name.append(node("small","Read-only: "+reason));
      row.append(cell,name,node("td",networkName(route.network_id)),node("td",typeof route.enabled==="boolean"?route.enabled?"Enabled":"Disabled":"Unavailable"),node("td",typeof route.kill_switch_enabled==="boolean"?route.kill_switch_enabled?"On":"Off":"Unavailable"));container.append(row);
    }
    if(focused?.startsWith("policy-row-")&&document.activeElement?.id!==focused)$(focused)?.focus({preventScroll:true});
    $("policy-select-visible").checked=visibleWritable.length>0&&visibleWritable.every(route=>policy.selected.includes(route._id));$("policy-select-visible").disabled=disabled||!visibleWritable.length;
    feedback("policies-empty",visible.length?"":policy.ready?policy.routes.length?"No matching policies.":"No native policies yet. Create a traffic route in UniFi Settings → Policy-Based Routing, then refresh.":policy.loading?"Loading native policies…":"Policies are unavailable. Refresh to retry.");
    text("policy-selection",policy.selected.length+" selected · "+policy.selected.filter(id=>!visible.some(route=>route._id===id)).length+" hidden by filters · "+(policy.routes.length-writable.length)+" read-only");
    $("policy-review").disabled=disabled||!policy.selected.length||!!policy.journal||policy.operation==="assign"&&!destinations.some(network=>network._id===policy.target);
    $("policy-preview").hidden=!policy.preview;
    if(policy.preview){
      text("policy-preview-heading","Confirm "+policy.preview.entries.length+" changes");text("policy-preview-warning",policyWarning(policy.preview.operation));
      const target=$("policy-preview-rows");target.replaceChildren();
      for(const entry of policy.preview.entries){
        const values=policy.preview.operation==="assign"?["Interface",networkName(entry.before.network_id),networkName(entry.after.network_id)]:policy.preview.operation==="enable"||policy.preview.operation==="disable"?["Status",entry.before.enabled?"Enabled":"Disabled",entry.after.enabled?"Enabled":"Disabled"]:["Kill Switch",entry.before.kill_switch_enabled?"On":"Off",entry.after.kill_switch_enabled?"On":"Off"];
        const row=node("tr");row.append(node("td",policyName(entry.before)),...values.map(value=>node("td",value)));target.append(row);
      }
    }
    $("policy-cancel-review").disabled=!!busy;$("policy-apply").disabled=!!busy||!policiesAvailable();
    $("policy-journal").hidden=!policy.journal;
    if(policy.journal){
      text("policy-journal-message",policy.journal.invalid?policy.journal.message:"An incomplete or unverified batch is saved in this browser. Restoration stops if a rule has changed independently.");
      const target=$("policy-journal-entries");target.replaceChildren();for(const entry of policy.journal.entries)target.append(node("li",policyName(entry.before)+" — "+entry.status));
    }
    let site="";try{site=activePolicySite()}catch{}
    $("policy-restore").disabled=!!busy||policy.loading||!policiesAvailable()||!!policy.journal?.invalid;
    $("policy-discard").disabled=!!busy||policy.loading||site!==policy.site;
    $("policy-journal-confirm").hidden=!policy.confirm;
    const restoring=policy.confirm?.action==="restore";
    text("policy-confirm-heading",restoring?"Restore previous settings?":"Discard rollback information?");
    text("policy-confirm-text",restoring?"Restore the policies in this journal to their previous settings. Traffic may be interrupted. Independently changed rules will not be overwritten.":"This removes the saved recovery information from this browser. No policy settings will be changed.");
    text("policy-confirm-action",restoring?"Confirm restore":"Confirm discard");$("policy-confirm-action").disabled=!!busy||restoring&&!policiesAvailable();$("policy-cancel-confirm").disabled=!!busy;
  }
  function editValid(){return !form||form.slot==null||rows().some(row=>row.slot===form.slot&&identified(row)&&row.connection_id===form.connection_id)}
  function formReady(){
    const endpoint=$("connection-endpoint").value,enabled=$("connection-enabled").checked;
    const count=form?.poolAll?endpoints.filter(compatibleEndpoint).length:form?.candidate_ids.length||0;
    return form&&!targetPending(form)&&!targetJob(form)&&editValid()&&$("connection-name").value.trim()&&$("connection-subscription").value===endpointsAlias&&!endpointBusy&&(form.selection_mode!=="automatic"||count>0&&count<=100)&&(form.selection_mode==="automatic"&&enabled||endpoints.some(item=>item.id===endpoint&&compatibleEndpoint(item)))&&(form.selection_mode!=="automatic"||form.poolAll||form.candidate_ids.length>0&&form.candidate_ids.every(id=>endpoints.some(item=>item.id===id&&compatibleEndpoint(item))))&&(form.selection_mode!=="automatic"||enabled||form.poolAll||form.candidate_ids.includes(endpoint));
  }
  function renderConnectionPool(){
    const automatic=form?.selection_mode==="automatic",formBusy=!!busy||targetPending(form)||!!targetJob(form);
    $("connection-mode").value=form?.selection_mode||"manual";$("connection-mode").disabled=formBusy;
    $("connection-auto-note").hidden=!automatic;$("connection-server-field").hidden=automatic&&$("connection-enabled").checked;text("connection-server-label",automatic?"Initial server":"Server");
    feedback("connection-pool-limit",automatic&&(form.poolAll?endpoints.filter(compatibleEndpoint).length:form.candidate_ids.length)>100?"Select up to 100 compatible servers in the server pool.":"");
    $("connection-pool").hidden=!automatic;$("connection-pool-all").checked=form?.poolAll!==false;$("connection-pool-all").disabled=formBusy||endpointBusy;
    text("connection-pool-summary","Server pool · "+(form?.poolAll?"All compatible servers":(form?.candidate_ids.length||0)+" selected"));
    const container=$("connection-pool-options");container.replaceChildren();if(!form)return;
    for(const endpoint of endpoints){
      const label=node("label"),check=node("input");check.type="checkbox";check.setAttribute("aria-label","Use "+endpoint.name);check.checked=compatibleEndpoint(endpoint)&&(form.poolAll||form.candidate_ids.includes(endpoint.id));check.disabled=formBusy||!compatibleEndpoint(endpoint);
      check.addEventListener("change",()=>{const list=form.poolAll?endpoints.filter(compatibleEndpoint).map(item=>item.id):form.candidate_ids;form.poolAll=false;form.candidate_ids=check.checked?[...new Set([...list,endpoint.id])]:list.filter(id=>id!==endpoint.id);controls()});label.append(check,node("span",endpoint.name),node("small",compatibleEndpoint(endpoint)?endpointProtocol(endpoint):"Unsupported"));container.append(label);
    }
  }
  function controls(){
    for(const item of document.querySelectorAll("[data-tab]"))item.disabled=!!busy;
    $("add-connection").disabled=!!busy||!available();$("empty-action").disabled=!!busy||!fresh||!compatible();
    $("editor-subscription-hint").hidden=subscriptions().length!==0;$("editor-add-subscription").disabled=!!busy;
    $("connection-save").disabled=!!busy||!available()||!formReady();renderConnectionPool();
    for(const id of ["connection-name","connection-subscription","connection-enabled"]){$(id).disabled=!!busy||targetPending(form)||!!targetJob(form)}
    for(const id of ["editor-close","editor-cancel"]){$(id).disabled=!!busy||targetPending(form)}$("delete-cancel").disabled=!!busy;
    $("connection-endpoint").disabled=!!busy||targetPending(form)||!!targetJob(form)||endpointBusy||!$("connection-subscription").value;
    feedback("connection-submit-status",targetPending(form)?"Requesting server selection…":targetJob(form)?"Server selection is running for this connection.":"");
    $("subscription-add").disabled=!!busy||!fresh||!compatible()||!$("subscription-alias").value.trim()||!$("subscription-url").value.trim();
    $("subscription-alias").disabled=!!busy;$("subscription-url").disabled=!!busy;
    feedback("editor-warning",form&&!editValid()?"This native connection is no longer available. Close the editor and refresh.":"");
  }
  function renderDelete(){
    $("delete-dialog").hidden=!deletion;if(!deletion)return;
    text("delete-heading","Delete "+deletion.name+"?");
    const row=rows().find(item=>item.slot===deletion.slot&&identified(item)&&item.connection_id===deletion.connection_id);
    feedback("delete-reason",!row?"The connection changed. Close this confirmation and review the current list.":row.policies_available===false?"Policy assignments are unavailable. Refresh before deleting this connection.":row.policies?.length?"Reassign or remove its UniFi policies before deleting this connection.":"");
    $("delete-confirm").disabled=!!busy||!available()||!row||targetPending(row)||!!targetJob(row)||row.policies_available===false||!!row.policies?.length;
  }
  function renderHistory(){
    $("history-1h").setAttribute("aria-pressed",String(extra.hours===1));$("history-24h").setAttribute("aria-pressed",String(extra.hours===24));
    $("history-1h").disabled=!!busy;$("history-24h").disabled=!!busy;feedback("history-error",extra.historyError);
    const history=extra.history,axis=$("history-axis");axis.replaceChildren();
    if(history)for(const fraction of [0,.25,.5,.75,1])axis.append(node("span",new Date((history.start+(history.end-history.start)*fraction)*1000).toLocaleTimeString([],{hour:"2-digit",minute:"2-digit"})));
    const container=$("history-rows");container.replaceChildren();
    const items=history?.connections?.length?history.connections:rows().map(row=>({connection_id:row.connection_id,name:row.name,segments:[],availability:null}));
    feedback("history-summary",items.some(row=>row.summarized)?"Timeline grouped into intervals; mixed intervals are shown as No data. Availability uses the original observations.":"");
    for(const item of items){
      const row=node("div",null,"history-row"),head=node("div",null,"history-row-head"),availability=node("span",Number.isFinite(item.availability)&&item.observed_seconds>0?item.availability.toFixed(1)+"%":"No data");row.dataset.history=item.connection_id;availability.title="Availability over observed active periods";
      head.append(node("span",item.name),availability);row.append(head);
      const track=node("div",null,"history-track");track.setAttribute("role","img");track.setAttribute("aria-label",item.name+" recorded health");
      for(const segment of timelineSegments(history?.start,history?.end,item.segments)){
        const span=node("span",null,segment.state==="unknown"?"no-data":segment.state);span.dataset.healthState=segment.state;span.setAttribute("style","width:"+(segment.end-segment.start)/(history.end-history.start)*100+"%");span.title=HISTORY_STATES[segment.state]+" · "+timeText(segment.start)+" – "+timeText(segment.end);track.append(span);
      }
      row.append(track);container.append(row);
    }
    if(!items.length)container.append(node("p","No connection history recorded yet.","muted"));
  }
  function renderEvents(){
    feedback("events-error",extra.eventsError);const container=$("event-rows");container.replaceChildren();
    for(const event of extra.events.slice().sort((a,b)=>b.timestamp-a.timestamp)){
      const row=node("li"),content=node("div");content.append(node("strong",event.name||"Hiddify"),node("p",message({message:event.message||event.kind})));row.append(node("time",timeText(event.timestamp)),content);container.append(row);
    }
    feedback("events-empty",extra.events.length?"":extra.eventsLoaded?"No events recorded yet.":"Loading events…");
  }
  const settingFields={"settings-health-url":"health_url","settings-interval":"health_interval","settings-timeout":"health_timeout","settings-failures":"failure_threshold","settings-cooldown":"failover_cooldown"};
  function renderSettings(){
    feedback("settings-error",extra.settingsError);
    for(const [id,key] of Object.entries(settingFields)){$(id).value=extra.settingsDraft?.[key]??"";$(id).disabled=!!busy||extra.settingsLoading||!extra.settingsDraft}
    $("settings-save").disabled=!!busy||extra.settingsLoading||!fresh||!compatible()||!extra.settingsDraft;$("settings-reload").disabled=!!busy||extra.settingsLoading;
    text("diagnostic-core",extra.settings?.core_version);
  }
  function renderDiagnostic(){
    const job=extra.diagnosticJob,jobActive=JOB_ACTIVE.includes(job?.state),items=rankedResults(job);
    const signature=JSON.stringify(subscriptions().map(item=>[item.alias,item.name]));
    if(signature!==diagnosticSubscriptionSignature){diagnosticSubscriptionSignature=signature;select("diagnostic-subscription",subscriptions().map(item=>({value:item.alias,label:displaySubscription(item)})),"Select a subscription",extra.diagnosticAlias)}else $("diagnostic-subscription").value=extra.diagnosticAlias;
    $("diagnostic-subscription").disabled=!!busy||jobActive;
    const count=extra.diagnosticAll?extra.diagnosticEndpoints.filter(compatibleEndpoint).length:extra.diagnosticCandidates.length;
    $("diagnostic-start").disabled=!!busy||!fresh||!compatible()||jobActive||extra.diagnosticLoading||!extra.diagnosticAlias||count<1||count>100;
    $("diagnostic-cancel").disabled=!!busy||!fresh||!compatible()||!jobActive||job?.state==="cancelling";
    $("diagnostic-pool-all").checked=extra.diagnosticAll;$("diagnostic-pool-all").disabled=!!busy||jobActive||extra.diagnosticLoading;
    text("diagnostic-pool-summary","Test pool · "+(extra.diagnosticAll?"All compatible servers":extra.diagnosticCandidates.length+" selected"));
    const pool=$("diagnostic-pool-options");pool.replaceChildren();
    for(const endpoint of extra.diagnosticEndpoints){
      const label=node("label"),check=node("input");check.type="checkbox";check.setAttribute("aria-label","Test "+endpoint.name);check.checked=compatibleEndpoint(endpoint)&&(extra.diagnosticAll||extra.diagnosticCandidates.includes(endpoint.id));check.disabled=!!busy||jobActive||!compatibleEndpoint(endpoint);
      check.addEventListener("change",()=>{const list=extra.diagnosticAll?extra.diagnosticEndpoints.filter(compatibleEndpoint).map(item=>item.id):extra.diagnosticCandidates;changeExtra({diagnosticAll:false,diagnosticCandidates:check.checked?[...new Set([...list,endpoint.id])]:list.filter(id=>id!==endpoint.id)})});label.append(check,node("span",endpoint.name),node("small",compatibleEndpoint(endpoint)?endpointProtocol(endpoint):endpoint.reason||"Unsupported"));pool.append(label);
    }
    feedback("diagnostic-error",[extra.diagnosticError,job?.error_code?String(job.error_code).replace(/_/g," "):""].filter(Boolean).join(" "));
    feedback("diagnostic-recheck",diagnosticRecheck(job,subscriptions()));
    const status=job?({queued:"Waiting to test servers…",running:"Testing servers…",cancelling:"Cancelling server checks…",cancelled:"Server checks cancelled.",completed:"HTTPS tests complete. Results ranked by response time.",failed:"Server checks failed."}[job.state]||job.state)+" "+items.filter(item=>!["queued","checking"].includes(item.state)).length+" / "+items.length+" finished.":"Choose a subscription to test its servers.";
    text("diagnostic-status",status);const container=$("diagnostic-results");container.replaceChildren();
    for(const item of items){const row=node("tr");row.dataset.result=item.endpoint_id||item.id;row.append(node("td",item.name),node("td",endpointProtocol(item)),node("td",{queued:"Queued",checking:"Checking…",healthy:"Healthy",failed:"Failed",cancelled:"Cancelled",skipped:"Skipped"}[item.state]||"Unavailable"),node("td",item.healthy&&Number.isFinite(item.latency_ms)?item.latency_ms+" ms":"—"),node("td",(item.success_count||0)+" / "+(item.requested_samples||item.sample_count||3)),node("td",item.error_code?String(item.error_code).replace(/_/g," "):"—"));container.append(row)}
  }
  function renderSubscriptionEditors(){
    const edit=extra.subscriptionEdit;$("subscription-editor").hidden=!edit;
    if(edit){$("subscription-edit-name").value=edit.name;$("subscription-edit-url").value=edit.url}
    for(const id of ["subscription-edit-name","subscription-edit-url","subscription-edit-cancel","subscription-delete-cancel"])$(id).disabled=!!busy;
    $("subscription-edit-save").disabled=!!busy||!fresh||!compatible()||!edit?.name.trim();
    const deletion=extra.subscriptionDelete;$("subscription-delete-dialog").hidden=!deletion;
    if(deletion){text("subscription-delete-heading","Delete "+deletion.name+"?");text("subscription-delete-reason",subscriptionInUse(deletion.alias).length?"This subscription is used by a connection. Change or remove that connection first.":"This removes the subscription and its stored servers.")}
    $("subscription-delete-confirm").disabled=!!busy||!fresh||!compatible()||!deletion||!!subscriptionInUse(deletion.alias).length;
  }
  function renderExtras(){renderHistory();renderEvents();renderSettings();renderDiagnostic();renderSubscriptionEditors()}
  function render(){
    $("version-warning").hidden=!snapshot||compatible();
    text("panel-status",fresh?"Status current":"Status unavailable");
    feedback("connection-operation-error",snapshot?.connection_operation_error?message({message:snapshot.connection_operation_error}):"");
    renderCards();renderSubscriptions();renderPolicies();renderDelete();renderExtras();controls();
    text("diagnostic-ui",UI_VERSION);text("diagnostic-backend",snapshot?.version);
    text("diagnostic-api",snapshot?.network_api_available?"Available":"Unavailable");
    text("diagnostic-native",snapshot?.native_ui?.state||"Unavailable");
    text("diagnostic-refresh",fresh?"Current · every 3 seconds":"Unavailable");
  }
  async function loadEndpoints(alias,wanted=""){
    const seq=++endpointSeq;endpointRead?.abort();endpoints=[];endpointsAlias=alias;endpointBusy=!!alias;
    select("connection-endpoint",[],alias?"Loading servers…":"Select a server",wanted,wanted?"Saved server · loading":"");controls();
    if(!alias)return;
    const controller=new AbortController();endpointRead=controller;
    try{
      const result=await post("endpoints",{alias},controller);
      if(seq!==endpointSeq||!active||!form||$("connection-subscription").value!==alias)return;
      endpoints=(result.endpoints||[]).filter(item=>typeof item.id==="string"&&typeof item.name==="string");
      select("connection-endpoint",endpoints.map(item=>({value:item.id,label:item.name+" · "+endpointProtocol(item)+(compatibleEndpoint(item)?"":" · Unsupported"),disabled:!compatibleEndpoint(item)})),"Select a server",wanted,wanted?"Saved server unavailable · choose another":"");
    }catch(error){if(active&&seq===endpointSeq&&!controller.signal.aborted)feedback("error",message(error))}
    finally{if(active&&seq===endpointSeq){endpointBusy=false;controls()}}
  }
  function open(row=null){
    if(targetPending(row)||row&&targetJob(row))return;editorSeq++;
    form=row?{slot:row.slot,connection_id:row.connection_id,nameEdited:true,selection_mode:row.selection_mode||"manual",candidate_ids:row.candidate_ids||[],poolAll:!row.candidate_ids?.length}:{slot:null,nameEdited:false,selection_mode:"manual",candidate_ids:[],poolAll:true};deletion=null;tab("connections");
    feedback("error","");feedback("notice","");$("connection-editor").hidden=false;$("connection-layout").classList.toggle("editing",true);
    text("editor-heading",row?"Edit connection":"Add connection");text("connection-save",row?"Save changes":"Create connection");
    $("connection-name").value=row?.name||"";$("connection-enabled").checked=row?row.enabled===true:true;
    select("connection-subscription",subscriptions().map(item=>({value:item.alias,label:displaySubscription(item)})),"Select a subscription",row?.alias||"",row?"Saved subscription unavailable":"");
    loadEndpoints(row?.alias||"",row?.endpoint_id||"");renderDelete();controls();
  }
  function close(){editorSeq++;form=null;endpointSeq++;endpointRead?.abort();endpointBusy=false;$("connection-editor").hidden=true;$("connection-layout").classList.toggle("editing",false);controls()}
  async function save(event){
    event.preventDefault();
    const payload={name:$("connection-name").value.trim(),alias:$("connection-subscription").value,endpoint_id:$("connection-endpoint").value,enabled:$("connection-enabled").checked,selection_mode:form?.selection_mode||"manual",candidate_ids:form?.selection_mode==="automatic"&&!form.poolAll?form.candidate_ids:[]};
    if(!formReady()){feedback("error","Enter a connection name and choose a compatible server or an automatic server pool.");return}
    if(form.slot!=null){payload.slot=form.slot;payload.connection_id=form.connection_id}
    if(payload.selection_mode==="automatic"&&payload.enabled){
      const editor=editorSeq;
      await connectionAction(payload.connection_id||"create","Requesting server selection…",payload.slot==null?"connections/create":"connections/update",payload,result=>{
        if(editorSeq===editor)close();if(!result?.operation)feedback("notice","Connection changes saved. Status will update as they are applied.");
      },true);return;
    }
    await operation(payload.slot==null?"Creating connection…":"Saving connection…",async()=>{
      await post(payload.slot==null?"connections/create":"connections/update",payload);close();
      feedback("notice",payload.slot==null?"Connection saved. Its native profile and status update here. Choose a UniFi policy after creation.":"Connection changes saved. Status will update as they are applied.");
    });
  }
  async function toggle(selected){
    const row=rows().find(item=>item.slot===selected.slot&&identified(item)&&item.connection_id===selected.connection_id);
    if(!row){feedback("error","The connection changed. Refresh and review its status.");return}
    const job=targetJob(row),enabled=job?false:!row.enabled;
    if(targetPending(row)||job&&job.cancellable!==true)return;
    if(job||row.selection_mode==="automatic"){
      await connectionAction(row.connection_id,enabled?"Requesting server selection…":"Stopping connection…","connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled},result=>{
        if(!result?.operation)feedback("notice","Stop requested. UniFi policies retain their configured Kill Switch behavior.");
      },enabled);return;
    }
    await operation(row.enabled?"Stopping "+row.name+"…":"Connecting "+row.name+"…",async()=>{
      await post("connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled:!row.enabled});
      feedback("notice",row.enabled?"Stop requested. UniFi policies retain their configured Kill Switch behavior.":"Connection requested. Status will update after the server is checked.");
    });
  }
  async function remove(){
    const row=rows().find(item=>item.slot===deletion?.slot&&identified(item)&&item.connection_id===deletion?.connection_id);
    if(!row){feedback("error","The connection changed. Review it before deleting.");return}
    if(targetPending(row)||targetJob(row)){feedback("error","Finish or cancel this connection's server selection before deleting it.");return}
    if(row.policies_available===false){feedback("error","Policy assignments are unavailable. Refresh before deleting this connection.");return}
    if(row.policies?.length){feedback("error","Reassign or remove this connection's UniFi policies before deleting it.");return}
    await operation("Deleting "+row.name+"…",async()=>{
      await post("connections/delete",{slot:row.slot,connection_id:row.connection_id});deletion=null;if(form?.slot===row.slot)close();
      feedback("notice","Deletion requested. The connection disappears after UniFi finishes removing its profile.");
    });
  }
  async function addSubscription(event){
    event.preventDefault();await operation("Importing subscription…",async()=>{
      const name=$("subscription-alias").value.trim(),result=await post("subscription/add",{alias:subscriptionAlias(name,subscriptions()),name,url:$("subscription-url").value.trim()});
      $("subscription-url").value="";$("subscription-alias").value="";
      feedback("notice",(result.count??"Subscription")+" servers imported. Add a connection to choose a server.");
    });
  }
  async function refreshSubscription(alias){
    await operation("Refreshing servers…",async()=>{await post("subscription/refresh",{alias});if(form&&$("connection-subscription").value===alias)await loadEndpoints(alias,$("connection-endpoint").value);feedback("notice","Subscription refreshed.")});
  }
  document.querySelectorAll("[data-tab]").forEach(item=>item.addEventListener("click",()=>tab(item.id==="settings-button"&&currentTab==="settings"?"connections":item.dataset.tab)));
  $("add-connection").addEventListener("click",()=>open());
  $("empty-action").addEventListener("click",()=>subscriptions().length?open():tab("subscriptions"));
  $("editor-close").addEventListener("click",close);$("editor-cancel").addEventListener("click",close);
  $("editor-add-subscription").addEventListener("click",()=>tab("subscriptions"));
  $("connection-form").addEventListener("submit",save);$("connection-name").addEventListener("input",()=>{if(form)form.nameEdited=true;controls()});
  $("connection-subscription").addEventListener("change",()=>{if(form){form.candidate_ids=[];form.poolAll=true}loadEndpoints($("connection-subscription").value)});
  $("connection-endpoint").addEventListener("change",()=>{const endpoint=endpoints.find(item=>item.id===$("connection-endpoint").value);if(form&&!form.nameEdited&&endpoint)$("connection-name").value=Array.from(endpoint.name).slice(0,64).join("");controls()});
  $("connection-enabled").addEventListener("change",controls);$("connection-mode").addEventListener("change",()=>{if(form)form.selection_mode=$("connection-mode").value;controls()});
  $("connection-pool-all").addEventListener("change",()=>{if(form){form.poolAll=$("connection-pool-all").checked;form.candidate_ids=form.poolAll?[]:endpoints.filter(compatibleEndpoint).map(item=>item.id)}controls()});
  $("delete-cancel").addEventListener("click",()=>{deletion=null;renderDelete()});$("delete-confirm").addEventListener("click",remove);
  $("subscription-form").addEventListener("submit",addSubscription);$("subscription-alias").addEventListener("input",controls);$("subscription-url").addEventListener("input",controls);
  $("subscription-edit-form").addEventListener("submit",saveSubscription);$("subscription-edit-name").addEventListener("input",()=>changeExtra({subscriptionEdit:{...extra.subscriptionEdit,name:$("subscription-edit-name").value}}));$("subscription-edit-url").addEventListener("input",()=>changeExtra({subscriptionEdit:{...extra.subscriptionEdit,url:$("subscription-edit-url").value}}));
  $("subscription-edit-cancel").addEventListener("click",()=>changeExtra({subscriptionEdit:null}));$("subscription-delete-cancel").addEventListener("click",()=>changeExtra({subscriptionDelete:null}));$("subscription-delete-confirm").addEventListener("click",deleteSubscription);
  $("history-1h").addEventListener("click",()=>chooseHours(1));$("history-24h").addEventListener("click",()=>chooseHours(24));
  $("settings-form").addEventListener("submit",saveSettings);$("settings-reload").addEventListener("click",()=>loadSettings(true));
  for(const [id,key] of Object.entries(settingFields))$(id).addEventListener("input",()=>changeExtra({settingsDraft:{...extra.settingsDraft,[key]:$(id).value}}));
  $("diagnostic-subscription").addEventListener("change",()=>chooseDiagnostic($("diagnostic-subscription").value));$("diagnostic-start").addEventListener("click",startDiagnostic);$("diagnostic-cancel").addEventListener("click",cancelDiagnostic);
  $("diagnostic-pool-all").addEventListener("change",()=>changeExtra({diagnosticAll:$("diagnostic-pool-all").checked,diagnosticCandidates:$("diagnostic-pool-all").checked?[]:extra.diagnosticEndpoints.filter(compatibleEndpoint).map(item=>item.id)}));
  $("policy-search").addEventListener("input",()=>editPolicies("search",$("policy-search").value));
  $("policy-source").addEventListener("change",()=>editPolicies("source",$("policy-source").value));
  $("policy-operation").addEventListener("change",()=>editPolicies("operation",$("policy-operation").value));
  $("policy-target").addEventListener("change",()=>editPolicies("target",$("policy-target").value));
  $("policy-select-visible").addEventListener("change",()=>{
    const ids=visiblePolicies().filter(route=>!policyReason(route)).map(route=>route._id);
    editPolicies("selected",ids.every(id=>policy.selected.includes(id))?policy.selected.filter(id=>!ids.includes(id)):[...new Set([...policy.selected,...ids])]);
  });
  $("policy-refresh").addEventListener("click",loadPolicies);$("policy-review").addEventListener("click",reviewPolicies);
  $("policy-cancel-review").addEventListener("click",()=>changePolicies({preview:null,error:"",feedback:""}));$("policy-apply").addEventListener("click",()=>applyPolicies());
  $("policy-restore").addEventListener("click",()=>confirmJournal("restore"));$("policy-discard").addEventListener("click",()=>confirmJournal("discard"));
  $("policy-cancel-confirm").addEventListener("click",()=>changePolicies({confirm:null}));
  $("policy-confirm-action").addEventListener("click",()=>policy.confirm?.action==="restore"?applyPolicies(true):discardJournal());
  window.addEventListener("pagehide",()=>{active=false;clearInterval(poll);poll=null;endpointSeq++;disposePolicies();policy={...policy,ready:false,loading:false,preview:null,confirm:null};for(const controller of controllers)controller.abort();controllers.clear();extraReads.clear();reading=null;fresh=false});
  window.addEventListener("pageshow",()=>{if(!active){active=true;poll=setInterval(()=>load(),3000);load();if(currentTab==="policies")loadPolicies()}});
  tab("connections");controls();load();poll=setInterval(()=>load(),3000);
})();
