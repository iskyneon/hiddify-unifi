"use strict";
/* Functional on-gateway local proxy client UI. Never render remote input as HTML. */
(() => {
  const API="/proxy/network/hiddify-native/api/";
  const UI_VERSION="0.1.0-alpha.5";
  const $=id=>document.getElementById(id);
  let snapshot=null,csrf="",busy=false,nativePlan=null,nativeEndpointRequest=0;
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
    text("build-version","UI v"+UI_VERSION+" · API v"+(s.version||"unavailable"));
    $("version-warning").hidden=s.version===UI_VERSION;
    text("version-warning","UI and API versions differ. Reload the page after completing the product upgrade; native changes are unavailable until they match.");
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
    const items=subs.map(x=>({value:x.alias,label:x.alias+" ("+x.count+" endpoints)"}));
    selectValue("client-subscription",items,"Select a saved subscription");
    selectValue("subscription-refresh-alias",items,"Select a saved subscription");
    selectValue("native-subscription",items,"Select a saved subscription");
    const staged=slots.find(x=>x.slot===1)||{},pilot=s.native_pilot||{};
    text("native-staged",staged.engine_staged&&staged.bridge_staged?"Prepared · slot 1":staged.engine_staged||staged.bridge_staged?"Incomplete · inspect before continuing":"Not prepared");
    text("native-profile",pilot.native_profile==="disabled-owned"?"Created · disabled":pilot.native_profile==="absent"||pilot.state==="not-provisioned"?"Not created":stateLabel(pilot.native_profile));
    text("native-pbr",pilot.pbr==="disabled-owned"?"Created · disabled":pilot.pbr==="absent"||pilot.state==="not-provisioned"?"Not created":stateLabel(pilot.pbr));
    text("native-state",stateLabel(pilot.state));
    if(nativePlan&&!currentNativePlan())invalidateNativePlan();
    nativeControls();
    displayClient(s.client||{state:"stopped",installed:false});
  }
  const nativeForm=()=>({slot:1,name:$("profile-name").value.trim(),target_type:"NETWORK",target_value:$("target-network").value});
  function nativeReady(){
    return snapshot?.version===UI_VERSION&&snapshot?.provision_disabled_supported===true
      &&snapshot?.network_api_available===true&&snapshot?.native_pilot?.state==="not-provisioned"
      &&snapshot?.slots?.some(s=>s.slot===1&&s.engine_staged&&s.bridge_staged);
  }
  function currentNativePlan(){
    const form=nativeForm();
    return !!nativePlan&&nativeReady()&&!!form.name&&!!form.target_value
      &&snapshot?.targets?.some(x=>x.id===form.target_value)
      &&JSON.stringify(form)===JSON.stringify(nativePlan);
  }
  function invalidateNativePlan(){
    nativePlan=null;$("native-confirm").checked=false;
    $("plan-result").hidden=true;$("plan-placeholder").hidden=false;
    nativeControls();
  }
  function nativeControls(){
    const staged=snapshot?.slots?.find(x=>x.slot===1)||{};
    const unavailable=snapshot?.provision_disabled_supported!==true||snapshot?.version!==UI_VERSION;
    const apiUnavailable=unavailable||snapshot?.network_api_available!==true;
    const form=nativeForm();
    $("native-stage").disabled=busy||unavailable||staged.engine_staged||staged.bridge_staged||!$("native-subscription").value||!$("native-endpoint").value;
    $("plan-button").disabled=busy||!nativeReady()||!form.target_value||!form.name;
    $("native-create").disabled=busy||!currentNativePlan()||!$("native-confirm").checked;
    $("native-inspect").disabled=busy||apiUnavailable;
    $("native-rollback").disabled=busy||apiUnavailable||!$("native-rollback-confirm").checked;
    for(const id of ["profile-name","target-network","native-confirm","native-rollback-confirm"]){$(id).disabled=busy||unavailable;}
    $("native-subscription").disabled=busy||unavailable||!!staged.engine_staged||!!staged.bridge_staged;
    $("native-endpoint").disabled=busy||unavailable||!!staged.engine_staged||!!staged.bridge_staged||!$("native-subscription").value;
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
    if(name.startsWith("native/")){
      if(snapshot?.version!==UI_VERSION)throw Error("The UI and API versions differ. Complete the Hiddify update, then reload this page.");
      if(snapshot?.provision_disabled_supported!==true)throw Error("Native UniFi integration is unavailable. Refresh the panel after completing the product upgrade.");
      if(name!=="native/stage"&&snapshot?.network_api_available!==true)throw Error("The UniFi Network API is unavailable. Refresh the panel before changing native objects.");
    }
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
    nativeControls();
    $("client-connect").disabled=true;$("client-disconnect").disabled=true;
    $("client-test").disabled=true;
    try{await fn()}catch(exc){error(exc.message)}
    finally{busy=false;await load({clearError:false})}
  }
  async function nativeEndpoints(){
    const request=++nativeEndpointRequest,alias=$("native-subscription").value;
    const select=$("native-endpoint");
    select.replaceChildren(option("","Select an endpoint"));
    nativeControls();
    if(!alias)return;
    try{
      const result=await post("endpoints",{alias});
      if(request!==nativeEndpointRequest||alias!==$("native-subscription").value)return;
      if(!Array.isArray(result.endpoints))throw Error("Invalid subscription endpoint list");
      for(const entry of result.endpoints)select.add(option(entry.id,entry.name+" · "+entry.protocol));
      nativeControls();
    }catch(exc){if(request===nativeEndpointRequest)error(exc.message)}
  }
  async function stageNative(event){
    event.preventDefault();
    const alias=$("native-subscription").value,endpoint_id=$("native-endpoint").value;
    if(!alias||!endpoint_id){error("Choose a subscription and server");return}
    invalidateNativePlan();
    await operation(async()=>{
      await post("native/stage",{alias,endpoint_id});
      text("native-notice","Configuration prepared. Select a LAN and preview changes to create the native VPN Client.");
    });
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
    const form=nativeForm();
    invalidateNativePlan();
    if(!form.name||!form.target_value){error("Enter a profile name and explicitly select a LAN network");return}
    if(!nativeReady()){
      error("Refresh native status and prepare the Hiddify server before previewing changes");return;
    }
    await operation(async()=>{
      const result=await post("native/plan",form);
      nativePlan=form;
      text("preview-profile",result.profile_name+" ("+result.profile_status+")");
      const network=snapshot.targets.find(x=>x.id===form.target_value);
      text("preview-route",(network?.name||"Selected LAN")+" ("+result.route_status+")");
      text("preview-killswitch",result.kill_switch?"Enabled":"Unavailable");
      $("plan-result").hidden=false;$("plan-placeholder").hidden=true;
    });
  }
  async function createNative(){
    if(!currentNativePlan()||!$("native-confirm").checked){
      invalidateNativePlan();error("Preview the current choices and confirm creation first");return;
    }
    const form={...nativePlan,confirmed:true};
    invalidateNativePlan();
    await operation(async()=>{
      const result=await post("native/provision-disabled",form);
      if(result.state!=="ready-disabled"||result.profile_verified!==true||result.pbr_verified!==true)throw Error("Native objects need inspection before continuing");
      text("native-notice","Created and verified in UniFi Network: "+form.name+" and its PBR. Both remain disabled. Open Settings → VPN → VPN Client to see the profile.");
    });
  }
  async function inspectNative(){
    await operation(async()=>{
      const result=await post("native/inspect",{slot:1});
      text("native-notice","Native VPN / PBR: "+stateLabel(result.pilot?.state));
    });
  }
  async function rollbackNative(){
    if(!$("native-rollback-confirm").checked)return;
    $("native-rollback-confirm").checked=false;
    invalidateNativePlan();
    await operation(async()=>{
      await post("native/rollback-disabled",{slot:1,confirmed:true});
      text("native-notice","Verified disabled Hiddify VPN Client and PBR removed. Prepared server configuration retained.");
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
  $("profile-name").addEventListener("input",invalidateNativePlan);
  $("target-network").addEventListener("change",invalidateNativePlan);
  $("native-subscription").addEventListener("change",nativeEndpoints);
  $("native-endpoint").addEventListener("change",nativeControls);
  $("native-stage-form").addEventListener("submit",stageNative);
  $("native-confirm").addEventListener("change",nativeControls);
  $("native-create").addEventListener("click",createNative);
  $("native-inspect").addEventListener("click",inspectNative);
  $("native-rollback-confirm").addEventListener("change",nativeControls);
  $("native-rollback").addEventListener("click",rollbackNative);
  tab("integration");
  load();
})();

