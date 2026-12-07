"use strict";
// Test-only browser primitives and one behavioral contract for both shipped UIs.
const assert=require("node:assert/strict");
const CONNECTION_ID="1".repeat(32);
const copy=value=>JSON.parse(JSON.stringify(value));
const settle=async()=>{for(let turn=0;turn<8;turn++)await new Promise(resolve=>setImmediate(resolve));};
function connection(patch={}){
  return {slot:1,connection_id:CONNECTION_ID,name:"Home VPN",alias:"demo",endpoint_id:"ws",endpoint_name:"West WS",protocol:"vless",
    network_id:"native-1",enabled:false,state:"disabled",message:"",public_ip:null,latency_ms:null,
    native_verified:true,native_enabled:false,health_checked:false,policies:[],...patch};
}
function fixture(patch={}){
  return {version:"0.1.0-alpha.6-dev.1",mode:"native-connections",activation_supported:true,network_api_available:true,
    subscriptions:[{alias:"demo",count:2},{alias:"backup",count:1}],connections:[],native_ui:{state:"current"},...patch};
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
  const servers={demo:[{id:"ws",name:"West WS",protocol:"vless"},{id:"xhttp",name:"East XHTTP",protocol:"vless"}],backup:[{id:"backup-server",name:"Backup server",protocol:"trojan"}]};
  const api={state,calls,failures,servers,
    holdNext(path){let release;const promise=new Promise(resolve=>{release=resolve});const held={path,promise,release,signal:null};holds.push(held);return held},
    async fetch(url,options={}){
      const path=url.split("/api/")[1],payload=options.body?JSON.parse(options.body):null;
      const call={path,body:payload,method:options.method,signal:options.signal};calls.push(call);
      assert.equal(options.credentials,"same-origin");assert.equal(options.cache,"no-store");assert.ok(options.signal);
      if(payload)assert.equal(options.headers["X-CSRF-Token"],"ui-test-csrf");
      const captured=path==="state"?copy(api.state):null;
      const held=holds.find(item=>item.path===path&&!item.signal);
      if(held){held.signal=options.signal;await new Promise((resolve,reject)=>{
        const abort=()=>{const error=Error("Aborted");error.name="AbortError";reject(error)};
        if(options.signal.aborted)return abort();
        options.signal.addEventListener("abort",abort,{once:true});
        held.promise.then(()=>{options.signal.removeEventListener("abort",abort);resolve()});
      })}
      if(options.signal.aborted){const error=Error("Aborted");error.name="AbortError";throw error}
      if(path.startsWith("connections/")&&path!=="connections/create"){
        const selected=api.state.connections.find(row=>row.slot===payload.slot);
        if(!selected||!payload.connection_id||selected.connection_id!==payload.connection_id)return {ok:false,status:409,headers:{get:()=>"ui-test-csrf"},json:async()=>({error:"The connection changed. Refresh before retrying."})};
      }
      const failure=failures.get(path);let body;
      if(failure)body={error:failure};
      else if(path==="state")body=captured;
      else if(path==="endpoints")body={endpoints:servers[payload.alias]||[]};
      else if(path==="subscription/add"){
        servers[payload.alias]=servers.demo;
        api.state.subscriptions.push({alias:payload.alias,count:2});body={alias:payload.alias,count:2};
      }else if(path==="subscription/refresh")body={alias:payload.alias,count:servers[payload.alias]?.length||0};
      else if(path==="connections/create"){
        const slot=Math.max(0,...api.state.connections.map(row=>row.slot))+1;
        const server=servers[payload.alias].find(row=>row.id===payload.endpoint_id);
        body=connection({...payload,slot,network_id:"native-"+slot,endpoint_name:server.name,protocol:server.protocol,state:payload.enabled?"connecting":"disabled"});
        api.state.connections.push(body);
      }else if(path==="connections/update"||path==="connections/enable"){
        body=api.state.connections.find(row=>row.slot===payload.slot);assert.ok(body,"existing connection");
        Object.assign(body,payload,{state:payload.enabled?"connecting":"disabled"});
        if(payload.endpoint_id){const server=servers[payload.alias].find(row=>row.id===payload.endpoint_id);Object.assign(body,{endpoint_name:server.name,protocol:server.protocol})}
      }else if(path==="connections/delete"){
        body=api.state.connections.find(row=>row.slot===payload.slot);Object.assign(body,{enabled:false,state:"deleting"});
      }else throw Error("Unexpected API operation: "+path);
      return {ok:!failure,status:failure?503:200,headers:{get:()=>"ui-test-csrf"},json:async()=>copy(body)};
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
  let passed=0;
  async function test(label,fn,state){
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
    assert.deepEqual(mutations(ui).map(call=>({path:call.path,body:call.body})),[{path:"connections/create",body:{name:"Travel VPN",alias:"demo",endpoint_id:"xhttp",enabled:true}}]);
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
    await ui.click("Save changes");assert.deepEqual(mutations(ui).at(-1).body,{name:"Draft name",alias:"demo",endpoint_id:"xhttp",enabled:true,slot:1,connection_id:CONNECTION_ID});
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
    await ui.click("Policies (1)",1);assert.match(ui.text(),/Guest devices/);assert.match(ui.text(),/Enabled · Kill Switch on/);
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
    await ui.click("Policies (?)",1);assert.match(ui.text(),/Policy assignments are unavailable/);assert.doesNotMatch(ui.text(),/No policies assigned/);
    await ui.click("Connections");await ui.click("Delete",1);assert.equal(ui.button("Delete connection").disabled,true);
    await ui.button("Delete connection").invoke();await ui.settle();assert.equal(mutations(ui).length,0);
    ui.api.state.connections[0].policies_available=true;await ui.poll();assert.equal(ui.button("Delete connection").disabled,false);
  },fixture({connections:[connection({policies_available:false})]}));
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
    await ui.click("Add subscription");assert.deepEqual(ui.api.calls.find(call=>call.path==="subscription/add").body,{alias:"private",url:"https://provider.example/private-token"});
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
  console.log(name+" managed connection behavior: "+passed+" checks passed.");
}
module.exports={assert,copy,settle,fixture,connection,timers,fakeAPI,visibleText,behaviorSuite};
