"use strict";
/* Functional on-gateway local proxy client UI. Never render remote input as HTML. */
(() => {
  const API="/proxy/network/hiddify-native/api/";
  const $=id=>document.getElementById(id);
  let snapshot=null,csrf="",busy=false;
  const text=(id,value)=>{const el=$(id);if(el)el.textContent=String(value??"—")};
  const cell=(tr,value)=>{const td=document.createElement("td");td.textContent=String(value??"—");tr.append(td);return td};
  const status=(td,label,kind="")=>{const el=document.createElement("span");el.className="status "+kind;el.textContent=label;td.replaceChildren(el)};
  const error=message=>{const el=$("error");el.hidden=!message;el.textContent=String(message||"")};
  const time=value=>{const d=new Date(value);return Number.isNaN(d.getTime())?"—":d.toLocaleString()};
  const stateLabel=value=>String(value??"unknown").replaceAll("-"," ");
  const option=(value,label)=>new Option(String(label),String(value));
  const selectValue=(id,options,placeholder)=>{
    const el=$(id),current=el.value;
    el.replaceChildren(option("",placeholder));
    for(const entry of options)el.add(option(entry.value,entry.label));
    if(options.some(entry=>String(entry.value)===current))el.value=current;
    return el;
  };
  function tab(name){
    for(const b of document.querySelectorAll("[data-tab]")){
      const current=b.dataset.tab===name;
      b.classList.toggle("active",current);
      if(current)b.setAttribute("aria-current","page");
      else b.removeAttribute("aria-current");
    }
    for(const screen of document.querySelectorAll(".screen"))screen.hidden=screen.id!=="screen-"+name;
  }
  function displayClient(client){
    const connected=client.state==="connected";
    text("client-status",stateLabel(client.state));
    text("client-active-endpoint",client.name||"No endpoint selected");
    text("client-protocol",client.protocol||"—");
    text("client-proxy-port",client.installed?"127.0.0.1:"+(client.proxy_port||53180):"Core not installed");
    $("client-disconnect").disabled=busy||!connected;
    $("client-test").disabled=busy||!connected;
    $("client-connect").disabled=busy||connected||!client.installed||!$("client-endpoint").value;
    if(!connected&&client.state!=="stopped")text("client-test-result","Client is "+stateLabel(client.state));
  }
  function render(s){
    snapshot=s;
    $("panel-status").textContent=s.client?.state==="connected"?"Core connected":s.network_api_available?"UniFi connected · client stopped":"UniFi unavailable";
    $("panel-status").classList.toggle("good",!!s.client&&s.client.state==="connected");
    const subs=Array.isArray(s.subscriptions)?s.subscriptions:[];
    const slots=Array.isArray(s.slots)?s.slots:[];
    const native=s.native||{};
    text("metric-subscriptions",subs.length);
    text("metric-endpoints",subs.reduce((sum,x)=>sum+(Number(x.count)||0),0));
    text("metric-staged",slots.filter(x=>x.engine_staged&&x.bridge_staged).length);
    text("metric-native",native.native_clients??"Unavailable");
    text("fact-api",s.network_api_available?"Available":"Unavailable");
    text("fact-version",s.version||"—");
    text("fact-namespace",s.namespace?.owned?"Owned":s.namespace?.exists?"Foreign / review":"Not created");
    text("fact-isolation",stateLabel(s.namespace?.isolation));
    text("fact-awg",native.awg_range_occupied?.length??"Unavailable");
    text("fact-hiddify",native.hiddify_range_occupied?.length??"Unavailable");
    text("fact-capacity",native.free_client_profiles??"Unavailable");
    const subRows=$("subscription-rows");subRows.replaceChildren();
    for(const sub of subs){
      const tr=document.createElement("tr");
      cell(tr,sub.alias);cell(tr,sub.count);cell(tr,time(sub.updated_utc));
      subRows.append(tr);
    }
    $("subscriptions-empty").hidden=subs.length!==0;
    const conn=$("connection-rows");conn.replaceChildren();
    for(const item of slots){
      const tr=document.createElement("tr");
      cell(tr,item.slot);cell(tr,item.tun);cell(tr,item.bridge);cell(tr,item.port);
      status(cell(tr,""),item.engine_staged?"Staged":"Not staged",item.engine_staged?"ok":"");
      status(cell(tr,""),stateLabel(item.profile),item.profile==="disabled-owned"?"ok":item.profile==="manual-review"?"error":"");
      status(cell(tr,""),stateLabel(item.pbr),item.pbr==="disabled-owned"?"ok":item.pbr==="manual-review"?"error":"");
      conn.append(tr);
    }
    const lan=Array.isArray(s.targets)?s.targets:[];
    selectValue("target-network",lan.map(x=>({value:x.id,label:x.name})),"Select a LAN network");
    $("plan-button").disabled=busy||!s.network_api_available||!slots.some(x=>x.bridge_staged)||lan.length===0;
    const items=subs.map(x=>({value:x.alias,label:x.alias+" ("+x.count+" endpoints)"}));
    selectValue("client-subscription",items,"Select a saved subscription");
    selectValue("subscription-refresh-alias",items,"Select a saved subscription");
    displayClient(s.client||{state:"stopped",installed:false});
  }
  async function load({clearError=false}={}){
    $("refresh").disabled=true;
    if(clearError)error("");
    try{
      const response=await fetch(API+"state",{method:"GET",credentials:"same-origin",cache:"no-store"});
      if(!response.ok)throw Error(response.status===403?"UniFi administrator access required.":"Unable to read Hiddify client status");
      csrf=response.headers.get("X-CSRF-Token")||"";
      const result=await response.json();
      if(result?.mode!=="client-test")throw Error("Panel is not updated to functional client mode");
      render(result);
    }catch(exc){error(exc.message)}
    finally{$("refresh").disabled=false}
  }
  async function post(name,value){
    if(!csrf)throw Error("Session token missing: refresh the panel from the UniFi console");
    const response=await fetch(API+name,{
      method:"POST",credentials:"same-origin",cache:"no-store",
      headers:{"Content-Type":"application/json","X-CSRF-Token":csrf},
      body:JSON.stringify(value),
    });
    let result=null;
    try{result=await response.json()}catch{throw Error("Invalid gateway response")}
    if(!response.ok)throw Error(result.error||"Gateway operation failed");
    return result;
  }
  async function operation(fn){
    if(busy)return;
    busy=true;error("");
    $("client-connect").disabled=true;$("client-disconnect").disabled=true;
    $("client-test").disabled=true;
    try{await fn()}catch(exc){error(exc.message)}
    finally{busy=false;await load({clearError:false})}
  }
  async function endpoints(){
    const alias=$("client-subscription").value;
    const select=$("client-endpoint");
    select.replaceChildren(option("","Select an endpoint"));select.disabled=true;
    $("client-connect").disabled=true;
    if(!alias)return;
    try{
      const result=await post("endpoints",{alias});
      if(!Array.isArray(result.endpoints))throw Error("Invalid subscription endpoint list");
      for(const entry of result.endpoints){
        select.add(option(entry.id,entry.name+" · "+entry.protocol));
      }
      select.disabled=false;
      $("client-connect").disabled=busy||snapshot?.client?.state==="connected"||!select.value;
    }catch(exc){error(exc.message)}
  }
  async function addSubscription(event){
    event.preventDefault();
    await operation(async()=>{
      const alias=$("subscription-alias").value.trim();
      const url=$("subscription-url").value.trim();
      await post("subscription/add",{alias,url});
      $("subscription-url").value="";
      text("client-test-result","Subscription "+alias+" saved on the gateway");
    });
  }
  async function refreshSubscription(event){
    event.preventDefault();
    const alias=$("subscription-refresh-alias").value;
    if(!alias)return;
    await operation(async()=>{await post("subscription/refresh",{alias})});
  }
  async function connect(event){
    event.preventDefault();
    const alias=$("client-subscription").value;
    const endpoint_id=$("client-endpoint").value;
    if(!alias||!endpoint_id){error("Choose a subscription and endpoint");return}
    await operation(async()=>{
      const result=await post("client/start",{alias,endpoint_id});
      text("client-test-result",result.state==="connected"?"Hiddify Core connected. Click Test HTTPS to verify Internet access.":"Client started but proxy is not ready");
    });
  }
  async function disconnect(){
    await operation(async()=>{
      await post("client/stop",{});
      text("client-test-result","Hiddify Core disconnected");
    });
  }
  async function testConnection(){
    await operation(async()=>{
      const result=await post("client/test",{});
      text("client-test-result",result.ok?"PASS — HTTPS 204 through selected Hiddify proxy":"FAIL — No verified HTTPS response through proxy");
    });
  }
  async function preview(event){
    event.preventDefault();
    const slot=Number($("profile-slot").value);
    const name=$("profile-name").value.trim();
    const target=$("target-network").value;
    $("plan-result").hidden=true;$("plan-placeholder").hidden=false;
    if(!snapshot?.slots?.some(s=>s.slot===slot&&s.bridge_staged)){
      error("Stage a local WireGuard bridge configuration before previewing this slot");return;
    }
    await operation(async()=>{
      const result=await post("plan",{slot,name,target_type:"NETWORK",target_value:target});
      text("preview-profile",result.profile_name+" ("+result.profile_status+")");
      text("preview-route",result.target_type+" ("+result.route_status+")");
      text("preview-killswitch",result.kill_switch?"Enabled":"Unavailable");
      $("plan-result").hidden=false;$("plan-placeholder").hidden=true;
    });
  }
  document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>tab(b.dataset.tab)));
  $("refresh").addEventListener("click",()=>load({clearError:true}));
  $("subscription-form").addEventListener("submit",addSubscription);
  $("subscription-refresh-form").addEventListener("submit",refreshSubscription);
  $("client-subscription").addEventListener("change",endpoints);
  $("client-endpoint").addEventListener("change",()=>displayClient(snapshot?.client||{}));
  $("client-connect-form").addEventListener("submit",connect);
  $("client-disconnect").addEventListener("click",disconnect);
  $("client-test").addEventListener("click",testConnection);
  $("plan-form").addEventListener("submit",preview);
  $("profile-slot").addEventListener("change",()=>{$("plan-result").hidden=true;$("plan-placeholder").hidden=false});
  load();
})();
