"use strict";
i.d(t,{A:()=>Panel});
// Rendered inside the active UniFi Network native interface.
const React=i(602086),h=React.createElement,Button=i(997872).A,Input=i(206725).A;
const API="/proxy/network/hiddify-native/api/";
const UI_VERSION="0.1.0-alpha.6-dev.1";
const STATES={disabled:"Stopped",stopped:"Stopped",connecting:"Connecting…",online:"Online",offline:"Offline",error:"Error",unavailable:"Unavailable",unbound:"Profile missing",creating:"Creating…",deleting:"Deleting…",conflict:"Needs attention"};
const message=error=>String(error?.message||"Unable to complete the operation.").replace(/https?:\/\/[^\s<>]+/gi,"[address hidden]");
const identified=row=>typeof row?.connection_id==="string"&&/^[a-f0-9]{32}$/.test(row.connection_id);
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
@media(max-width:850px){[data-hid-panel]{padding:12px}[data-hid-panel] .hid-grid.editing{grid-template-columns:1fr}[data-hid-panel] .hid-editor{grid-row:1}[data-hid-panel] .hid-cards{grid-template-columns:1fr}}
`;
function Panel(){
 const [tab,setTab]=React.useState("connections"),[data,setData]=React.useState(null),[fresh,setFresh]=React.useState(false);
 const [error,setError]=React.useState(""),[readError,setReadError]=React.useState(""),[notice,setNotice]=React.useState(""),[busy,setBusy]=React.useState("");
 const [form,setForm]=React.useState(null),[endpoints,setEndpoints]=React.useState([]),[endpointBusy,setEndpointBusy]=React.useState(false);
 const [deletion,setDeletion]=React.useState(null),[policySlot,setPolicySlot]=React.useState(null);
 const [alias,setAlias]=React.useState(""),[url,setUrl]=React.useState("");
 const mounted=React.useRef(false),locked=React.useRef(false),apiState=React.useRef(null),freshState=React.useRef(false),csrf=React.useRef("");
 const reads=React.useRef(null),controllers=React.useRef(new Set()),endpointRead=React.useRef(null),endpointSeq=React.useRef(0);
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
  setTab("connections");setError("");setNotice("");setDeletion(null);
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
  return()=>{mounted.current=false;clearInterval(timer);endpointSeq.current++;for(const controller of controllers.current)controller.abort();controllers.current.clear()};
 },[]);
 const formReady=form&&form.name.trim()&&form.alias&&endpoints.some(item=>item.id===form.endpoint_id)&&editValid&&!endpointBusy;
 const editor=form&&h("aside",{className:"hid-editor","aria-label":form.slot==null?"Add connection":"Edit connection"},
  h("div",{className:"hid-card-head"},h("h3",null,form.slot==null?"Add connection":"Edit connection"),btn("Close",close)),
  !editValid&&h("p",{className:"hid-alert"},"This native connection is no longer available. Close the editor and refresh."),
  field("Connection name",h(Input,{"aria-label":"Connection name",value:form.name,maxLength:64,disabled:!!busy,onChange:event=>edit("name",event?.target?event.target.value:String(event))})),
  field("Subscription",h("select",{value:form.alias,disabled:!!busy,onChange:event=>chooseSubscription(event.target.value)},options(subs.map(item=>({value:item.alias,label:item.alias})),"Select a subscription"))),
  field("Server",h("select",{value:form.endpoint_id,disabled:!!busy||endpointBusy||!form.alias,onChange:event=>edit("endpoint_id",event.target.value)},
   options(endpoints.map(item=>({value:item.id,label:item.name+" · "+item.protocol})),endpointBusy?"Loading servers…":"Select a server"),
   form.endpoint_id&&!endpoints.some(item=>item.id===form.endpoint_id)&&h("option",{value:form.endpoint_id},"Saved server unavailable · choose another"))),
  !subs.length&&h("p",{className:"hid-note"},"Add a subscription to choose a server."," ",btn("Add a subscription",()=>setTab("subscriptions"))),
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
   btn("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{setPolicySlot(row.slot);setTab("policies")}),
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
   btn(subs.length?"Choose a server":"Add a subscription",()=>subs.length?open():setTab("subscriptions"),true,!fresh||!compatible)),editor));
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
 const policies=h("div",{className:"hid-stack"},h("div",null,h("h3",null,"UniFi policies"),
  h("p",{className:"hid-note"},"In UniFi Settings → Policy-Based Routing, select a Hiddify VPN connection to route devices or networks through it. Review each policy's Kill Switch setting."),
  policyLink&&h("a",{href:policyLink},"Open UniFi policy editor"),
  field("Connection",h("select",{value:policySlot??"",onChange:event=>setPolicySlot(event.target.value?Number(event.target.value):null)},options(rows.map(row=>({value:row.slot,label:row.name})),"All connections")))),
  ...rows.filter(row=>policySlot==null||row.slot===policySlot).map(row=>h("section",{className:"hid-section",key:row.slot},h("h3",null,row.name),
   row.policies_available===false?h("p",{className:"hid-note"},"Policy assignments are unavailable. Refresh to check the native policies."):
   row.policies?.length?row.policies.map(policy=>h("div",{className:"hid-policy",key:policy.id},h("strong",null,policy.name||"UniFi policy"),
    h("p",{className:"hid-note"},(policy.enabled===true?"Enabled":policy.enabled===false?"Disabled":"Status unavailable")+" · Kill Switch "+(policy.kill_switch_enabled===true?"on":policy.kill_switch_enabled===false?"off":"unavailable")))):
    h("p",{className:"hid-note"},"No policies assigned. Choose this connection in the UniFi policy editor."))),
  !rows.length&&h("p",{className:"hid-note"},"Create a connection before assigning policies."));
 const diagnostics=h("section",{className:"hid-section",style:{maxWidth:720}},h("h3",null,"Diagnostics"),
  details([["Interface version",UI_VERSION],["Backend version",data?.version],["UniFi API",data?.network_api_available?"Available":"Unavailable"],["Native interface",data?.native_ui?.state||"Unavailable"],["Status updates",fresh?"Current · every 3 seconds":"Unavailable"]]),
  h("p",{className:"hid-note"},"Connection health and policy assignments are shown in Connections and Policies."));
 return h("div",{"data-hid-panel":""},h("style",null,CSS),
  h("div",{className:"hid-head"},h("div",null,h("h2",null,"Hiddify Client"),h("p",{className:"hid-muted"},"Native VPN connections")),
   h("div",{className:"hid-actions"},btn("Refresh",()=>refresh()),btn("Add connection",()=>open(),true,!available))),
  h("div",{className:"hid-tabs",role:"tablist","aria-label":"Hiddify"},["connections","subscriptions","policies","diagnostics"].map(value=>h("button",{key:value,type:"button",role:"tab","aria-selected":tab===value,onClick:()=>setTab(value)},value[0].toUpperCase()+value.slice(1)))),
  data&&!compatible&&h("p",{className:"hid-alert",role:"alert"},"The interface and backend need the same application update. Complete the update and reload this page."),
  readError&&h("p",{className:"hid-alert",role:"alert"},readError),error&&h("p",{className:"hid-alert",role:"alert"},error),
  (busy||notice)&&h("p",{className:"hid-feedback",role:"status"},busy||notice),
  tab==="connections"?connections:tab==="subscriptions"?subscriptions:tab==="policies"?policies:diagnostics);
}
