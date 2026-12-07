"use strict";
i.d(t,{A:()=>Panel});
// Rendered inside the active UniFi Network native interface.
// Native module IDs are remapped to the active UniFi Network build.
const React=i(602086),h=React.createElement,Button=i(997872).A,Input=i(206725).A;
const API="/proxy/network/hiddify-native/api/";
const UI_VERSION="0.1.0-alpha.5";
const CSS=[
"[data-hid-panel]{font:inherit;color:inherit;width:100%;padding:12px 20px 16px;box-sizing:border-box;font-size:13px;line-height:1.45}",
"[data-hid-panel] *{box-sizing:border-box}",
"[data-hid-panel] h2{font:inherit;font-size:14px;font-weight:600;margin:0}",
"[data-hid-panel] h3{font:inherit;font-size:13px;font-weight:600;margin:0 0 12px}",
"[data-hid-panel] .hid-muted{opacity:.65;font-size:12px}",
"[data-hid-panel] .hid-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px}",
"[data-hid-panel] .hid-tabs{display:flex;gap:18px;border-bottom:1px solid var(--desktop-color-neutral-04,#dce1e6);margin-bottom:16px}",
"[data-hid-panel] .hid-tabs button{font:inherit;background:none;border:0;border-bottom:2px solid transparent;cursor:pointer;color:inherit;padding:0 0 8px}",
"[data-hid-panel] .hid-tabs button[aria-selected=true]{color:var(--desktop-color-ublue-06,#006fff);border-color:currentColor}",
"[data-hid-panel] .hid-grid{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(230px,1fr);gap:22px;max-width:980px}",
"[data-hid-panel] .hid-section{padding:10px 0 18px;border-bottom:1px solid var(--desktop-color-neutral-04,#dce1e6)}",
"[data-hid-panel] .hid-field{margin:0 0 12px}",
"[data-hid-panel] .hid-field label{display:block;font:inherit;font-weight:500;font-size:12px;margin-bottom:6px}",
"[data-hid-panel] .hid-field select{font:inherit;color:inherit;width:100%;min-height:34px;background:transparent;border:1px solid var(--desktop-color-neutral-05,#cfd5dc);border-radius:5px;padding:6px}",
"[data-hid-panel] .hid-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}",
"[data-hid-panel] .hid-note{margin-top:8px;font-size:12px;opacity:.7;line-height:1.5}",
"[data-hid-panel] .hid-info{display:grid;grid-template-columns:minmax(92px,1fr) minmax(0,1.5fr);gap:10px;font-size:12px}",
"[data-hid-panel] .hid-info dt{opacity:.65}",
"[data-hid-panel] .hid-info dd{margin:0;overflow-wrap:anywhere}",
"[data-hid-panel] .hid-state{display:inline-flex;align-items:center;gap:6px;font-weight:550}",
"[data-hid-panel] .hid-dot{width:7px;height:7px;display:inline-block;border-radius:50%;background:#a5adb5}",
"[data-hid-panel] .hid-dot.connected{background:#27ae60}",
"[data-hid-panel] .hid-dot.error{background:#ec5050}",
"[data-hid-panel] .hid-dot.starting{background:#e8a12c}",
"[data-hid-panel] .hid-alert{margin:12px 0;color:#d34b4b;overflow-wrap:anywhere}",
"[data-hid-panel] .hid-success{margin:12px 0;color:#2d9862;overflow-wrap:anywhere}",
"[data-hid-panel] .hid-table{width:100%;border-collapse:collapse;font:inherit}",
"[data-hid-panel] .hid-table th{text-align:left;font-size:12px;font-weight:400;opacity:.65;padding:0 8px 8px}",
"[data-hid-panel] .hid-table td{padding:10px 8px;border-top:1px solid var(--desktop-color-neutral-04,#dce1e6)}",
"@media(max-width:850px){[data-hid-panel]{padding:12px}[data-hid-panel] .hid-grid{grid-template-columns:minmax(0,1fr)}}"
].join("\n");
function Panel(){
 const [tab,setTab]=React.useState("native");
 const [data,setData]=React.useState(null),[error,setError]=React.useState("");
 const [busy,setBusy]=React.useState(false),[notice,setNotice]=React.useState("");
 const [alias,setAlias]=React.useState(""),[url,setUrl]=React.useState("");
 const [chosen,setChosen]=React.useState(""),[endpoints,setEndpoints]=React.useState([]);
 const [node,setNode]=React.useState(""),[probe,setProbe]=React.useState("");
 const [nativeName,setNativeName]=React.useState("Hiddify VPN");
 const [lan,setLan]=React.useState(""),[pilotPlan,setPilotPlan]=React.useState(null);
 const [confirmProvision,setConfirmProvision]=React.useState(false),[confirmRollback,setConfirmRollback]=React.useState(false);
 const csrf=React.useRef(""),apiState=React.useRef(null),mounted=React.useRef(false),locked=React.useRef(false),formRevision=React.useRef(0);
 const apiCurrent=data?.version===UI_VERSION;
 const versionMismatch=Boolean(data)&&!apiCurrent;
 const btn=(name,action,primary=false,disabled=false,requiresCurrentAPI=true)=>h(Button,{type:"button",variant:primary?"primary":"default",disabled:disabled||busy||(requiresCurrentAPI&&!apiCurrent),onClick:action},name);
 const field=(title,content,help)=>h("div",{className:"hid-field"},h("label",null,title),content,help&&h("p",{className:"hid-note"},help));
 const opts=(rows,placeholder)=>[h("option",{value:"",key:"empty"},placeholder),...rows.map(v=>h("option",{key:v.value,value:v.value},v.label))];
 const subs=(data?.subscriptions||[]).map(s=>({value:s.alias,label:s.alias+" ("+s.count+" endpoints)"}));
 const client=data?.client||{},state=String(client.state||"stopped");
 const active=state==="connected",offline=state==="stopped"||state==="error";
 const selected=chosen||subs[0]?.value||"";
 const stageStatus=data?.slots?.[0]||{};
 const nativePilot=data?.native_pilot||{};
 const nativePath=data?.native_dataplane||{};
 const staged=Boolean(stageStatus.engine_staged&&stageStatus.bridge_staged);
 const notProvisioned=nativePilot.state==="not-provisioned";
 const nativeStatus=(value)=>({"disabled-owned":"Created · disabled","absent":"Not created",
   "not-created":"Not created","not-provisioned":"Not created","unowned":"Review required",
   "unknown-or-conflicting":"Review required","manual-review":"Review required"}[value]||"Unavailable");
 const profileStatus=notProvisioned&&staged?"Files staged · profile not created":
   nativeStatus(nativePilot.native_profile);
 function invalidatePreview(){
  formRevision.current+=1;setPilotPlan(null);setConfirmProvision(false);
 }
 async function refresh(){
  try{
   const r=await fetch(API+"state",{credentials:"same-origin",cache:"no-store"});
   if(!r.ok)throw Error(r.status===403?"UniFi administrator session required.":"Hiddify control plane is unavailable.");
   csrf.current=r.headers.get("X-CSRF-Token")||"";
   const body=await r.json();
   if(body.mode!=="client-test")throw Error("Hiddify API has an incompatible version.");
   if(mounted.current){apiState.current=body;setData(body)}
  }catch(e){if(mounted.current)setError(e.message)}
 }
 async function post(path,payload){
  if(!csrf.current)await refresh();
  if(apiState.current?.version!==UI_VERSION)throw Error("The UI and backend versions differ. Complete the Hiddify update, then reload this page.");
  if(path.startsWith("native/")){
   if(apiState.current?.provision_disabled_supported!==true)throw Error("Native UniFi integration is unavailable. Refresh after completing the product upgrade.");
   if(path!=="native/stage"&&apiState.current?.network_api_available!==true)throw Error("The UniFi Network API is unavailable. Refresh before changing native objects.");
  }
  if(!csrf.current)throw Error("UniFi session has expired; reopen Settings → VPN.");
  const r=await fetch(API+path,{method:"POST",credentials:"same-origin",cache:"no-store",
   headers:{"Content-Type":"application/json","X-CSRF-Token":csrf.current},
   body:JSON.stringify(payload)});
  const body=await r.json();
  if(!r.ok)throw Error(body.error||"Hiddify operation failed");
  return body;
 }
 async function operation(fn){
  if(locked.current)return;
  locked.current=true;setBusy(true);setError("");setNotice("");
  try{await fn()}catch(e){setError(e.message)}
  finally{locked.current=false;setBusy(false);await refresh()}
 }
 async function selectSubscription(value){
  invalidatePreview();
  setChosen(value);setEndpoints([]);setNode("");setError("");
  if(!value)return;
  try{
   const body=await post("endpoints",{alias:value});
   const items=(body.endpoints||[]).filter(x=>typeof x.id==="string"&&typeof x.name==="string");
   if(mounted.current){setEndpoints(items);setNode(items[0]?.id||"")}
  }catch(e){setError(e.message)}
 }
 React.useEffect(()=>{mounted.current=true;refresh();return()=>{mounted.current=false}},[]);
 React.useEffect(()=>{if(!chosen&&subs.length)selectSubscription(subs[0].value)},[subs.map(x=>x.value).join(",")]);
 const connectionPanel=h("div",{className:"hid-grid"},
  h("section",{className:"hid-section"},
   h("h3",null,"Local proxy test"),
   field("Subscription",h("select",{value:selected,onChange:e=>selectSubscription(e.target.value)},
    opts(subs,"Select a subscription"))),
   field("Server",h("select",{value:node,onChange:e=>setNode(e.target.value),disabled:busy||!selected},
    opts(endpoints.map(x=>({value:x.id,label:x.name+" · "+x.protocol})),"Select a server"))),
   h("p",{className:"hid-note"},"Test the selected server through the gateway's local SOCKS5/HTTP proxy. Create the native VPN Client in UniFi Integration."),
   h("div",{className:"hid-actions"},
    btn("Start local proxy",()=>operation(async()=>{await post("client/start",{alias:selected,endpoint_id:node});setNotice("Local proxy started. Test HTTPS through the selected server.")}),true,!offline||!node),
    btn("Stop local proxy",()=>operation(async()=>{await post("client/stop",{});setNotice("Local proxy stopped.")}),false,!active),
    btn("Test HTTPS",()=>operation(async()=>{const result=await post("client/test",{});setProbe(result.ok?"PASS · HTTPS 204 through Hiddify":"FAIL · proxy test did not return HTTP 204")}),false,!active))),
  h("section",{className:"hid-section"},h("h3",null,"Local proxy status"),
   h("dl",{className:"hid-info"},
    h("dt",null,"Status"),h("dd",null,h("span",{className:"hid-state"},h("span",{className:"hid-dot "+state}),state)),
    h("dt",null,"Server"),h("dd",null,client.name||"No server connected"),
    h("dt",null,"Transport"),h("dd",null,client.protocol||"—"),
    h("dt",null,"Local proxy"),h("dd",null,client.installed?"127.0.0.1:"+client.proxy_port:"Not installed"),
    h("dt",null,"Native VPN Client"),h("dd",null,profileStatus),
    h("dt",null,"Policy-Based Route"),h("dd",null,nativeStatus(nativePilot.pbr)),
    ...(state==="error"?[h("dt",null,"Service result"),h("dd",null,(client.service_result||"unknown")+", exit "+(client.service_exit_code||"unknown"))]:[])),
   notProvisioned&&h("div",{className:"hid-actions"},
    btn("Set up native VPN Client",()=>setTab("native"),false,false,false)),
   probe&&h("p",{className:probe.startsWith("PASS")?"hid-success":"hid-alert",role:"status"},probe))),
  subscriptionPanel=h("div",{style:{maxWidth:980}},
   h("section",{className:"hid-section"},h("h3",null,"Subscriptions"),
    h("table",{className:"hid-table"},h("thead",null,h("tr",null,h("th",null,"Alias"),h("th",null,"Endpoints"),h("th",null,"Updated"))),
    h("tbody",null,(data?.subscriptions||[]).map(x=>h("tr",{key:x.alias},
     h("td",null,x.alias),h("td",null,x.count),h("td",null,x.updated_utc||"—"))))),
   h("section",{className:"hid-section"},h("h3",null,"Add a subscription"),
    field("Alias",h(Input,{"aria-label":"Subscription alias",type:"text",value:alias,placeholder:"myvpn",onChange:e=>setAlias(e?.target?e.target.value:String(e))})),
    field("HTTPS subscription URL",h(Input,{"aria-label":"Private HTTPS subscription",type:"password",value:url,autoComplete:"off",onChange:e=>setUrl(e?.target?e.target.value:String(e))}),"The URL and proxy credentials are stored privately and never displayed in status reports."),
    h("div",{className:"hid-actions"},btn("Add subscription",()=>operation(async()=>{const result=await post("subscription/add",{alias:alias.trim(),url:url.trim()});setUrl("");setAlias("");setNotice(result.count+" endpoints imported.")}),true,!alias.trim()||!url.trim()))),
   h("section",{className:"hid-section"},h("h3",null,"Refresh saved subscription"),
    field("Subscription",h("select",{value:selected,onChange:e=>selectSubscription(e.target.value)},opts(subs,"Select a subscription"))),
    h("div",{className:"hid-actions"},btn("Refresh endpoints",()=>operation(async()=>{await post("subscription/refresh",{alias:selected});await selectSubscription(selected);setNotice("Subscription refreshed.")}),false,!selected)))));
 const networks=(data?.targets||[]).filter(x=>typeof x.id==="string"&&typeof x.name==="string");
 const selectedLAN=networks.some(x=>x.id===lan)?lan:"";
 const nativeSupported=data?.provision_disabled_supported===true;
 const nativeAvailable=nativeSupported&&data?.network_api_available===true;
 const pilotForm=()=>({slot:1,name:nativeName.trim(),
   target_type:"NETWORK",target_value:selectedLAN});
 const currentPlan=pilotPlan&&pilotPlan.form.name===nativeName.trim()
   &&pilotPlan.form.target_value===selectedLAN&&staged&&notProvisioned&&nativeAvailable&&apiCurrent;
 React.useEffect(()=>{if(pilotPlan&&!currentPlan)invalidatePreview()},[selectedLAN,staged,notProvisioned,nativeAvailable,apiCurrent,pilotPlan]);
 const rowStatus=(label,value)=>[h("dt",{key:label+"a"},label),
   h("dd",{key:label+"b"},String(value??"unavailable"))];
 const nativePanel=h("div",{style:{maxWidth:980}},
  h("section",{className:"hid-section"},
   h("h3",null,"Native UniFi VPN Client"),
   h("p",{className:"hid-note"},
    "Create a VPN Client profile and a Policy-Based Route in UniFi. Both are created disabled; LAN routing starts only in a future activation step."),
   notProvisioned&&h("p",{className:"hid-note"},staged?
    "Local files are ready. Preview and create the disabled VPN Client below.":
    "Installation prepares this panel. The VPN Client appears in UniFi after you complete steps 1 and 2 below."),
   h("dl",{className:"hid-info"},
    ...rowStatus("Hiddify Core",stageStatus.engine_staged?"Staged":"Not staged"),
    ...rowStatus("WireGuard bridge",stageStatus.bridge_staged?"Staged":"Not staged"),
    ...rowStatus("Native VPN Client",profileStatus),
    ...rowStatus("Policy-Based Route",nativeStatus(nativePilot.pbr)),
    ...rowStatus("Host TUN",nativePath.state||"Not started"),
    ...rowStatus("Native traffic",nativePath.traffic_ready?"Kernel dataplane ready (PBR still disabled)":"Not enabled"))),
  h("section",{className:"hid-section"},
   h("h3",null,"1. Stage selected Hiddify server"),
   staged&&h("p",{className:"hid-note"},"The saved server configuration is ready for the native VPN Client."),
   !staged&&field("Subscription",h("select",{value:selected,disabled:busy,onChange:e=>selectSubscription(e.target.value)},
    opts(subs,"Select a subscription"))),
   !staged&&field("Selected server",h("select",{value:node,disabled:busy,onChange:e=>{setNode(e.target.value);invalidatePreview()}},
    opts(endpoints.map(x=>({value:x.id,label:x.name+" · "+x.protocol})),"Select a server"))),
   h("div",{className:"hid-actions"},
    btn("Stage private Core + WireGuard files",()=>operation(async()=>{
     invalidatePreview();
     const result=await post("native/stage",{alias:selected,endpoint_id:node});
     setNotice("Slot "+result.slot+" staged. No UniFi or host network changes.");
    }),false,!nativeSupported||!selected||!node||stageStatus.engine_staged||stageStatus.bridge_staged))),
  h("section",{className:"hid-section"},
   h("h3",null,"2. Configure a disabled UniFi VPN Client"),
   field("Profile name",h(Input,{type:"text",value:nativeName,disabled:busy,
    onChange:e=>{setNativeName(e?.target?e.target.value:String(e));invalidatePreview()}})),
   field("LAN eligible for future PBR",h("select",{value:selectedLAN,disabled:busy,
    onChange:e=>{setLan(e.target.value);invalidatePreview()}},
    opts(networks.map(x=>({value:x.id,label:x.name})),"Choose an existing LAN"))),
   h("p",{className:"hid-note"},
    "The selected LAN is not routed or interrupted when creating disabled objects. All clients and automatic WAN fallback are not supported."),
   h("div",{className:"hid-actions"},btn("Preview changes",()=>operation(async()=>{
    invalidatePreview();
    const revision=formRevision.current,form=pilotForm();
    if(!form.target_value)throw Error("Choose one LAN network before previewing changes.");
    const result=await post("native/plan",form);
    if(revision!==formRevision.current)return;
    setPilotPlan({...result,form});
    setNotice("Preview complete; profile and PBR will remain disabled.");
   }),false,!nativeAvailable||!staged||!notProvisioned||!selectedLAN||!nativeName.trim())),
   currentPlan&&h("section",{className:"hid-section"},
    h("h3",null,"Provisioning preview"),
    h("dl",{className:"hid-info"},
     ...rowStatus("Profile",pilotPlan.form.name),
     ...rowStatus("LAN",networks.find(x=>x.id===pilotPlan.form.target_value)?.name)),
    h("ol",null,...(pilotPlan.steps||[]).map((text,index)=>h("li",{key:index},text))),
    h("p",{className:"hid-note"},"Kill switch: enabled · Native VPN: disabled · PBR: disabled"),
    h("label",{className:"hid-note"},
     h("input",{type:"checkbox",checked:confirmProvision,disabled:busy,onChange:e=>setConfirmProvision(e.target.checked)}),
     " I authorize creation of DISABLED native UniFi VPN and PBR objects."),
    h("div",{className:"hid-actions"},btn("Create disabled VPN Client + PBR",()=>operation(async()=>{
     if(!currentPlan||!confirmProvision)throw Error("Preview and confirm the current configuration first.");
     const form=pilotPlan.form;
     invalidatePreview();
     const result=await post("native/provision-disabled",{...form,confirmed:true});
     if(result.state!=="ready-disabled"||result.profile_verified!==true||result.pbr_verified!==true)throw Error("Native objects need inspection before continuing.");
     setNotice("Created and verified UniFi VPN Client and PBR. Both remain disabled.");
    }),true,!nativeAvailable||!confirmProvision)))),
  h("section",{className:"hid-section"},
   h("h3",null,"3. Inspect and guarded rollback"),
   h("div",{className:"hid-actions"},btn("Inspect native objects",()=>operation(async()=>{
    const result=await post("native/inspect",{slot:1});
    setNotice("UniFi native VPN / PBR: "+String(result.pilot?.state||"unknown"));
   }),false,!nativeAvailable)),
   h("label",{className:"hid-note"},
    h("input",{type:"checkbox",checked:confirmRollback,disabled:busy,onChange:e=>setConfirmRollback(e.target.checked)}),
    " I confirm rollback of only the verified disabled Hiddify objects."),
   h("div",{className:"hid-actions"},btn("Remove disabled native profile + PBR",
    ()=>operation(async()=>{
     if(!confirmRollback)throw Error("Confirm removal of the disabled Hiddify objects first.");
     invalidatePreview();setConfirmRollback(false);
     const result=await post("native/rollback-disabled",{slot:1,confirmed:true});
     setNotice("Disabled Hiddify objects removed: "+result.state);
    }),false,!nativeAvailable||!confirmRollback))),
  h("p",{className:"hid-note"},
   "Activation is deliberately unavailable in this stage. Native PBR will be enabled only after physical gateway dataplane verification and rollback tests."));
 return h("div",{"data-hid-panel":""},
  h("style",null,CSS),
  h("div",{className:"hid-head"},
   h("div",null,h("h2",null,"Hiddify Client"),h("p",{className:"hid-muted"},
    "UI v"+UI_VERSION+" · Backend "+(data?.version?"v"+data.version:"loading"))),
   h("div",{className:"hid-actions"},btn("Refresh",()=>operation(refresh),false,false,false))),
  h("div",{className:"hid-tabs",role:"tablist","aria-label":"Hiddify"},
   ["connections","subscriptions","native"].map(value=>h("button",{key:value,type:"button",role:"tab",
    "aria-selected":value===tab,onClick:()=>setTab(value)},
    value==="connections"?"Connections":value==="subscriptions"?"Subscriptions":"UniFi Integration"))),
  error&&h("p",{role:"alert",className:"hid-alert"},error),
  versionMismatch&&h("p",{role:"alert",className:"hid-alert"},
   "The loaded UI and backend versions differ. Complete the Hiddify update, then reload this page. Native creation is unavailable until they match."),
  notice&&h("p",{role:"status",className:"hid-success"},notice),
  tab==="connections"?connectionPanel:tab==="subscriptions"?subscriptionPanel:nativePanel);
}

