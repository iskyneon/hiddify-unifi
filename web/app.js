"use strict";
// Managed native VPN connections. Remote values are rendered only as text.
(() => {
  const API="/proxy/network/hiddify-native/api/",UI_VERSION="0.1.0-alpha.6-dev.1";
  const STATES={disabled:"Stopped",stopped:"Stopped",connecting:"Connecting…",online:"Online",offline:"Offline",error:"Error",unavailable:"Unavailable",unbound:"Profile missing",creating:"Creating…",deleting:"Deleting…",conflict:"Needs attention"};
  const $=id=>document.getElementById(id);
  let snapshot=null,csrf="",fresh=false,busy="",form=null,deletion=null,endpoints=[],endpointsAlias="",endpointBusy=false;
  let active=true,poll=null,reading=null,endpointRead=null,endpointSeq=0,subscriptionSignature="";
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
    for(const item of document.querySelectorAll("[data-tab]")){
      const current=item.dataset.tab===name;item.classList.toggle("active",current);
      if(current)item.setAttribute("aria-current","page");else item.removeAttribute("aria-current");
    }
    for(const item of document.querySelectorAll(".screen"))item.hidden=item.id!=="screen-"+name;
  }
  function policyURL(value){
    if(typeof value!=="string"||!/^\/(?!\/)/.test(value)||/[\\\u0000-\u0020]/.test(value))return "";
    try{const url=new URL(value,location.origin);return url.origin===location.origin?url.pathname+url.search+url.hash:""}catch{return ""}
  }
  function checkAPI(path){
    if(!fresh||!compatible())throw Error("Refresh Hiddify after completing the application update before making changes.");
    if(path.startsWith("connections/")&&!available())throw Error("UniFi connection management is unavailable. Refresh the connection status and try again.");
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
      snapshot=result;fresh=true;feedback("read-error","");render();
    }catch(error){if(active&&reading===controller){fresh=false;feedback("read-error","Unable to refresh connection status. Check your UniFi session and refresh.");render()}}
    finally{if(reading===controller){reading=null;$("refresh").disabled=false}}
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
        button("Policies ("+(row.policies_available===false?"?":row.policies?.length||0)+")",()=>{select("policy-connection",rows().map(item=>({value:item.slot,label:item.name})),"All connections",String(row.slot));renderPolicies();tab("policies")},false,false,prefix+"policies"),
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
    const chosen=$("policy-connection").value;
    select("policy-connection",rows().map(row=>({value:row.slot,label:row.name})),"All connections",chosen);
    const link=policyURL(snapshot?.policy_editor_url);$("policy-editor-link").hidden=!link;
    if(link)$("policy-editor-link").setAttribute("href",link);else $("policy-editor-link").removeAttribute("href");
    const container=$("policy-groups");container.replaceChildren();
    for(const row of rows().filter(item=>!$("policy-connection").value||String(item.slot)===$("policy-connection").value)){
      const group=node("section",null,"panel");group.append(node("h2",row.name));
      if(row.policies_available===false){group.append(node("p","Policy assignments are unavailable. Refresh to check the native policies.","muted"));container.append(group);continue}
      if(!row.policies?.length)group.append(node("p","No policies assigned. Choose this connection in the UniFi policy editor.","muted"));
      for(const policy of row.policies||[]){
        const item=node("div",null,"policy");item.append(node("strong",policy.name||"UniFi policy"),node("p",(policy.enabled===true?"Enabled":policy.enabled===false?"Disabled":"Status unavailable")+" · Kill Switch "+(policy.kill_switch_enabled===true?"on":policy.kill_switch_enabled===false?"off":"unavailable"),"muted"));group.append(item);
      }
      container.append(group);
    }
    $("policies-empty").hidden=rows().length!==0;
  }
  function editValid(){return !form||form.slot==null||rows().some(row=>row.slot===form.slot&&identified(row)&&row.connection_id===form.connection_id)}
  function controls(){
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
  $("refresh").addEventListener("click",()=>load());$("add-connection").addEventListener("click",()=>open());
  $("empty-action").addEventListener("click",()=>subscriptions().length?open():tab("subscriptions"));
  $("editor-close").addEventListener("click",close);$("editor-cancel").addEventListener("click",close);
  $("editor-add-subscription").addEventListener("click",()=>tab("subscriptions"));
  $("connection-form").addEventListener("submit",save);$("connection-name").addEventListener("input",controls);
  $("connection-subscription").addEventListener("change",()=>loadEndpoints($("connection-subscription").value));
  $("connection-endpoint").addEventListener("change",controls);$("connection-enabled").addEventListener("change",controls);
  $("delete-cancel").addEventListener("click",()=>{deletion=null;renderDelete()});$("delete-confirm").addEventListener("click",remove);
  $("subscription-form").addEventListener("submit",addSubscription);$("subscription-alias").addEventListener("input",controls);$("subscription-url").addEventListener("input",controls);
  $("policy-connection").addEventListener("change",renderPolicies);
  window.addEventListener("pagehide",()=>{active=false;clearInterval(poll);poll=null;endpointSeq++;for(const controller of controllers)controller.abort();controllers.clear();reading=null;fresh=false});
  window.addEventListener("pageshow",()=>{if(!active){active=true;poll=setInterval(()=>load(),3000);load()}});
  tab("connections");controls();load();poll=setInterval(()=>load(),3000);
})();
