"use strict";
/* Companion UI: never interpolate user/network data via innerHTML. */
(()=>{
 const API="/proxy/network/hiddify-native/api/";
 const $=id=>document.getElementById(id);
 let snapshot=null,csrf="";
 const text=(id,value)=>{const el=$(id);if(el)el.textContent=String(value??"—")};
 const cell=(tr,value)=>{const td=document.createElement("td");td.textContent=String(value??"—");tr.append(td);return td};
 const status=(td,label,kind="")=>{const el=document.createElement("span");el.className="status "+kind;el.textContent=label;td.replaceChildren(el)};
 const error=message=>{const el=$("error");el.hidden=!message;el.textContent=String(message||"")};
 const time=value=>{const d=new Date(value);return Number.isNaN(d.getTime())?"—":d.toLocaleString()};
 const stateLabel=value=>String(value??"unknown").replaceAll("-"," ");
 function tab(name){for(const b of document.querySelectorAll("[data-tab]")){const active=b.dataset.tab===name;b.classList.toggle("active",active);if(active)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current")}for(const s of document.querySelectorAll(".screen"))s.hidden=s.id!=="screen-"+name}
 function render(s){
  snapshot=s;$("panel-status").textContent=s.network_api_available?"Read-only · UniFi connected":"Read-only · UniFi unavailable";$("panel-status").classList.toggle("good",!!s.network_api_available);
  const subs=Array.isArray(s.subscriptions)?s.subscriptions:[],slots=Array.isArray(s.slots)?s.slots:[],native=s.native||{};
  text("metric-subscriptions",subs.length);text("metric-endpoints",subs.reduce((sum,x)=>sum+(Number(x.count)||0),0));text("metric-staged",slots.filter(x=>x.engine_staged&&x.bridge_staged).length);text("metric-native",native.native_clients??"Unavailable");
  text("fact-api",s.network_api_available?"Available":"Unavailable");text("fact-version",s.version||"—");text("fact-namespace",s.namespace?.owned?"Owned":s.namespace?.exists?"Foreign / review":"Not created");text("fact-isolation",stateLabel(s.namespace?.isolation));
  text("fact-awg",native.awg_range_occupied?.length??"Unavailable");text("fact-hiddify",native.hiddify_range_occupied?.length??"Unavailable");text("fact-capacity",native.free_client_profiles??"Unavailable");
  const subRows=$("subscription-rows");subRows.replaceChildren();for(const x of subs){const tr=document.createElement("tr");cell(tr,x.alias);cell(tr,x.count);cell(tr,time(x.updated_utc));subRows.append(tr)}$("subscriptions-empty").hidden=subs.length!==0;
  const conn=$("connection-rows");conn.replaceChildren();for(const x of slots){const tr=document.createElement("tr");cell(tr,x.slot);cell(tr,x.tun);cell(tr,x.bridge);cell(tr,x.port);status(cell(tr,""),x.engine_staged?"Staged":"Not staged",x.engine_staged?"ok":"");status(cell(tr,""),stateLabel(x.profile),x.profile==="disabled-owned"?"ok":x.profile==="manual-review"?"error":"");status(cell(tr,""),stateLabel(x.pbr),x.pbr==="disabled-owned"?"ok":x.pbr==="manual-review"?"error":"");conn.append(tr)}
  const choice=$("target-network");choice.replaceChildren(new Option("Select a LAN network",""));for(const lan of (Array.isArray(s.targets)?s.targets:[]))choice.add(new Option(String(lan.name),String(lan.id)));
  $("plan-button").disabled=!s.network_api_available||!slots.some(x=>x.bridge_staged)||choice.options.length<2;
 }
 async function refresh(){
  $("refresh").disabled=true;error("");
  try{const response=await fetch(API+"state",{method:"GET",credentials:"same-origin",cache:"no-store"});if(!response.ok)throw Error(response.status===403?"Administrator access required. Open this page from your local UniFi session.":"Unable to read Hiddify panel state.");
   csrf=response.headers.get("X-CSRF-Token")||"";const body=await response.json();if(body?.mode!=="read-only")throw Error("Unexpected panel response");render(body);
  }catch(e){error(e.message)}finally{$("refresh").disabled=false}
 }
 async function preview(event){
  event.preventDefault();error("");$("plan-result").hidden=true;$("plan-placeholder").hidden=false;
  const slot=Number($("profile-slot").value),name=$("profile-name").value.trim(),target=$("target-network").value;
  if(!snapshot?.slots?.some(s=>s.slot===slot&&s.bridge_staged)){error("Stage a local WireGuard bridge configuration before previewing this slot.");return}
  if(!csrf){error("The UniFi session CSRF token is unavailable. Reopen this page through UniFi.");return}
  $("plan-button").disabled=true;
  try{const response=await fetch(API+"plan",{method:"POST",credentials:"same-origin",cache:"no-store",headers:{"Content-Type":"application/json","X-Provided-Csrf-Token":csrf},body:JSON.stringify({slot,name,target_type:"NETWORK",target_value:target})});
   const result=await response.json();if(!response.ok)throw Error(result.error||"Unable to preview native VPN/PBR");
   text("preview-profile",result.profile_name+" ("+result.profile_status+")");text("preview-route",result.target_type+" ("+result.route_status+")");text("preview-killswitch",result.kill_switch?"Enabled":"Unavailable");$("plan-result").hidden=false;$("plan-placeholder").hidden=true;
  }catch(e){error(e.message)}finally{$("plan-button").disabled=false}
 }
 document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>tab(b.dataset.tab)));
 $("refresh").addEventListener("click",refresh);$("plan-form").addEventListener("submit",preview);
 $("profile-slot").addEventListener("change",()=>{$("plan-result").hidden=true;$("plan-placeholder").hidden=false});
 refresh();
})();
