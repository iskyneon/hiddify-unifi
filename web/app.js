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
  const API="/proxy/network/hiddify-native/api/",UI_VERSION="0.1.0-alpha.6-dev.3";
  const STATES={disabled:"Stopped",stopped:"Stopped",connecting:"Connecting…",online:"Online",offline:"Offline",error:"Error",unavailable:"Unavailable",unbound:"Profile missing",creating:"Creating…",deleting:"Deleting…",conflict:"Needs attention"};
  const $=id=>document.getElementById(id);
  const policyEmpty=site=>({site,routes:[],networks:[],network_error:"",ready:false,loading:false,search:"",source:"",selected:[],target:"",operation:"assign",preview:null,journal:null,confirm:null,error:"",feedback:""});
  const policyName=route=>route.description||route.name||route._id||"Unnamed policy";
  const policyWarning=operation=>({assign:"Selected traffic will use the destination VPN. Traffic may be interrupted.",enable:"Enabled rules will start routing their matching traffic.",disable:"Disabling a rule can send its traffic outside the VPN.","kill-on":"Traffic matched by these rules will be blocked if the VPN is unavailable.","kill-off":"Disabling Kill Switch can send traffic outside the VPN if it becomes unavailable."}[operation]+" Existing rule conditions are retained; only the listed field changes.");
  let snapshot=null,csrf="",fresh=false,busy="",form=null,deletion=null,endpoints=[],endpointsAlias="",endpointBusy=false;
  let active=true,poll=null,reading=null,endpointRead=null,endpointSeq=0,subscriptionSignature="";
  let policy=policyEmpty(""),policyContext=null,currentTab="connections";
  const policySelectSignatures=new Map();
  const controllers=new Set();
  const rows=()=>Array.isArray(snapshot?.connections)?snapshot.connections:[];
  const subscriptions=()=>Array.isArray(snapshot?.subscriptions)?snapshot.subscriptions:[];
  const compatible=()=>snapshot?.version===UI_VERSION&&snapshot?.mode==="native-connections";
  const available=()=>fresh&&compatible()&&snapshot?.activation_supported===true&&snapshot?.network_api_available===true;
  const message=error=>String(error?.message||"Unable to complete the operation.").replace(/https?:\/\/[^\s<>]+/gi,"[address hidden]");
  const identified=row=>typeof row?.connection_id==="string"&&/^[a-f0-9]{32}$/.test(row.connection_id);
  const text=(id,value)=>{$(id).textContent=String(value??"—")};
  const feedback=(id,value)=>{$(id).hidden=!value;$(id).textContent=value||""};
  const node=(tag,value,className)=>{const item=document.createElement(tag);if(value!=null)item.textContent=String(value);if(className)item.className=className;return item};
  function button(label,action,disabled=false,primary=false,id=""){
    const item=node("button",label,"button"+(primary?" primary":""));item.type="button";item.disabled=!!busy||disabled;
    if(id)item.id=id;item.addEventListener("click",action);return item;
  }
  function select(id,items,placeholder,value=$(id).value,missing=""){
    const element=$(id);element.replaceChildren(new Option(placeholder,""));
    for(const item of items)element.add(new Option(String(item.label),String(item.value)));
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
  }
  function policyURL(value){
    if(typeof value!=="string"||!/^\/(?!\/)/.test(value)||/[\\\u0000-\u0020]/.test(value))return "";
    try{const url=new URL(value,location.origin);return url.origin===location.origin?url.pathname+url.search+url.hash:""}catch{return ""}
  }
  function checkAPI(path){
    if(!fresh||!compatible())throw Error("Refresh Hiddify after completing the application update before making changes.");
    if(path.startsWith("connections/")&&!available())throw Error("UniFi connection management is unavailable. Refresh the connection status and try again.");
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
    return request(path,payload,controller,path.startsWith("connections/")?120000:30000);
  }
  async function load(force=false){
    if(!active||reading||busy&&!force)return;
    const controller=new AbortController();reading=controller;$("refresh").disabled=true;
    try{
      const result=await request("state",undefined,controller,10000);
      if(reading!==controller)return;
      const previousSite=snapshot?.site;snapshot=result;fresh=true;feedback("read-error","");
      if(previousSite!==result.site&&policyContext){disposePolicies();policy=policyEmpty("");if(currentTab==="policies")loadPolicies()}
      render();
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
  function renderCards(){
    const container=$("connection-cards"),focused=document.activeElement?.id;
    container.replaceChildren();
    for(const row of rows()){
      const card=node("article",null,"card");card.dataset.connection=String(row.slot);
      const head=node("div",null,"card-head");head.append(node("h2",row.name),node("span",fresh?STATES[row.state]||"Unavailable":"Unavailable","status "+(fresh?row.state:"unavailable")));
      card.append(head,facts([["Server",row.endpoint_name||"Unavailable"],["Subscription",row.alias],["Protocol",row.protocol],
        ["Public IP",fresh&&row.state==="online"?row.public_ip||"—":"—"],["Latency",fresh&&row.state==="online"&&Number.isFinite(row.latency_ms)?row.latency_ms+" ms":"—"]]));
      if(row.message)card.append(node("p",message({message:row.message}),"muted"));
      const actions=node("div",null,"actions"),pending=["creating","deleting"].includes(row.state),prefix="connection-"+row.slot+"-";
      actions.append(button(row.enabled?"Stop":"Connect",()=>toggle(row),!available()||!identified(row)||pending||!row.network_id,!row.enabled,prefix+"toggle"),
        button("Edit",()=>open(row),!available()||!identified(row)||pending,false,prefix+"edit"),
        button("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{changePolicies({source:row.network_id||"",search:"",preview:null,confirm:null});tab("policies")},false,false,prefix+"policies"),
        button("Delete",()=>{deletion={slot:row.slot,connection_id:row.connection_id,name:row.name};feedback("error","");renderDelete()},!available()||!identified(row),false,prefix+"delete"));
      card.append(actions);container.append(card);
    }
    $("connections-empty").hidden=rows().length!==0;
    text("empty-action",subscriptions().length?"Choose a server":"Add a subscription");
    if(focused?.startsWith("connection-")&&focused!=="connection-name"&&document.activeElement?.id!==focused)$(focused)?.focus({preventScroll:true});
  }
  function renderSubscriptions(){
    const container=$("subscription-rows");container.replaceChildren();
    for(const item of subscriptions()){
      const row=node("tr"),action=node("td");
      action.append(button("Refresh servers",()=>refreshSubscription(item.alias),!fresh||!compatible()));
      row.append(node("td",item.alias),node("td",item.count),node("td",item.updated_utc?new Date(item.updated_utc).toLocaleString():"—"),action);container.append(row);
    }
    $("subscriptions-empty").hidden=subscriptions().length!==0;
    const signature=subscriptions().map(item=>item.alias).join("\n");
    if(signature!==subscriptionSignature){
      subscriptionSignature=signature;
      select("connection-subscription",subscriptions().map(item=>({value:item.alias,label:item.alias})),"Select a subscription",$("connection-subscription").value,"Saved subscription unavailable");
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
  function controls(){
    for(const item of document.querySelectorAll("[data-tab]"))item.disabled=!!busy;
    $("refresh").disabled=!!reading||!!busy||currentTab==="policies"&&(policy.loading||!!policy.preview);
    $("add-connection").disabled=!!busy||!available();$("empty-action").disabled=!!busy||!fresh||!compatible();
    $("editor-subscription-hint").hidden=subscriptions().length!==0;$("editor-add-subscription").disabled=!!busy;
    const valid=form&&editValid()&&$("connection-name").value.trim()&&$("connection-subscription").value===endpointsAlias&&endpoints.some(item=>item.id===$("connection-endpoint").value);
    $("connection-save").disabled=!!busy||!available()||endpointBusy||!valid;
    for(const id of ["connection-name","connection-subscription","connection-enabled","editor-close","editor-cancel","delete-cancel"]){$(id).disabled=!!busy}
    $("connection-endpoint").disabled=!!busy||endpointBusy||!$("connection-subscription").value;
    $("subscription-add").disabled=!!busy||!fresh||!compatible()||!$("subscription-alias").value.trim()||!$("subscription-url").value.trim();
    $("subscription-alias").disabled=!!busy;$("subscription-url").disabled=!!busy;
    feedback("editor-warning",form&&!editValid()?"This native connection is no longer available. Close the editor and refresh.":"");
  }
  function renderDelete(){
    $("delete-dialog").hidden=!deletion;if(!deletion)return;
    text("delete-heading","Delete "+deletion.name+"?");
    const row=rows().find(item=>item.slot===deletion.slot&&identified(item)&&item.connection_id===deletion.connection_id);
    feedback("delete-reason",!row?"The connection changed. Close this confirmation and review the current list.":row.policies_available===false?"Policy assignments are unavailable. Refresh before deleting this connection.":row.policies?.length?"Reassign or remove its UniFi policies before deleting this connection.":"");
    $("delete-confirm").disabled=!!busy||!available()||!row||row.policies_available===false||!!row.policies?.length;
  }
  function render(){
    $("version-warning").hidden=!snapshot||compatible();
    text("panel-status",fresh?"Status current":"Status unavailable");
    renderCards();renderSubscriptions();renderPolicies();renderDelete();controls();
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
      select("connection-endpoint",endpoints.map(item=>({value:item.id,label:item.name+" · "+item.protocol})),"Select a server",wanted,wanted?"Saved server unavailable · choose another":"");
    }catch(error){if(active&&seq===endpointSeq&&!controller.signal.aborted)feedback("error",message(error))}
    finally{if(active&&seq===endpointSeq){endpointBusy=false;controls()}}
  }
  function open(row=null){
    form=row?{slot:row.slot,connection_id:row.connection_id}:{slot:null};deletion=null;tab("connections");
    feedback("error","");feedback("notice","");$("connection-editor").hidden=false;$("connection-layout").classList.toggle("editing",true);
    text("editor-heading",row?"Edit connection":"Add connection");text("connection-save",row?"Save changes":"Create connection");
    $("connection-name").value=row?.name||"";$("connection-enabled").checked=row?row.enabled===true:true;
    select("connection-subscription",subscriptions().map(item=>({value:item.alias,label:item.alias})),"Select a subscription",row?.alias||"",row?"Saved subscription unavailable":"");
    loadEndpoints(row?.alias||"",row?.endpoint_id||"");renderDelete();controls();
  }
  function close(){form=null;endpointSeq++;endpointRead?.abort();endpointBusy=false;$("connection-editor").hidden=true;$("connection-layout").classList.toggle("editing",false);controls()}
  async function save(event){
    event.preventDefault();
    const payload={name:$("connection-name").value.trim(),alias:$("connection-subscription").value,endpoint_id:$("connection-endpoint").value,enabled:$("connection-enabled").checked};
    if(!form||!editValid()||!payload.name||payload.alias!==endpointsAlias||!endpoints.some(item=>item.id===payload.endpoint_id)){feedback("error","Enter a connection name and choose a server from the selected subscription.");return}
    if(form.slot!=null){payload.slot=form.slot;payload.connection_id=form.connection_id}
    await operation(payload.slot==null?"Creating connection…":"Saving connection…",async()=>{
      await post(payload.slot==null?"connections/create":"connections/update",payload);close();
      feedback("notice",payload.slot==null?"Connection saved. Its native profile and status update here. Choose a UniFi policy after creation.":"Connection changes saved. Status will update as they are applied.");
    });
  }
  async function toggle(selected){
    const row=rows().find(item=>item.slot===selected.slot&&identified(item)&&item.connection_id===selected.connection_id);
    if(!row){feedback("error","The connection changed. Refresh and review its status.");return}
    await operation(row.enabled?"Stopping "+row.name+"…":"Connecting "+row.name+"…",async()=>{
      await post("connections/enable",{slot:row.slot,connection_id:row.connection_id,enabled:!row.enabled});
      feedback("notice",row.enabled?"Stop requested. UniFi policies retain their configured Kill Switch behavior.":"Connection requested. Status will update after the server is checked.");
    });
  }
  async function remove(){
    const row=rows().find(item=>item.slot===deletion?.slot&&identified(item)&&item.connection_id===deletion?.connection_id);
    if(!row){feedback("error","The connection changed. Review it before deleting.");return}
    if(row.policies_available===false){feedback("error","Policy assignments are unavailable. Refresh before deleting this connection.");return}
    if(row.policies?.length){feedback("error","Reassign or remove this connection's UniFi policies before deleting it.");return}
    await operation("Deleting "+row.name+"…",async()=>{
      await post("connections/delete",{slot:row.slot,connection_id:row.connection_id});deletion=null;if(form?.slot===row.slot)close();
      feedback("notice","Deletion requested. The connection disappears after UniFi finishes removing its profile.");
    });
  }
  async function addSubscription(event){
    event.preventDefault();await operation("Importing subscription…",async()=>{
      const result=await post("subscription/add",{alias:$("subscription-alias").value.trim(),url:$("subscription-url").value.trim()});
      $("subscription-url").value="";$("subscription-alias").value="";
      feedback("notice",(result.count??"Subscription")+" servers imported. Add a connection to choose a server.");
    });
  }
  async function refreshSubscription(alias){
    await operation("Refreshing servers…",async()=>{await post("subscription/refresh",{alias});if(form&&$("connection-subscription").value===alias)await loadEndpoints(alias,$("connection-endpoint").value);feedback("notice","Subscription refreshed.")});
  }
  document.querySelectorAll("[data-tab]").forEach(item=>item.addEventListener("click",()=>tab(item.dataset.tab)));
  $("refresh").addEventListener("click",()=>currentTab==="policies"?loadPolicies():load());$("add-connection").addEventListener("click",()=>open());
  $("empty-action").addEventListener("click",()=>subscriptions().length?open():tab("subscriptions"));
  $("editor-close").addEventListener("click",close);$("editor-cancel").addEventListener("click",close);
  $("editor-add-subscription").addEventListener("click",()=>tab("subscriptions"));
  $("connection-form").addEventListener("submit",save);$("connection-name").addEventListener("input",controls);
  $("connection-subscription").addEventListener("change",()=>loadEndpoints($("connection-subscription").value));
  $("connection-endpoint").addEventListener("change",controls);$("connection-enabled").addEventListener("change",controls);
  $("delete-cancel").addEventListener("click",()=>{deletion=null;renderDelete()});$("delete-confirm").addEventListener("click",remove);
  $("subscription-form").addEventListener("submit",addSubscription);$("subscription-alias").addEventListener("input",controls);$("subscription-url").addEventListener("input",controls);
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
  window.addEventListener("pagehide",()=>{active=false;clearInterval(poll);poll=null;endpointSeq++;disposePolicies();policy={...policy,ready:false,loading:false,preview:null,confirm:null};for(const controller of controllers)controller.abort();controllers.clear();reading=null;fresh=false});
  window.addEventListener("pageshow",()=>{if(!active){active=true;poll=setInterval(()=>load(),3000);load();if(currentTab==="policies")loadPolicies()}});
  tab("connections");controls();load();poll=setInterval(()=>load(),3000);
})();
