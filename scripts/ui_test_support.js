"use strict";
// Test-only browser primitives and one behavioral contract for both shipped UIs.
const assert=require("node:assert/strict");
const CONNECTION_ID="1".repeat(32);
const copy=value=>JSON.parse(JSON.stringify(value));
const settle=async()=>{for(let turn=0;turn<8;turn++)await new Promise(resolve=>setImmediate(resolve));};
function connection(patch={}){
  return {slot:1,connection_id:CONNECTION_ID,name:"Home VPN",alias:"demo",endpoint_id:"ws",endpoint_name:"West WS",protocol:"vless",
    network_id:"native-1",enabled:false,state:"disabled",message:"",public_ip:null,latency_ms:null,
    native_verified:true,native_enabled:false,health_checked:false,policies:[],selection_mode:"manual",candidate_ids:[],...patch};
}
function operationJob(patch={}){
  return {job_id:"c".repeat(32),request_id:"d".repeat(32),kind:"update",slot:1,connection_id:CONNECTION_ID,name:"Home VPN",state:"queued",phase:"queued",tested:0,total:2,healthy:0,cancellable:true,message:"",error_code:null,result:null,...patch};
}
function fixture(patch={}){
  return {version:"0.3.5",site:"default",mode:"native-connections",activation_supported:true,network_api_available:true,
    subscriptions:[{alias:"demo",name:"Demo",count:2,revision:"demo-1",used_by:[]},{alias:"backup",name:"Backup",count:1,revision:"backup-1",used_by:[]}],connections:[],connection_operation:null,native_ui:{state:"current"},...patch};
}
function memoryStorage(){
  const values=new Map();return {values,getItem:key=>values.has(key)?values.get(key):null,setItem:(key,value)=>values.set(key,String(value)),removeItem:key=>values.delete(key)};
}
function policyRoute(patch={}){
  return {_id:"route-1",description:"Guest devices",network_id:"native-1",enabled:true,kill_switch_enabled:true,matching_target:"INTERNET",target_devices:[{type:"NETWORK",network_id:"lan-1"}],...patch};
}
function timers(){
  let next=1;const intervals=new Map(),timeouts=new Map();
  return {intervals,timeouts,
    setInterval(callback,delay){const id=next++;intervals.set(id,{callback,delay});return id},
    clearInterval(id){intervals.delete(id)},
    setTimeout(callback,delay){const id=next++;timeouts.set(id,{callback,delay});return id},
    clearTimeout(id){timeouts.delete(id)},
    tick(){for(const item of [...intervals.values()])item.callback()},
    expire(delay){for(const [id,item] of [...timeouts])if(item.delay===delay){timeouts.delete(id);item.callback()}},
  };
}
function fakeAPI(state=fixture()){
  const calls=[],holds=[],failures=new Map();
  const servers={demo:[{id:"ws",name:"West WS",protocol:"vless",compatible:true},{id:"xhttp",name:"East XHTTP",protocol:"vless",compatible:true}],backup:[{id:"backup-server",name:"Backup server",protocol:"trojan",compatible:true}]};
  const nativeRoutes=state.policy_routes||state.connections.flatMap(row=>(row.policies||[]).map(policy=>policyRoute({_id:policy.id,description:policy.name,network_id:row.network_id,enabled:policy.enabled,kill_switch_enabled:policy.kill_switch_enabled})));
  const nativeNetworks=state.policy_networks||state.connections.filter(row=>row.network_id).map(row=>({_id:row.network_id,name:row.name,enabled:row.enabled,purpose:"vpn-client"}));
  const api={state,calls,failures,servers,routes:copy(nativeRoutes),networks:copy(nativeNetworks),nativeWriteFailures:new Map(),nativeToken:"ui-test-csrf",panelToken:"ui-test-csrf",
    events:state.test_events||[],history:state.test_history||null,diagnosticJob:state.test_diagnostic_job||null,
    settings:{version:"0.3.5",channel:"Release",core_version:"test-core",revision:"settings-1",settings:{health_url:"https://1.1.1.1/cdn-cgi/trace",health_interval:10,health_timeout:8,failure_threshold:3,failover_cooldown:60,candidate_concurrency:2}},
    completeSelection(state="completed"){
      const job=api.state.connection_operation;assert.ok(job);
      if(state==="completed"){
        const payload=api.selectionPayload,previous=api.state.connections.find(row=>row.connection_id===job.connection_id),alias=payload.alias||previous?.alias;
        const server=servers[alias].find(row=>row.compatible!==false&&(!payload.candidate_ids?.length||payload.candidate_ids.includes(row.id)));
        const result=previous||connection({slot:Math.max(0,...api.state.connections.map(row=>row.slot))+1});
        Object.assign(result,payload,{endpoint_id:server.id,endpoint_name:server.name,enabled:true,state:"connecting",selection_mode:"automatic"});
        if(!previous)api.state.connections.push(result);job.result={slot:result.slot,connection_id:result.connection_id};
      }
      Object.assign(job,{state,phase:"finished",cancellable:false});return job;
    },
    holdNext(path){let release;const promise=new Promise(resolve=>{release=resolve});const held={path,promise,release,signal:null};holds.push(held);return held},
    async fetch(url,options={}){
      const routesMatch=/^\/proxy\/network\/v2\/api\/site\/([^/]+)\/trafficroutes(?:\/([^/]+))?$/.exec(url);
      const networksMatch=/^\/proxy\/network\/api\/s\/([^/]+)\/rest\/networkconf$/.exec(url);
      const path=routesMatch?"policies/routes"+(routesMatch[2]?"/"+routesMatch[2]:""):networksMatch?"policies/networks":url.split("/api/")[1],payload=options.body?JSON.parse(options.body):null;
      const call={path,url,site:routesMatch?.[1]||networksMatch?.[1],body:payload,method:options.method,signal:options.signal};calls.push(call);
      assert.equal(options.credentials,"same-origin");assert.equal(options.cache,"no-store");assert.ok(options.signal);
      if(payload)assert.equal(options.headers["X-CSRF-Token"],"ui-test-csrf");
      const captured=path==="state"?copy(api.state):path==="endpoints"?copy({endpoints:servers[payload.alias]||[]}):null;
      const held=holds.find(item=>item.path===path&&!item.signal);
      if(held){held.signal=options.signal;await new Promise((resolve,reject)=>{
        const abort=()=>{const error=Error("Aborted");error.name="AbortError";reject(error)};
        if(options.signal.aborted)return abort();
        options.signal.addEventListener("abort",abort,{once:true});
        held.promise.then(()=>{options.signal.removeEventListener("abort",abort);resolve()});
      })}
      if(options.signal.aborted){const error=Error("Aborted");error.name="AbortError";throw error}
      if(["connections/update","connections/enable","connections/delete"].includes(path)){
        const selected=api.state.connections.find(row=>row.slot===payload.slot);
        if(!selected||!payload.connection_id||selected.connection_id!==payload.connection_id)return {ok:false,status:409,headers:{get:()=>"ui-test-csrf"},json:async()=>({error:"The connection changed. Refresh before retrying."})};
      }
      let failure=failures.get(path),body;
      if(!failure&&path==="policies/routes"&&state.policy_unavailable)failure="Native policy inventory unavailable";
      if(failure)body={error:failure};
      else if(routesMatch&&payload){
        assert.equal(options.method,"PUT");assert.equal(payload._id,routesMatch[2]);
        const index=api.routes.findIndex(row=>row._id===payload._id);assert.ok(index>=0,"existing native route");
        const writeFailure=api.nativeWriteFailures.get(payload._id);
        if(writeFailure!=="before")api.routes[index]=copy(payload);
        if(writeFailure){failure="Synthetic native write failure";body={error:failure}}
        else body={data:[copy(payload)]};
        for(const connection of api.state.connections)connection.policies=api.routes.filter(route=>route.network_id===connection.network_id).map(route=>({id:route._id,name:route.description,enabled:route.enabled,kill_switch_enabled:route.kill_switch_enabled}));
      }
      else if(routesMatch)body={data:copy(api.routes)};
      else if(networksMatch)body={data:copy(api.networks)};
      else if(path==="state")body=captured;
      else if(path==="endpoints")body=captured;
      else if(path==="settings/get")body=api.settings;
      else if(path==="settings/update"){
        if(payload.revision!==api.settings.revision){failure="Settings changed. Reload settings before saving.";body={error:failure}}
        else{api.settings={...api.settings,revision:api.settings.revision+"x",settings:copy(payload.settings)};body=api.settings}
      }else if(path==="events/list")body={events:api.events,updated:1800000000};
      else if(path==="history")body=api.history||{start:1800000000-payload.hours*3600,end:1800000000,updated:1800000000,connections:api.state.connections.map(row=>({connection_id:row.connection_id,slot:row.slot,name:row.name,segments:[],availability:null,observed_seconds:0}))};
      else if(path==="diagnostics/status"){
        if(payload.job_id&&payload.job_id!==api.diagnosticJob?.job_id){failure="This check was replaced; reopen Diagnostics to see the current job";body={error:failure}}
        else body=api.diagnosticJob;
      }
      else if(path==="diagnostics/start"){
        const selected=servers[payload.alias].filter(endpoint=>endpoint.compatible!==false&&(!payload.candidate_ids.length||payload.candidate_ids.includes(endpoint.id)));
        api.diagnosticJob={job_id:"job-1",alias:payload.alias,subscription_revision:api.state.subscriptions.find(item=>item.alias===payload.alias)?.revision,candidate_ids:payload.candidate_ids,state:"queued",created_at:1800000000,results:selected.map(endpoint=>({...endpoint,endpoint_id:endpoint.id,state:"queued",healthy:false,success_count:0,sample_count:0,requested_samples:3,latency_ms:null,error_code:""})),ranked:[],error_code:""};body=api.diagnosticJob;
      }else if(path==="diagnostics/cancel"){assert.equal(payload.job_id,api.diagnosticJob.job_id);api.diagnosticJob={...api.diagnosticJob,state:"cancelling",cancel_requested:true};body=api.diagnosticJob}
      else if(path==="subscription/add"){
        servers[payload.alias]=servers.demo;
        api.state.subscriptions.push({alias:payload.alias,name:payload.name,count:2,revision:payload.alias+"-1",used_by:[]});body={alias:payload.alias,count:2};
      }else if(path==="subscription/refresh"){
        const selected=api.state.subscriptions.find(item=>item.alias===payload.alias);Object.assign(selected,{count:servers[payload.alias]?.length||0,revision:selected.revision+"r"});body={alias:payload.alias,count:selected.count,revision:selected.revision};
      }
      else if(path==="subscription/update"||path==="subscription/delete"){
        const selected=api.state.subscriptions.find(item=>item.alias===payload.alias);
        if(!selected||selected.revision!==payload.revision){failure="Subscription changed. Refresh before retrying.";body={error:failure}}
        else if(path==="subscription/delete"){assert.equal(selected.used_by.length,0);api.state.subscriptions=api.state.subscriptions.filter(item=>item!==selected);body={deleted:true}}
        else{Object.assign(selected,{name:payload.name,revision:selected.revision+"x"});body=selected}
      }
      else if(path==="connections/operation/status")body=api.state.connection_operation;
      else if(path==="connections/operation/cancel"){
        const job=api.state.connection_operation;
        if(!job||job.job_id!==payload.job_id||!job.cancellable){failure="Select a cancellable server-selection job";body={error:failure}}
        else{Object.assign(job,{state:"cancelling",cancellable:false});body=job}
      }
      else if(["connections/create","connections/update","connections/enable"].includes(path)&&payload.enabled&&(payload.selection_mode==="automatic"||path==="connections/enable"&&api.state.connections.find(row=>row.slot===payload.slot)?.selection_mode==="automatic")){
        assert.match(payload.request_id,/^[a-f0-9]{32}$/);const previous=api.state.connections.find(row=>row.slot===payload.slot);
        if(["queued","running","cancelling"].includes(api.state.connection_operation?.state)){failure="Server selection is already running";body={error:failure}}
        else{api.selectionPayload=copy(payload);api.state.connection_operation=operationJob({job_id:payload.request_id,request_id:payload.request_id,kind:path.split("/")[1],slot:previous?.slot??null,connection_id:previous?.connection_id??null,name:payload.name||previous?.name});body={operation:api.state.connection_operation}}
      }
      else if(path==="connections/create"){
        const slot=Math.max(0,...api.state.connections.map(row=>row.slot))+1;
        const server=servers[payload.alias].find(row=>row.id===payload.endpoint_id)||servers[payload.alias].find(row=>row.compatible!==false&&(!payload.candidate_ids?.length||payload.candidate_ids.includes(row.id)));
        body=connection({...payload,slot,endpoint_id:server.id,network_id:"native-"+slot,endpoint_name:server.name,protocol:server.protocol,state:payload.enabled?"connecting":"disabled"});
        api.state.connections.push(body);
      }else if(path==="connections/update"||path==="connections/enable"){
        body=api.state.connections.find(row=>row.slot===payload.slot);assert.ok(body,"existing connection");
        if(path==="connections/enable"&&!payload.enabled&&api.state.connection_operation?.connection_id===body.connection_id&&["queued","running","cancelling"].includes(api.state.connection_operation.state))Object.assign(api.state.connection_operation,{state:"cancelling",cancellable:false});
        Object.assign(body,payload,{state:payload.enabled?"connecting":"disabled"});
        if(payload.endpoint_id){const server=servers[payload.alias].find(row=>row.id===payload.endpoint_id);Object.assign(body,{endpoint_name:server.name,protocol:server.protocol})}
      }else if(path==="connections/delete"){
        body=api.state.connections.find(row=>row.slot===payload.slot);Object.assign(body,{enabled:false,state:"deleting"});
      }else throw Error("Unexpected API operation: "+path);
      return {ok:!failure,status:failure?503:200,headers:{get:name=>name.toLowerCase()==="x-csrf-token"?(routesMatch||networksMatch?api.nativeToken:api.panelToken):null},json:async()=>copy(body),text:async()=>JSON.stringify(body)};
    },
  };
  return api;
}
function visibleText(value){
  if(value==null||typeof value==="boolean")return "";
  if(Array.isArray(value))return value.map(visibleText).join(" ");
  if(typeof value!=="object")return String(value);
  if(value.type==="style"||value.hidden||value.props?.hidden)return "";
  return (value._text||"")+" "+(value.children||[]).map(visibleText).join(" ");
}
async function behaviorSuite(name,makeUI){
  let passed=0;const filter=process.env.UI_TEST_FILTER?new RegExp(process.env.UI_TEST_FILTER):null;
  async function test(label,fn,state){
    if(filter&&!filter.test(label))return;
    const ui=await makeUI(state||fixture());
    try{await fn(ui);passed++;console.log("PASS "+name+": "+label)}finally{await ui.unmount()}
  }
  const mutations=ui=>ui.api.calls.filter(call=>call.path.startsWith("connections/"));
  async function fill(ui){await ui.click("Add connection");await ui.change("Connection name","Travel VPN");await ui.change("Subscription","demo");await ui.change("Server","xhttp")}
  await test("opens Connections and requires an explicit subscription and server",async ui=>{
    assert.equal(ui.activeTab(),"connections");assert.match(ui.text(),/Your first connection/);
    assert.doesNotMatch(ui.text(),/UniFi Integration|local proxy|Preview changes|disabled VPN Client/);
    await ui.click("Add connection");assert.equal(ui.field("Enable connection").checked,true);
    assert.equal(ui.field("Subscription").value,"");assert.equal(ui.field("Server").value,"");
    await ui.change("Connection name","Travel VPN");await ui.change("Subscription","demo");
    assert.equal(ui.field("Server").value,"");assert.equal(ui.button("Create connection").disabled,true);
    await ui.button("Create connection").invoke();await ui.settle();assert.equal(mutations(ui).length,0);
    await ui.change("Server","xhttp");assert.equal(ui.button("Create connection").disabled,false);
    assert.match(ui.text(),/assign a UniFi policy/);
  });
  await test("a first connection clearly leads to adding its subscription",async ui=>{
    await ui.click("Add connection");assert.match(ui.text(),/Add a subscription to choose a server/);
    assert.equal(ui.button("Create connection").disabled,true);await ui.click("Add a subscription");
    assert.equal(ui.activeTab(),"subscriptions");assert.equal(mutations(ui).length,0);
  },fixture({subscriptions:[]}));
  await test("creates an enabled native connection without a LAN and waits for real health",async ui=>{
    await fill(ui);await ui.click("Create connection");
    assert.deepEqual(mutations(ui).map(call=>({path:call.path,body:call.body})),[{path:"connections/create",body:{name:"Travel VPN",alias:"demo",endpoint_id:"xhttp",enabled:true,selection_mode:"manual",candidate_ids:[]}}]);
    assert.match(ui.card(1),/Connecting/);assert.doesNotMatch(ui.card(1),/Online/);
    Object.assign(ui.api.state.connections[0],{state:"online",public_ip:"198.51.100.8",latency_ms:47});await ui.poll();
    assert.match(ui.card(1),/Online/);assert.match(ui.card(1),/198\.51\.100\.8/);assert.match(ui.card(1),/47 ms/);
    assert.equal(ui.clock.intervals.size,1);assert.equal([...ui.clock.intervals.values()][0].delay,3000);
  });
  await test("edit drafts survive native toggles and keep the existing profile identity",async ui=>{
    await ui.click("Edit",1);await ui.change("Connection name","Draft name");await ui.change("Server","xhttp");await ui.check("Enable connection",true);
    Object.assign(ui.api.state.connections[0],{enabled:false,state:"disabled",name:"Changed outside"});await ui.poll();
    assert.equal(ui.field("Connection name").value,"Draft name");assert.equal(ui.field("Server").value,"xhttp");assert.equal(ui.field("Enable connection").checked,true);
    assert.equal(ui.button("Connect",1).disabled,false);
    await ui.click("Save changes");assert.deepEqual(mutations(ui).at(-1).body,{name:"Draft name",alias:"demo",endpoint_id:"xhttp",enabled:true,selection_mode:"manual",candidate_ids:[],slot:1,connection_id:CONNECTION_ID});
    assert.equal(mutations(ui).at(-1).path,"connections/update");assert.equal(ui.api.state.connections[0].network_id,"native-1");
  },fixture({connections:[connection({enabled:true,state:"online"})]}));
  await test("Connect and Stop follow the current native state",async ui=>{
    await ui.click("Connect",1);assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID,enabled:true});assert.match(ui.card(1),/Connecting/);
    await ui.click("Stop",1);assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID,enabled:false});assert.match(ui.card(1),/Stopped/);
    Object.assign(ui.api.state.connections[0],{enabled:true,state:"offline",message:"Server health check failed"});await ui.poll();
    assert.match(ui.card(1),/Offline/);assert.ok(ui.button("Stop",1));
    const stale=ui.button("Stop",1);ui.api.state.connections[0].connection_id="2".repeat(32);await ui.poll();
    const before=mutations(ui).length;await stale.invoke();await ui.settle();assert.equal(mutations(ui).length,before);assert.match(ui.text(),/connection changed/);
  },fixture({connections:[connection()]}));
  await test("policies remain separate, show Kill Switch and prevent unsafe deletion",async ui=>{
    await ui.click("Policies (1)",1);assert.match(ui.policyRow("p1"),/Guest devices Home VPN Enabled On/);
    assert.equal(ui.policyLink(),null,"do not invent a native settings URL");
    await ui.click("Connections");await ui.click("Delete",1);assert.equal(mutations(ui).length,0);
    assert.equal(ui.button("Delete connection").disabled,true);await ui.button("Delete connection").invoke();await ui.settle();
    assert.equal(mutations(ui).length,0);assert.match(ui.text(),/Reassign or remove/);
    ui.api.state.connections[0].policies=[];await ui.poll();await ui.click("Delete connection");
    assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID});assert.equal(mutations(ui).at(-1).path,"connections/delete");assert.match(ui.card(1),/Deleting/);
    ui.api.state.connections=[];await ui.poll();assert.match(ui.text(),/Your first connection/);
  },fixture({connections:[connection({policies:[{id:"p1",name:"Guest devices",enabled:true,kill_switch_enabled:true}]})]}));
  await test("refresh invalidates edit and deletion when a slot is reused",async ui=>{
    await ui.click("Edit",1);const queuedSave=ui.button("Save changes");await ui.click("Delete",1);ui.api.state.connections[0].connection_id="2".repeat(32);await ui.poll();
    assert.equal(ui.button("Save changes").disabled,true);assert.equal(ui.button("Delete connection").disabled,true);
    await queuedSave.invoke();await ui.button("Save changes").invoke();await ui.button("Delete connection").invoke();await ui.settle();assert.equal(mutations(ui).length,0);
  },fixture({connections:[connection()]}));
  await test("unavailable policy inventory is never presented as no assigned policies",async ui=>{
    await ui.click("Policies (?)",1);assert.match(ui.text(),/Policies are unavailable/);assert.match(ui.text(),/UniFi API HTTP 503/);assert.doesNotMatch(ui.text(),/No native policies yet/);
    await ui.click("Connections");await ui.click("Delete",1);assert.equal(ui.button("Delete connection").disabled,true);
    await ui.button("Delete connection").invoke();await ui.settle();assert.equal(mutations(ui).length,0);
    ui.api.state.connections[0].policies_available=true;await ui.poll();assert.equal(ui.button("Delete connection").disabled,false);
  },fixture({connections:[connection({policies_available:false})],policy_unavailable:true}));
  await test("an identified uncertain creation can finish its requested deletion",async ui=>{
    assert.equal(ui.button("Delete",1).disabled,false);await ui.click("Delete",1);await ui.click("Delete connection");
    assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID});assert.equal(mutations(ui).at(-1).path,"connections/delete");
  },fixture({connections:[connection({state:"deleting",message:"Native creation is now identified. Delete again to finish the requested removal"})]}));
  await test("an interrupted creation is deletable before its native ID exists",async ui=>{
    assert.equal(ui.button("Delete",1).disabled,false);await ui.click("Delete",1);
    ui.api.state.connections[0].network_id="late-native-id";await ui.poll();
    assert.equal(ui.button("Delete connection").disabled,false,"native provisioning does not replace the saved identity");
    await ui.click("Delete connection");assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID});
  },fixture({connections:[connection({state:"creating",network_id:""})]}));
  await test("a stale tab carries the old identity so the backend rejects slot reuse",async ui=>{
    ui.api.state.connections[0].connection_id="2".repeat(32);
    await ui.click("Connect",1);assert.deepEqual(mutations(ui).at(-1).body,{slot:1,connection_id:CONNECTION_ID,enabled:true});
    assert.equal(ui.api.state.connections[0].enabled,false);assert.match(ui.text(),/connection changed/);
  },fixture({connections:[connection()]}));
  await test("API compatibility and capability checks also protect queued handlers",async ui=>{
    await fill(ui);
    for(const patch of [{version:"0.1.0-alpha.4"},{mode:"client-test"},{activation_supported:false},{network_api_available:false}]){
      const previous=copy(ui.api.state);Object.assign(ui.api.state,patch);await ui.poll();assert.equal(ui.button("Create connection").disabled,true);
      await ui.button("Create connection").invoke();await ui.settle();assert.equal(mutations(ui).length,0);
      ui.api.state=previous;await ui.poll();assert.equal(ui.button("Create connection").disabled,false);
    }
  });
  await test("a failed refresh hides stale health and blocks writes until recovery",async ui=>{
    ui.api.failures.set("state","Session unavailable");await ui.poll();
    assert.match(ui.card(1),/Unavailable/);assert.doesNotMatch(ui.card(1),/198\.51\.100\.7/);assert.equal(ui.button("Stop",1).disabled,true);
    await ui.button("Stop",1).invoke();await ui.settle();assert.equal(mutations(ui).length,0);
    ui.api.failures.delete("state");await ui.poll();assert.match(ui.card(1),/Online/);assert.equal(ui.button("Stop",1).disabled,false);
  },fixture({connections:[connection({enabled:true,state:"online",public_ip:"198.51.100.7",latency_ms:23})]}));
  await test("subscription imports use the existing API and never display their URL",async ui=>{
    await ui.click("Subscriptions");await ui.change("Subscription name","private");await ui.change("HTTPS subscription URL","https://provider.example/private-token");
    await ui.click("Add subscription");assert.deepEqual(ui.api.calls.find(call=>call.path==="subscription/add").body,{alias:"private",name:"private",url:"https://provider.example/private-token"});
    assert.equal(ui.field("HTTPS subscription URL").value,"");assert.doesNotMatch(ui.text(),/private-token/);
    await ui.click("Refresh servers");assert.equal(ui.api.calls.at(-2).path,"subscription/refresh");
    ui.api.failures.set("subscription/add","Failed https://provider.example/another-secret");
    await ui.change("Subscription name","failed");await ui.change("HTTPS subscription URL","https://provider.example/another-secret");await ui.click("Add subscription");
    assert.match(ui.text(),/address hidden/);assert.doesNotMatch(ui.text(),/another-secret/);
  });
  await test("late endpoint results cannot replace a different subscription",async ui=>{
    await ui.click("Add connection");const held=ui.api.holdNext("endpoints");await ui.change("Subscription","demo");
    await ui.change("Subscription","backup");held.release();await ui.settle();
    assert.equal(held.signal.aborted,true);assert.deepEqual(ui.field("Server").options,["","backup-server"]);
    assert.equal(ui.field("Server").value,"");
  });
  await test("polling never overlaps and request timeouts recover",async ui=>{
    const held=ui.api.holdNext("state");await ui.poll();const before=ui.api.calls.filter(call=>call.path==="state").length;
    await ui.poll();await ui.poll();assert.equal(ui.api.calls.filter(call=>call.path==="state").length,before);
    ui.clock.expire(10000);await ui.settle();assert.equal(held.signal.aborted,true);assert.match(ui.text(),/Unable to refresh/);
    held.release();await ui.poll();assert.equal(ui.button("Add connection").disabled,false);
  });
  await test("mutation cancels a stale read and teardown aborts outstanding work",async ui=>{
    const held=ui.api.holdNext("state");await ui.poll();await ui.click("Connect",1);
    assert.equal(held.signal.aborted,true);held.release();await ui.settle();assert.match(ui.card(1),/Connecting/);
    const last=ui.api.holdNext("state");await ui.poll();await ui.unmount();assert.equal(last.signal.aborted,true);assert.equal(ui.clock.intervals.size,0);
    const before=ui.api.calls.length;ui.clock.tick();last.release();await ui.settle();assert.equal(ui.api.calls.length,before);
    if(ui.restore){await ui.restore();assert.equal(ui.clock.intervals.size,1);await ui.restore();assert.equal(ui.clock.intervals.size,1)}
  },fixture({connections:[connection()]}));
  await test("policy links accept only backend-supplied same-origin paths",async ui=>{
    await ui.click("Policies");assert.equal(ui.policyLink(),null);
    for(const url of ["https://elsewhere.example/settings","//elsewhere.example/settings","/\\elsewhere.example/settings"]){ui.api.state.policy_editor_url=url;await ui.poll();assert.equal(ui.policyLink(),null)}
    ui.api.state.policy_editor_url="/network/test/settings/policies";await ui.poll();assert.equal(ui.policyLink(),"/network/test/settings/policies");
  });
  const policyFixture=(patch={})=>fixture({connections:[connection({enabled:true,state:"online"})],policy_routes:[
    policyRoute({_id:"guest",description:"Guest devices",network_id:"wan-1",custom_condition:{keep:["original",7]}}),
    policyRoute({_id:"office",description:"Office devices",network_id:"native-1",enabled:false,kill_switch_enabled:false}),
    policyRoute({_id:"protected",description:"Protected rule",network_id:"wan-1",attr_no_edit:true}),
  ],policy_networks:[
    {_id:"wan-1",name:"WAN",purpose:"wan",enabled:true},
    {_id:"native-1",name:"Home VPN",purpose:"vpn-client",enabled:true,wireguard_client_configuration_file:"PRIVATE_CONFIG_MUST_NOT_BE_RENDERED"},
    {_id:"foreign-vpn",name:"Other VPN",purpose:"vpn-client",enabled:true},
    {_id:"disabled-vpn",name:"Disabled VPN",purpose:"vpn-client",enabled:false},
  ],...patch});
  const policyWrites=ui=>ui.api.calls.filter(call=>call.method==="PUT");
  const savedJournal=ui=>JSON.parse(ui.storage.getItem("hiddify-unifi:pbr:v1:default")||"null");
  async function reviewGuest(ui,target="native-1"){
    await ui.click("Policies");await ui.check("Select Guest devices",true);await ui.change("Destination VPN",target);await ui.click("Review changes");
  }
  await test("native policy inventory supports filters and explicit hidden selection",async ui=>{
    await ui.click("Policies");assert.match(ui.policyRow("guest"),/Guest devices WAN Enabled On/);assert.match(ui.policyRow("protected"),/Read-only: Protected/);
    assert.equal(ui.field("Destination VPN").value,"");assert.deepEqual(ui.field("Destination VPN").options,["","native-1","foreign-vpn"]);
    assert.equal(ui.field("Select Protected rule").disabled,true);await ui.check("Select Guest devices",true);
    await ui.change("Search","Office");assert.equal(ui.policyRow("guest"),null);assert.match(ui.text(),/1 selected · 1 hidden by filters/);
    await ui.check("Select visible policies",true);assert.match(ui.text(),/2 selected · 1 hidden by filters/);
    await ui.change("Search","");assert.equal(ui.field("Select Guest devices").checked,true);assert.equal(ui.field("Select Office devices").checked,true);
    await ui.change("Current interface","wan-1");assert.equal(ui.policyRow("office"),null);
    await ui.poll();assert.equal(ui.field("Current interface").value,"wan-1");assert.match(ui.text(),/2 selected · 1 hidden by filters/);
    assert.equal(policyWrites(ui).length,0);assert.doesNotMatch(ui.text(),/PRIVATE_CONFIG_MUST_NOT_BE_RENDERED/);
  },policyFixture());
  await test("a connection with zero policy assignments keeps its filter visible",async ui=>{
    await ui.click("Policies (0)",1);assert.equal(ui.field("Current interface").value,"native-1");assert.ok(ui.field("Current interface").options.includes("native-1"));
    assert.equal(ui.policyRow("guest"),null);assert.match(ui.text(),/No matching policies/);
    await ui.change("Current interface","");assert.match(ui.policyRow("guest"),/Guest devices/);
  },policyFixture({policy_routes:[policyRoute({_id:"guest",description:"Guest devices",network_id:"wan-1"})]}));
  await test("reassignment requires review and applies only the confirmed native field",async ui=>{
    const before=copy(ui.api.routes.find(route=>route._id==="guest"));
    await ui.click("Policies");await ui.check("Select Guest devices",true);assert.equal(ui.button("Review changes").disabled,true);
    await ui.button("Review changes").invoke();await ui.settle();assert.equal(policyWrites(ui).length,0);assert.equal(ui.button("Apply changes"),null);
    await ui.change("Destination VPN","native-1");await ui.click("Review changes");
    assert.match(ui.reviewText(),/Guest devices Interface WAN Home VPN/);assert.equal(policyWrites(ui).length,0);assert.equal(ui.storage.values.size,0);
    assert.equal(ui.field("Action").disabled,true);assert.equal(ui.field("Destination VPN").disabled,true);assert.equal(ui.button("Refresh policies").disabled,true);
    const staleApply=ui.button("Apply changes");await ui.click("Cancel review");await staleApply.invoke();await ui.settle();assert.equal(policyWrites(ui).length,0);
    await ui.click("Review changes");await ui.click("Apply changes");
    assert.deepEqual(policyWrites(ui).map(call=>({site:call.site,body:call.body})),[{site:"default",body:{...before,network_id:"native-1"}}]);
    assert.match(ui.text(),/All selected changes applied and verified/);assert.equal(savedJournal(ui),null);assert.equal(ui.field("Destination VPN").value,"");assert.match(ui.text(),/0 selected/);
    assert.equal(mutations(ui).length,0,"policy writes never enable or recreate a VPN connection");
  },policyFixture());
  await test("enabled state and Kill Switch review show accurate before and after values",async ui=>{
    await ui.click("Policies");
    for(const [operation,field,from,to,key,value] of [["disable","Status","Enabled","Disabled","enabled",false],["enable","Status","Disabled","Enabled","enabled",true],["kill-off","Kill Switch","On","Off","kill_switch_enabled",false],["kill-on","Kill Switch","Off","On","kill_switch_enabled",true]]){
      const before=copy(ui.api.routes.find(route=>route._id==="guest"));
      await ui.change("Action",operation);await ui.check("Select Guest devices",true);await ui.click("Review changes");
      assert.ok(ui.reviewText().includes("Guest devices "+field+" "+from+" "+to));
      await ui.click("Apply changes");assert.deepEqual(policyWrites(ui).at(-1).body,{...before,[key]:value});assert.equal(savedJournal(ui),null);
    }
  },policyFixture());
  await test("unchanged policies show feedback without creating an apply confirmation",async ui=>{
    await reviewGuest(ui);await ui.click("Apply changes");await ui.check("Select Guest devices",true);await ui.change("Destination VPN","native-1");await ui.click("Review changes");
    assert.match(ui.text(),/All selected policies already use the selected VPN/);assert.equal(ui.button("Apply changes"),null);assert.equal(policyWrites(ui).length,1);assert.equal(savedJournal(ui),null);
  },policyFixture());
  await test("externally changed rules and disappearing destinations stop before writing",async ui=>{
    await reviewGuest(ui);ui.api.routes.find(route=>route._id==="guest").description="Changed in UniFi";
    await ui.click("Apply changes");assert.equal(policyWrites(ui).length,0);assert.match(ui.text(),/Policies changed since review/);assert.match(ui.policyRow("guest"),/Changed in UniFi/);assert.equal(savedJournal(ui),null);
    await ui.click("Review changes");ui.api.networks.find(network=>network._id==="native-1").enabled=false;
    await ui.click("Apply changes");assert.equal(policyWrites(ui).length,0);assert.match(ui.text(),/destination VPN is no longer enabled or available/);assert.equal(savedJournal(ui),null);
  },policyFixture());
  await test("an interrupted batch is restored only after an explicit confirmation",async ui=>{
    const originals=copy(ui.api.routes);await ui.click("Policies");await ui.check("Select Guest devices",true);await ui.check("Select Office devices",true);await ui.change("Destination VPN","foreign-vpn");await ui.click("Review changes");
    ui.api.nativeWriteFailures.set("office","before");await ui.click("Apply changes");
    assert.match(ui.text(),/UniFi API HTTP 503/);assert.match(ui.text(),/Guest devices — applied/);assert.match(ui.text(),/Office devices — unverified/);
    assert.equal(savedJournal(ui).entries.length,2);assert.equal(ui.button("Review changes").disabled,true);assert.doesNotMatch(JSON.stringify(savedJournal(ui)),/PRIVATE_CONFIG_MUST_NOT_BE_RENDERED/);
    const count=policyWrites(ui).length;await ui.click("Restore previous settings");assert.equal(policyWrites(ui).length,count);await ui.click("Cancel");assert.ok(savedJournal(ui));
    ui.api.nativeWriteFailures.clear();await ui.click("Restore previous settings");await ui.click("Confirm restore");
    assert.deepEqual(ui.api.routes,originals);assert.equal(savedJournal(ui),null);assert.match(ui.text(),/Previous policy settings restored and verified/);
  },policyFixture());
  await test("corrupt rollback information requires explicit local discard",async ui=>{
    ui.storage.setItem("hiddify-unifi:pbr:v1:default","{broken");await ui.click("Policies");
    assert.match(ui.text(),/Stored rollback information is invalid/);assert.equal(ui.button("Restore previous settings").disabled,true);assert.equal(ui.button("Review changes").disabled,true);
    await ui.click("Discard journal");assert.equal(ui.storage.getItem("hiddify-unifi:pbr:v1:default"),"{broken");await ui.click("Cancel");
    await ui.click("Discard journal");await ui.click("Confirm discard");assert.equal(ui.storage.getItem("hiddify-unifi:pbr:v1:default"),null);assert.equal(policyWrites(ui).length,0);assert.match(ui.text(),/No policies were changed/);
  },policyFixture());
  await test("site changes invalidate restoration and preserve the original journal",async ui=>{
    await reviewGuest(ui);ui.api.nativeWriteFailures.set("guest","after");await ui.click("Apply changes");assert.ok(savedJournal(ui));
    await ui.click("Restore previous settings");const queued=ui.button("Confirm restore"),before=ui.storage.getItem("hiddify-unifi:pbr:v1:default"),writes=policyWrites(ui).length;
    if(ui.kind==="native")ui.location.pathname="/proxy/network/other/settings/vpn/hiddify";else ui.api.state.site="other";
    await ui.poll();await queued.invoke();await ui.settle();assert.equal(policyWrites(ui).length,writes);assert.equal(ui.storage.getItem("hiddify-unifi:pbr:v1:default"),before);
    if(ui.kind==="native"){assert.match(ui.text(),/UniFi site managed by this installation/);assert.ok(ui.api.calls.filter(call=>call.site).every(call=>call.site==="default"))}
  },policyFixture());
  await test("a version mismatch and absent CSRF token cannot bypass policy confirmation",async ui=>{
    await reviewGuest(ui);const queued=ui.button("Apply changes");ui.api.state.version="older";await ui.poll();await queued.invoke();await ui.settle();assert.equal(policyWrites(ui).length,0);assert.match(ui.text(),/completing the application update/);
    ui.api.state.version=fixture().version;await ui.poll();await ui.click("Connections");ui.api.nativeToken="";ui.api.panelToken="";
    await ui.click("Policies");await ui.click("Review changes");await ui.click("Apply changes");
    assert.equal(policyWrites(ui).length,0);assert.equal(savedJournal(ui),null);assert.match(ui.text(),/No UniFi CSRF token is available/);
  },policyFixture());
  await test("unmount aborts a pending native write and retains recovery information",async ui=>{
    await reviewGuest(ui);const pending=ui.api.holdNext("policies/routes/guest"),applying=ui.button("Apply changes").invoke();await ui.settle();assert.ok(pending.signal);assert.ok(savedJournal(ui));
    await ui.unmount();await applying;assert.equal(pending.signal.aborted,true);assert.ok(savedJournal(ui));assert.equal(ui.clock.intervals.size,0);
    const requests=ui.api.calls.length;pending.release();await ui.settle();assert.equal(ui.api.calls.length,requests);assert.equal(ui.clock.timeouts.size,0);
  },policyFixture());
  await test("browser storage access failure is recoverable and safe to dispose",async ui=>{
    ui.storageUnavailable(true);await ui.click("Policies");assert.match(ui.text(),/Browser rollback storage is unavailable/);assert.equal(policyWrites(ui).length,0);
    await ui.click("Refresh policies");assert.match(ui.text(),/Browser rollback storage is unavailable/);
    ui.storageUnavailable(false);await ui.click("Refresh policies");assert.match(ui.policyRow("guest"),/Guest devices/);assert.doesNotMatch(ui.text(),/Browser rollback storage is unavailable/);
    await ui.click("Connections");ui.storageUnavailable(true);await ui.click("Policies");await ui.unmount();assert.equal(ui.clock.intervals.size,0);
  },policyFixture());
  await test("policy read timeouts recover without overlapping requests",async ui=>{
    const pending=ui.api.holdNext("policies/routes");await ui.click("Policies");assert.ok(pending.signal);const count=ui.api.calls.filter(call=>call.path==="policies/routes").length;
    await ui.poll();await ui.poll();assert.equal(ui.api.calls.filter(call=>call.path==="policies/routes").length,count);
    ui.clock.expire(15000);await ui.settle();assert.equal(pending.signal.aborted,true);assert.match(ui.text(),/cancelled or timed out/);assert.equal(ui.button("Review changes").disabled,true);
    pending.release();await ui.click("Refresh policies");assert.match(ui.policyRow("guest"),/Guest devices/);assert.equal(ui.clock.intervals.size,1);
  },policyFixture());
  await test("beta navigation removes global Refresh and exposes actual monitoring settings",async ui=>{
    assert.equal(ui.button("Refresh"),null);assert.doesNotMatch(ui.text(),/Beta/);await ui.click("Settings");assert.equal(ui.activeTab(),"settings");assert.match(ui.text(),/Release/);assert.doesNotMatch(ui.text(),/Beta/);assert.match(ui.text(),/0\.3\.5/);assert.match(ui.text(),/test-core/);
    assert.equal(ui.field("Health check URL").value,"https://1.1.1.1/cdn-cgi/trace");assert.equal(String(ui.field("Check interval (seconds)").value),"10");
    await ui.change("Check interval (seconds)","20");await ui.change("Timeout (seconds)","25");await ui.click("Save settings");
    assert.match(ui.text(),/timeout must not exceed/);assert.equal(ui.api.calls.filter(call=>call.path==="settings/update").length,0);
    await ui.change("Timeout (seconds)","7");await ui.poll();assert.equal(String(ui.field("Check interval (seconds)").value),"20");
    await ui.click("Save settings");const write=ui.api.calls.find(call=>call.path==="settings/update");assert.equal(write.body.revision,"settings-1");assert.equal(write.body.settings.health_interval,20);assert.equal(write.body.settings.health_timeout,7);assert.equal(write.body.settings.candidate_concurrency,2);
    assert.match(ui.text(),/Monitoring settings saved/);await ui.click("Settings");assert.equal(ui.activeTab(),"connections");
  });
  await test("settings revision conflicts preserve a draft until explicit reload",async ui=>{
    await ui.click("Settings");await ui.change("Failures before switching","4");ui.api.settings.revision="changed-elsewhere";await ui.poll();
    await ui.click("Save settings");assert.match(ui.text(),/Settings changed/);assert.equal(String(ui.field("Failures before switching").value),"4");assert.equal(ui.api.settings.settings.failure_threshold,3);
    await ui.click("Reload settings");assert.equal(String(ui.field("Failures before switching").value),"3");
  });
  await test("server names autofill only until the connection name is edited",async ui=>{
    await ui.click("Add connection");await ui.change("Subscription","demo");assert.equal(ui.field("Server").value,"");assert.equal(ui.field("Connection name").value,"");
    await ui.change("Server","ws");assert.equal(ui.field("Connection name").value,"West WS");await ui.change("Server","xhttp");assert.equal(ui.field("Connection name").value,"East XHTTP");
    await ui.change("Connection name","My custom name");await ui.change("Server","ws");assert.equal(ui.field("Connection name").value,"My custom name");
    await ui.click("Create connection");assert.equal(mutations(ui).at(-1).body.name,"My custom name");
  });
  await test("autofill preserves an emoji at the 64-character boundary through submission",async ui=>{
    const expected="A".repeat(63)+"🚀";ui.api.servers.demo[0].name=expected+" trailing text";
    await ui.click("Add connection");await ui.change("Subscription","demo");await ui.change("Server","ws");
    assert.equal(ui.field("Connection name").value,expected);assert.equal(Array.from(ui.field("Connection name").value).length,64);
    await ui.click("Create connection");const submitted=mutations(ui).at(-1).body.name;
    assert.equal(submitted,expected);assert.equal(Buffer.from(submitted,"utf8").toString("utf8"),submitted,"submitted Unicode must survive UTF-8 encoding");
  });
  await test("automatic selection requires a name and a real compatible pool",async ui=>{
    ui.api.servers.demo.push({id:"unsupported",name:"Unsupported endpoint",protocol:"other",compatible:false,reason:"Unsupported protocol"});
    await ui.click("Add connection");await ui.change("Subscription","demo");await ui.change("Server selection","automatic");assert.equal(ui.button("Create connection").disabled,true);
    await ui.change("Connection name","Automatic home");assert.equal(ui.field("Use Unsupported endpoint").disabled,true);
    await ui.check("Use all compatible servers",false);await ui.check("Use West WS",false);assert.equal(ui.field("Use East XHTTP").checked,true);
    await ui.click("Create connection");const {request_id,...payload}=mutations(ui).at(-1).body;assert.match(request_id,/^[a-f0-9]{32}$/);assert.deepEqual(payload,{name:"Automatic home",alias:"demo",endpoint_id:"",enabled:true,selection_mode:"automatic",candidate_ids:["xhttp"]});assert.equal(ui.api.state.connections.length,0);assert.match(ui.text(),/Waiting to select a server/);
  });
  await test("disabled automatic connections need an explicit staging server",async ui=>{
    await ui.click("Add connection");await ui.change("Subscription","demo");await ui.change("Server selection","automatic");await ui.check("Enable connection",false);
    assert.equal(ui.field("Initial server").value,"");assert.equal(ui.button("Create connection").disabled,true);await ui.change("Initial server","ws");assert.equal(ui.field("Connection name").value,"West WS");
    await ui.click("Create connection");assert.equal(mutations(ui).at(-1).body.endpoint_id,"ws");assert.equal(mutations(ui).at(-1).body.enabled,false);assert.equal(mutations(ui).at(-1).body.selection_mode,"automatic");
  });
  await test("a delayed automatic enqueue keeps navigation, settings and state/history reads active",async ui=>{
    await ui.click("Edit",1);await ui.change("Server selection","automatic");await ui.check("Enable connection",true);
    const held=ui.api.holdNext("connections/update"),saving=ui.button("Save changes").invoke();await ui.settle();
    assert.equal(ui.button("Save changes").disabled,true);assert.equal(ui.button("Edit",2).disabled,false);assert.equal(ui.button("Delete",2).disabled,false);
    const before=ui.api.calls.filter(call=>call.path==="state").length;
    await ui.click("Events");await ui.poll();assert.equal(ui.activeTab(),"events");assert.ok(ui.api.calls.some(call=>call.path==="events/list"));
    await ui.click("Settings");assert.equal(ui.field("Health check URL").value,"https://1.1.1.1/cdn-cgi/trace");await ui.poll();
    await ui.click("Connections");await ui.click("1 h");assert.equal(ui.api.calls.filter(call=>call.path==="history").at(-1).body.hours,1);
    assert.ok(ui.api.calls.filter(call=>call.path==="state").length>before);assert.equal(held.signal.aborted,false,"navigation must not abort enqueue");
    held.release();await saving;await ui.settle();assert.equal(ui.button("Save changes"),null);
    assert.match(ui.card(1),/Waiting to select a server/);assert.equal(ui.button("Edit",1).disabled,true);assert.equal(ui.button("Delete",1).disabled,true);assert.equal(ui.button("Stop",1).disabled,false);
    Object.assign(ui.api.state.connection_operation,{state:"running",phase:"selecting",tested:1,healthy:1});await ui.poll();assert.match(ui.card(1),/1 of 2 servers checked · 1 healthy/);
    await ui.click("Connect",2);assert.equal(ui.api.state.connections[1].enabled,true);assert.equal(ui.api.state.connections[0].network_id,"native-1");
  },fixture({connections:[connection(),connection({slot:2,connection_id:"2".repeat(32),name:"Other VPN",network_id:"native-2"})]}));
  await test("accepted automatic creation shows a cancellable job without claiming a native connection",async ui=>{
    await ui.click("Add connection");await ui.change("Connection name","Automatic home");await ui.change("Subscription","demo");await ui.change("Server selection","automatic");await ui.click("Create connection");
    const request=mutations(ui).at(-1).body;assert.match(request.request_id,/^[a-f0-9]{32}$/);assert.equal(ui.api.state.connections.length,0);assert.equal(ui.button("Create connection"),null);
    assert.match(ui.text(),/Automatic home.*Waiting to select a server/);assert.equal(ui.button("Cancel selection").disabled,false);
    ui.api.completeSelection();await ui.poll();assert.match(ui.card(1),/Connecting/);assert.match(ui.card(1),/Server selection completed/);assert.doesNotMatch(ui.card(1),/Online/);
    assert.equal(ui.button("Cancel selection"),null);assert.equal(ui.api.calls.filter(call=>call.path==="connections/create").length,1);
  });
  await test("restored selection is cancelled by exact job identity while reads remain live",async ui=>{
    assert.match(ui.card(1),/1 of 2 servers checked/);const held=ui.api.holdNext("connections/operation/cancel"),cancelling=ui.button("Cancel selection").invoke();await ui.settle();
    await ui.click("Events");await ui.poll();assert.equal(ui.activeTab(),"events");held.release();await cancelling;await ui.settle();await ui.click("Connections");
    assert.deepEqual(ui.api.calls.find(call=>call.path==="connections/operation/cancel").body,{job_id:"c".repeat(32)});assert.match(ui.card(1),/Cancelling server selection/);
    ui.api.completeSelection("cancelled");await ui.poll();assert.match(ui.card(1),/Server selection cancelled/);assert.equal(ui.api.state.connections[0].enabled,false);assert.equal(ui.button("Edit",1).disabled,false);
  },fixture({connections:[connection()],connection_operation:operationJob({state:"running",phase:"selecting",tested:1})}));
  await test("Stop cancels a pending selection for a stopped profile and applying prevents conflicts",async ui=>{
    const saved=ui.api.state.connections[0];assert.equal(saved.enabled,false);await ui.click("Stop",1);
    assert.deepEqual(ui.api.calls.find(call=>call.path==="connections/enable").body,{slot:1,connection_id:CONNECTION_ID,enabled:false});assert.equal(saved.enabled,false);assert.equal(ui.api.state.connection_operation.state,"cancelling");
    ui.api.completeSelection("cancelled");await ui.poll();
    ui.api.state.connection_operation=operationJob({job_id:"e".repeat(32),state:"running",phase:"applying",cancellable:false});await ui.poll();
    assert.equal(ui.button("Stop",1).disabled,true);assert.equal(ui.button("Edit",1).disabled,true);assert.equal(ui.button("Delete",1).disabled,true);assert.equal(ui.button("Cancel selection"),null);
    await ui.button("Stop",1).invoke();assert.equal(ui.api.calls.filter(call=>call.path==="connections/enable").length,1);await ui.click("Settings");assert.equal(ui.activeTab(),"settings");
  },fixture({connections:[connection()],connection_operation:operationJob({state:"running",phase:"selecting"})}));
  await test("uncertain enqueue is observed without an automatic retry or stale editor closure",async ui=>{
    await ui.click("Edit",1);await ui.change("Server selection","automatic");await ui.check("Enable connection",true);
    const held=ui.api.holdNext("connections/update"),saving=ui.button("Save changes").invoke();await ui.settle();
    const sent=ui.api.calls.find(call=>call.path==="connections/update").body;
    ui.api.state.connection_operation=operationJob({request_id:sent.request_id,state:"running",phase:"selecting"});
    await ui.click("Edit",2);await ui.change("Connection name","Unsubmitted other draft");
    ui.clock.expire(30000);await saving;await ui.settle();assert.equal(held.signal.aborted,true);assert.equal(ui.api.calls.filter(call=>call.path==="connections/update").length,1);
    assert.equal(ui.field("Connection name").value,"Unsubmitted other draft");assert.match(ui.card(1),/Selecting a server/);
  },fixture({connections:[connection(),connection({slot:2,connection_id:"2".repeat(32),name:"Other VPN",network_id:"native-2"})]}));
  await test("leaving a durable selection running does not cancel it and storage failures are explicit",async ui=>{
    assert.match(ui.card(1),/Selecting a server/);await ui.unmount();assert.equal(ui.api.calls.filter(call=>call.path==="connections/operation/cancel").length,0);
  },fixture({connections:[connection()],connection_operation:operationJob({state:"running",phase:"selecting"})}));
  await test("connection-operation storage errors are displayed without an invented job",async ui=>{
    assert.match(ui.text(),/Saved connection operation could not be verified/);assert.equal(ui.button("Cancel selection"),null);assert.doesNotMatch(ui.text(),/Waiting to select a server/);
  },fixture({connection_operation_error:"Saved connection operation could not be verified"}));
  await test("subscription edits retain blank URLs and deletion checks revision and usage",async ui=>{
    await ui.click("Subscriptions");await ui.click("Edit subscription",{subscription:"demo"});assert.equal(ui.field("Replacement subscription URL").value,"");await ui.change("Display name","Family servers");await ui.click("Save subscription");
    assert.deepEqual(ui.api.calls.find(call=>call.path==="subscription/update").body,{alias:"demo",name:"Family servers",url:"",revision:"demo-1"});assert.match(ui.text(),/Family servers/);
    await ui.click("Delete subscription",{subscription:"backup"});assert.equal(ui.api.calls.filter(call=>call.path==="subscription/delete").length,0);
    ui.api.state.subscriptions.find(item=>item.alias==="backup").used_by=[{connection_id:CONNECTION_ID,name:"Home VPN"}];await ui.poll();assert.equal(ui.button("Delete subscription",{dialog:"Delete subscription"}).disabled,true);
    await ui.click("Cancel deletion");ui.api.state.subscriptions.find(item=>item.alias==="backup").used_by=[];await ui.poll();await ui.click("Delete subscription",{subscription:"backup"});await ui.click("Delete subscription",{dialog:"Delete subscription"});
    assert.deepEqual(ui.api.calls.find(call=>call.path==="subscription/delete").body,{alias:"backup",revision:"backup-1"});assert.equal(ui.api.state.subscriptions.some(item=>item.alias==="backup"),false);
  });
  await test("Events uses recorded messages in newest-first order",async ui=>{
    ui.api.events=[{id:"old",timestamp:1000,name:"Home VPN",kind:"offline",message:"Older health failure"},{id:"new",timestamp:2000,name:"Home VPN",kind:"failover",message:"Newer server switch"}];
    await ui.click("Events");assert.ok(ui.text().indexOf("Newer server switch")<ui.text().indexOf("Older health failure"));
    ui.api.events.push({id:"newest",timestamp:3000,name:"Home VPN",kind:"online",message:"Connection verified online"});await ui.poll();assert.match(ui.text(),/Connection verified online/);
  });
  await test("Health Check renders only recorded states and explicit no-data gaps",async ui=>{
    ui.api.history={start:1000,end:4600,updated:4600,connections:[{connection_id:CONNECTION_ID,name:"Home VPN",observed_seconds:2000,availability:75,segments:[{start:1000,end:1600,state:"online"},{start:1600,end:2200,state:"failover"},{start:2200,end:2800,state:"offline"},{start:2800,end:3400,state:"disabled"},{start:4000,end:4600,state:"online"}]}]};
    await ui.poll();assert.deepEqual(ui.historyStates(),["online","failover","offline","disabled","unknown","online"]);assert.match(ui.text(),/75\.0%/);
    await ui.click("1 h");assert.equal(ui.api.calls.filter(call=>call.path==="history").at(-1).body.hours,1);
    ui.api.history={start:1000,end:4600,updated:4600,connections:[]};await ui.poll();assert.deepEqual(ui.historyStates(),["unknown"]);assert.doesNotMatch(ui.text(),/100\.0%|75\.0%/);
  },fixture({connections:[connection()]}));
  const latencyHistory=points=>({start:1000,end:1300,updated:1300,connections:[{connection_id:CONNECTION_ID,slot:1,name:"Home VPN",segments:[],availability:null,observed_seconds:0,latency:{start:1000,end:1300,gap_seconds:30,points}}]});
  await test("latency charts use saved checks and never turn state polls into new measurements",async ui=>{
    assert.equal(ui.latencyChart(1).points.length,0);assert.match(ui.latencyChart(1).text,/No latency measurements yet/);assert.match(ui.card(1),/77 ms/);
    ui.api.history=latencyHistory([{timestamp:1010,latency_ms:40},{timestamp:1020,latency_ms:50}]);await ui.poll();
    assert.deepEqual(ui.latencyChart(1).points.map(point=>[point.timestamp,point.value]),[[1010,40],[1020,50]]);
    ui.api.state.connections[0].latency_ms=99;await ui.poll();assert.equal(ui.latencyChart(1).points.length,2);assert.match(ui.card(1),/99 ms/);
    ui.api.history.connections[0].latency.points.push({timestamp:1030,latency_ms:60});await ui.poll();assert.equal(ui.latencyChart(1).points.length,3);
    await ui.click("1 h");assert.equal(ui.latencyChart(1).points.length,3);assert.match(ui.latencyChart(1).text,/Last 5 minutes/);
  },fixture({connections:[connection({enabled:true,state:"online",latency_ms:77})]}));
  await test("latency charts break at failed checks and missing intervals without adding zero values",async ui=>{
    ui.api.history=latencyHistory([{timestamp:1010,latency_ms:40},{timestamp:1020,latency_ms:50},{timestamp:1030,latency_ms:null},{timestamp:1040,latency_ms:20},{timestamp:1050,latency_ms:25},{timestamp:1120,latency_ms:30},{timestamp:1130,latency_ms:35},{timestamp:1130,latency_ms:999},{timestamp:1500,latency_ms:999}]);await ui.poll();
    const chart=ui.latencyChart(1);assert.deepEqual(chart.points.map(point=>point.value),[40,50,20,25,30,35]);
    assert.equal(chart.lines.length,3);assert.ok(chart.lines.every(line=>line.split(" ").length===2));
    assert.ok(chart.points.every(point=>point.x>=0&&point.x<=600&&point.y>=3&&point.y<=45));
    ui.api.history=latencyHistory([{timestamp:1200,latency_ms:null}]);await ui.poll();assert.equal(ui.latencyChart(1).points.length,0);assert.equal(ui.latencyChart(1).lines.length,0);
  },fixture({connections:[connection()]}));
  await test("one latency measurement stays a point and history follows connection identity across slot reuse",async ui=>{
    ui.api.history=latencyHistory([{timestamp:1010,latency_ms:12}]);await ui.poll();assert.equal(ui.latencyChart(1).points.length,1);assert.equal(ui.latencyChart(1).lines.length,0);
    Object.assign(ui.api.state.connections[0],{enabled:false,state:"disabled",latency_ms:null});await ui.poll();assert.equal(ui.latencyChart(1).points.length,1);
    ui.api.state.connections[0].connection_id="2".repeat(32);await ui.poll();assert.equal(ui.latencyChart(1).points.length,0);assert.match(ui.latencyChart(1).text,/No latency measurements yet/);
  },fixture({connections:[connection({enabled:true,state:"online",latency_ms:12})]}));
  await test("a latency read failure marks retained history stale and the next successful read resumes it",async ui=>{
    ui.api.history=latencyHistory([{timestamp:1010,latency_ms:40},{timestamp:1020,latency_ms:50}]);await ui.poll();
    const points=ui.latencyChart(1).points;ui.api.failures.set("history","History is temporarily unavailable");await ui.poll();
    assert.match(ui.latencyChart(1).text,/Updates unavailable/);assert.deepEqual(ui.latencyChart(1).points,points);
    ui.api.failures.delete("history");ui.api.history.connections[0].latency.points.push({timestamp:1030,latency_ms:60});await ui.poll();
    assert.equal(ui.latencyChart(1).points.length,3);assert.doesNotMatch(ui.latencyChart(1).text,/Updates unavailable/);
  },fixture({connections:[connection()]}));
  await test("Diagnostics runs real jobs, sorts live results and cancels explicitly",async ui=>{
    await ui.click("Diagnostics");assert.equal(ui.button("Test servers").disabled,true);await ui.change("Test subscription","demo");await ui.click("Test servers");
    assert.deepEqual(ui.api.calls.find(call=>call.path==="diagnostics/start").body,{alias:"demo",candidate_ids:[]});assert.equal(ui.button("Test servers").disabled,true);assert.match(ui.text(),/Waiting to test servers/);assert.doesNotMatch(ui.text(),/Starting server checks/);
    for(const result of ui.api.diagnosticJob.results)Object.assign(result,{state:"healthy",healthy:true,success_count:3,sample_count:3,latency_ms:result.id==="ws"?90:20});ui.api.diagnosticJob.state="completed";await ui.poll();
    assert.deepEqual(ui.resultRows().map(row=>row.id),["xhttp","ws"]);assert.match(ui.resultRows()[0].text,/20 ms/);assert.equal(mutations(ui).length,0);
    await ui.click("Test servers");await ui.click("Cancel test");assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/cancel").length,1);assert.equal((ui.text().match(/Cancelling server checks/g)||[]).length,1,"only the current job status should report cancellation");assert.equal(ui.button("Cancel test").disabled,true);
    ui.api.diagnosticJob.state="cancelled";for(const result of ui.api.diagnosticJob.results)result.state="cancelled";await ui.poll();assert.match(ui.text(),/Server checks cancelled/);assert.doesNotMatch(ui.text(),/Starting server checks|Cancelling server checks/);
  });
  await test("Diagnostics resumes a durable job without starting another scan",async ui=>{
    ui.api.diagnosticJob={job_id:"saved-job",alias:"demo",candidate_ids:["ws"],state:"running",results:[{id:"ws",endpoint_id:"ws",name:"West WS",protocol:"vless",state:"checking",healthy:false,sample_count:1,success_count:0,requested_samples:3}],error_code:""};
    await ui.click("Diagnostics");assert.equal(ui.field("Test subscription").value,"demo");assert.match(ui.text(),/Checking/);assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,0);
    assert.equal(ui.field("Test all compatible servers").checked,false);assert.equal(ui.field("Test West WS").checked,true);assert.equal(ui.field("Test East XHTTP").checked,false);
    const pending=ui.api.holdNext("diagnostics/status");await ui.poll();await ui.unmount();assert.equal(pending.signal.aborted,true);assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/cancel").length,0,"leaving the page preserves the durable job");
  });
  await test("Diagnostics preserves the next pool draft while observing the same completed job",async ui=>{
    ui.api.diagnosticJob={job_id:"saved-job",alias:"demo",candidate_ids:["ws"],state:"completed",results:[],error_code:""};
    await ui.click("Diagnostics");assert.equal(ui.field("Test all compatible servers").checked,false);
    await ui.check("Test East XHTTP",true);await ui.poll();assert.equal(ui.field("Test East XHTTP").checked,true,"polling must preserve an edited next pool");
    await ui.change("Test subscription","backup");await ui.poll();assert.equal(ui.field("Test subscription").value,"backup");assert.equal(ui.field("Test Backup server").checked,true);
    assert.equal(ui.button("Test servers").disabled,false);await ui.click("Test servers");
    assert.deepEqual(ui.api.calls.find(call=>call.path==="diagnostics/start").body,{alias:"backup",candidate_ids:[]});
  });
  await test("Diagnostics observes replacement jobs across tabs and cancels the current identity",async ui=>{
    ui.api.diagnosticJob={job_id:"old-job",alias:"demo",candidate_ids:["ws"],state:"running",results:[],error_code:""};
    await ui.click("Diagnostics");
    ui.api.diagnosticJob={job_id:"new-job",alias:"backup",candidate_ids:["backup-server"],state:"running",results:[],error_code:""};
    await ui.poll();assert.equal(ui.field("Test subscription").value,"backup");assert.equal(ui.field("Test all compatible servers").checked,false);assert.equal(ui.field("Test Backup server").checked,true);
    assert.deepEqual(ui.api.calls.filter(call=>call.path==="diagnostics/status").at(-1).body,{});
    await ui.click("Cancel test");assert.deepEqual(ui.api.calls.find(call=>call.path==="diagnostics/cancel").body,{job_id:"new-job"});
    ui.api.diagnosticJob.state="cancelled";await ui.poll();
    ui.api.diagnosticJob={job_id:"newer-job",alias:"demo",candidate_ids:[],state:"queued",results:[],error_code:""};
    await ui.click("Connections");await ui.click("Diagnostics");assert.equal(ui.field("Test subscription").value,"demo");assert.equal(ui.button("Cancel test").disabled,false);
    assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,0);
  });
  await test("failed diagnostic mutations read the latest job without retrying the mutation",async ui=>{
    await ui.click("Diagnostics");await ui.change("Test subscription","demo");
    ui.api.diagnosticJob={job_id:"uncertain-start",alias:"demo",candidate_ids:["ws"],state:"queued",results:[],error_code:""};
    ui.api.failures.set("diagnostics/start","Diagnostic response unavailable");await ui.click("Test servers");
    assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,1);assert.match(ui.text(),/Diagnostic response unavailable/);
    assert.equal(ui.field("Test all compatible servers").checked,false);assert.equal(ui.button("Cancel test").disabled,false);
    ui.api.diagnosticJob={job_id:"newer-running",alias:"backup",candidate_ids:[],state:"running",results:[],error_code:""};
    ui.api.failures.set("diagnostics/cancel","Select the current diagnostic job");await ui.click("Cancel test");
    assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/cancel").length,1);assert.deepEqual(ui.api.calls.find(call=>call.path==="diagnostics/cancel").body,{job_id:"uncertain-start"});
    assert.equal(ui.field("Test subscription").value,"backup");assert.match(ui.text(),/Select the current diagnostic job/);
  });
  await test("Diagnostics refresh reloads the pool revision and preserves an explicit selection without scanning",async ui=>{
    await ui.click("Diagnostics");await ui.change("Test subscription","demo");await ui.check("Test West WS",false);
    const reads=ui.api.calls.filter(call=>call.path==="endpoints").length;
    ui.api.servers.demo=[ui.api.servers.demo[1],{id:"anytls",name:"New AnyTLS",protocol:"anytls",security:"tls",compatible:true}];
    await ui.click("Subscriptions");await ui.click("Refresh servers",{subscription:"demo"});await ui.click("Diagnostics");
    assert.equal(ui.api.calls.filter(call=>call.path==="endpoints").length,reads+1);
    assert.equal(ui.field("Test East XHTTP").checked,true);assert.equal(ui.field("Test New AnyTLS").checked,false);assert.doesNotMatch(ui.text(),/West WS/);
    await ui.poll();assert.equal(ui.api.calls.filter(call=>call.path==="endpoints").length,reads+1,"unchanged revision does not refetch the pool");
    assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,0);
  });
  await test("Diagnostics refresh rejects a delayed endpoint response from the previous revision",async ui=>{
    await ui.click("Diagnostics");const old=ui.api.holdNext("endpoints");await ui.change("Test subscription","demo");assert.equal(ui.button("Test servers").disabled,true);
    ui.api.state.subscriptions[0].revision="demo-2";ui.api.servers.demo=[{id:"ssh",name:"New SSH",protocol:"ssh",compatible:true}];
    await ui.poll();assert.equal(old.signal.aborted,true);assert.equal(ui.field("Test New SSH").checked,true);assert.equal(ui.button("Test servers").disabled,false);
    old.release();await ui.settle();assert.doesNotMatch(ui.text(),/West WS|East XHTTP/);assert.equal(ui.field("Test New SSH").checked,true);
    assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,0);
  });
  await test("Diagnostics revision keeps old results visibly stale until an explicit new test",async ui=>{
    ui.api.diagnosticJob={job_id:"saved-job",alias:"demo",subscription_revision:"demo-1",candidate_ids:[],state:"completed",results:[{id:"ws",endpoint_id:"ws",name:"Old WS result",protocol:"vless",transport:"ws",security:"tls",state:"healthy",healthy:true,latency_ms:42,sample_count:3,success_count:3,requested_samples:3}],error_code:""};
    await ui.click("Diagnostics");const oldResults=ui.resultRows();assert.doesNotMatch(ui.text(),/Subscription changed — run Test servers again/);
    ui.api.servers.demo=[{id:"anytls",name:"New AnyTLS",protocol:"anytls",security:"tls",compatible:true}];
    await ui.click("Subscriptions");await ui.click("Refresh servers",{subscription:"demo"});await ui.click("Diagnostics");await ui.poll();
    assert.match(ui.text(),/Subscription changed — run Test servers again/);assert.deepEqual(ui.resultRows(),oldResults);
    assert.equal(ui.api.diagnosticJob.subscription_revision,"demo-1");assert.equal(ui.api.calls.filter(call=>call.path==="diagnostics/start").length,0);
    await ui.click("Test servers");assert.equal(ui.api.diagnosticJob.subscription_revision,"demo-1r");assert.deepEqual(ui.resultRows().map(row=>row.id),["anytls"]);
    assert.doesNotMatch(ui.text(),/Subscription changed — run Test servers again|saved results need rechecking/);
  });
  await test("Diagnostics revision marks legacy results for rechecking without cancelling an active job",async ui=>{
    ui.api.diagnosticJob={job_id:"legacy-job",alias:"demo",subscription_revision:null,candidate_ids:[],state:"running",results:[{id:"ws",endpoint_id:"ws",name:"West WS",protocol:"vless",state:"checking",sample_count:0,success_count:0,requested_samples:3}],error_code:""};
    await ui.click("Diagnostics");assert.match(ui.text(),/saved results need rechecking — run Test servers again/);assert.equal(ui.button("Cancel test").disabled,false);
    ui.api.state.subscriptions[0].revision="demo-2";await ui.poll();assert.match(ui.text(),/saved results need rechecking/);
    assert.equal(ui.api.diagnosticJob.job_id,"legacy-job");assert.equal(ui.api.diagnosticJob.state,"running");assert.equal(ui.button("Test servers").disabled,true);
    assert.equal(ui.api.calls.filter(call=>["diagnostics/start","diagnostics/cancel"].includes(call.path)).length,0);
  });
  await test("Diagnostics metadata distinguishes protocol, transport and security in pools and results",async ui=>{
    ui.api.servers.demo=[{id:"ws",name:"WebSocket server",protocol:"vless",transport:"ws",security:"tls",compatible:true},{id:"xhttp",name:"XHTTP server",protocol:"vless",transport:"xhttp",security:"tls",compatible:true},{id:"ssh",name:"SSH server",protocol:"ssh",compatible:true},{id:"custom",name:"Custom server",protocol:"futureproxy",compatible:true},{id:"legacy",name:"Legacy server",protocol:"vless",transport:"unknown",security:"unknown",compatible:true},{id:"http",name:"HTTP server",protocol:"http",transport:"default",security:"tls",compatible:true},{id:"socks",name:"SOCKS server",protocol:"socks",transport:"default",security:"none",compatible:true},{id:"mieru",name:"Mieru server",protocol:"mieru",transport:"udp",security:"none",compatible:true}];
    await ui.click("Diagnostics");await ui.change("Test subscription","demo");assert.match(ui.text(),/VLESS · WS · TLS/);assert.match(ui.text(),/VLESS · XHTTP · TLS/);
    await ui.click("Test servers");const rows=ui.resultRows();assert.match(rows.find(row=>row.id==="ws").text,/VLESS · WS · TLS/);assert.match(rows.find(row=>row.id==="xhttp").text,/VLESS · XHTTP · TLS/);
    assert.match(rows.find(row=>row.id==="ssh").text,/SSH server SSH Queued/);assert.match(rows.find(row=>row.id==="custom").text,/futureproxy/);assert.doesNotMatch(rows.map(row=>row.text).join(" "),/undefined|null|·\s*·/);
    assert.match(rows.find(row=>row.id==="legacy").text,/Legacy server VLESS Queued/);assert.match(rows.find(row=>row.id==="http").text,/HTTP server HTTP · TLS Queued/);assert.match(rows.find(row=>row.id==="socks").text,/SOCKS server SOCKS Queued/);assert.match(rows.find(row=>row.id==="mieru").text,/Mieru server Mieru · UDP Queued/);
    assert.doesNotMatch(rows.map(row=>row.text).join(" "),/unknown|default|none/);
  });
  assert.ok(passed>0,"At least one UI behavior check must run");
  console.log(name+" connection, policy and beta behavior: "+passed+" checks passed.");
}
module.exports={assert,copy,settle,fixture,connection,operationJob,policyRoute,memoryStorage,timers,fakeAPI,visibleText,behaviorSuite};
