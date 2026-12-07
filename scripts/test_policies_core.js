"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const {webcrypto}=require("node:crypto");
const source=fs.readFileSync("web/policies-core.js","utf8");
const load=extra=>vm.runInNewContext(source+"\nHiddifyPolicies;",{
 crypto:webcrypto,AbortController,URL,setTimeout,clearTimeout,...extra,
});
const core=load(),plain=value=>JSON.parse(JSON.stringify(value));
const routeId="route_1",sourceId="b".repeat(24),targetId="550e8400-e29b-41d4-a716-446655440000";
const route={_id:routeId,description:"Streaming",network_id:sourceId,enabled:true,kill_switch_enabled:true,
 matching_target:"DOMAIN",target_devices:[{type:"ALL_CLIENTS"}],domains:[{domain:"example.org"}],
 next_hop:"",vendor_nested:{flag:true,order:[2,1]}};
const vpn={_id:targetId,name:"Hiddify",purpose:"vpn-client",enabled:true};
const draft=(routes=[route],operation="assign",target=targetId)=>core.preview({
 site:"default",routes,networks:[vpn],selected:routes.map(value=>value._id),operation,target,
});
class Storage{
 constructor(){this.items=new Map()}
 getItem(key){return this.items.get(key)??null}
 setItem(key,value){this.items.set(key,String(value))}
 removeItem(key){this.items.delete(key)}
}
function response(value,token="native-csrf",status=200){
 return {ok:status>=200&&status<300,status,headers:{get:key=>key==="X-CSRF-Token"?token:null},
  text:async()=>value===undefined?"":JSON.stringify(value)};
}
function fixture(options={}){
 const state={routes:plain(options.routes||[route]),networks:plain(options.networks||[vpn]),calls:[],reads:0};
 const storage=options.storage||new Storage(),journals=[];
 const fetch=async(url,request)=>{
  state.calls.push({url,method:request.method,headers:plain(request.headers),body:request.body?JSON.parse(request.body):undefined});
  if(url.endsWith("/trafficroutes")&&request.method==="GET"){
   state.reads++;if(options.onRead)await options.onRead(state,storage);
   return response(state.routes,options.token===undefined?"native-csrf":options.token);
  }
  if(url.endsWith("/rest/networkconf")){
   if(options.networkFailure)return response({},null,503);
   return response({data:state.networks},options.token===undefined?"native-csrf":options.token);
  }
  if(url.endsWith("/hiddify-native/api/state"))return response({site:"default"},options.fallbackToken||null);
  if(request.method==="PUT"){
   const next=JSON.parse(request.body);
   if(options.beforePut)await options.beforePut(next,state,request);
   state.routes=state.routes.map(current=>current._id===next._id?next:current);
   if(options.afterPut)await options.afterPut(next,state,request);
   return response(options.emptyPut?undefined:next,options.token===undefined?"native-csrf":options.token);
  }
  throw Error("Unexpected test request");
 };
 const client=(options.core||core).createClient({site:"default",fetch,storage,locks:options.locks||null,
  alive:options.alive||(()=>true),currentSite:options.currentSite||(()=>"default"),
  onJournal:value=>{journals.push(plain(value));options.onJournal?.(value,state,storage)},
 });
 return {client,state,storage,journals};
}
const putCalls=state=>state.calls.filter(call=>call.method==="PUT");
const key=core.journalKey("default");

test("native site selection is explicit and refuses ambiguous or foreign URLs",()=>{
 assert.equal(core.site("/network/default/settings/vpn/hiddify",""),"default");
 assert.equal(core.site("/network/","#/office/settings/vpn/hiddify"),"office");
 assert.throws(()=>core.site("/network/",""));
 assert.throws(()=>core.site("/network/default/settings/vpn/hiddify","#/office/settings/vpn/hiddify"));
 assert.throws(()=>core.site("/network/settings/vpn/hiddify",""));
 assert.equal(core.siteFromURL("/network/default/settings/routing","https://console.example"),"default");
 assert.throws(()=>core.siteFromURL("https://other.example/network/default/settings/routing","https://console.example"));
 assert.throws(()=>core.siteFromURL("/proxy/network/hiddify-native/ui","https://console.example"));
});

test("all five operations preserve every unrelated field and reject protected or unsupported routes",()=>{
 for(const [operation,field,value] of [["assign","network_id",targetId],["enable","enabled",true],
  ["disable","enabled",false],["kill-on","kill_switch_enabled",true],["kill-off","kill_switch_enabled",false]]){
  assert.deepEqual(plain(core.plan(route,operation,targetId)),{...route,[field]:value});
 }
 assert.equal(route.network_id,sourceId);
 for(const change of [{attr_no_edit:true},{no_edit:true},{target_devices:null},{enabled:1},
  {kill_switch_enabled:0},{matching_target:"UNKNOWN"},{_id:"../unsafe"}]){
  assert.throws(()=>core.plan({...route,...change},"disable"));
 }
 for(const change of [{next_hop:"10.0.0.1"},{network_id:""},{interface:"wan"},{vpn_client_id:targetId}]){
  assert.throws(()=>core.plan({...route,...change},"assign",targetId));
 }
 assert.equal(core.plan({...route,next_hop:"10.0.0.1"},"disable").enabled,false);
 assert.throws(()=>core.plan(route,"delete"));
});

test("inventory normalization accepts known wrappers; destinations require unique enabled VPN IDs",()=>{
 for(const value of [[route],{data:[route]},{data:{data:[route]}}])assert.deepEqual(plain(core.unwrap(value)),[route]);
 for(const value of [{unexpected:[]},{data:[null]},{meta:{rc:"error"},data:[]},{data:{meta:{rc:"error"},data:[]}}])assert.throws(()=>core.unwrap(value));
 assert.deepEqual(plain(core.destinations([vpn,{...vpn,_id:"disabled",enabled:false},{...vpn,_id:"lan",purpose:"corporate"}])),[vpn]);
 assert.deepEqual(plain(core.destinations([vpn,vpn])),[]);
});

test("preview retains selected hidden rows, removes no-ops, and refuses duplicate policy identities",()=>{
 const second={...route,_id:"route_2",description:"Another"};
 const preview=draft([route,second]);
 assert.deepEqual(plain(preview.entries.map(entry=>entry.before._id)),[routeId,"route_2"]);
 assert.equal(draft([route],"enable").entries.length,0);
 assert.throws(()=>core.preview({site:"default",routes:[route,route],networks:[vpn],selected:[routeId],operation:"assign",target:targetId}));
 assert.throws(()=>core.preview({site:"default",routes:[route],networks:[{...vpn,enabled:false}],selected:[routeId],operation:"assign",target:targetId}));
 assert.deepEqual(plain(core.reset()),{search:"",source:"",selected:[],target:"",operation:"assign",preview:null});
});

test("untrusted journal cannot widen the reviewed mutation or select a different site",()=>{
 const original=draft();
 assert.equal(core.validateJournal(original,"default").id,original.id);
 const invalid=[
  value=>{value.entries[0].after.domains=[{domain:"changed.example"}]},
  value=>{value.entries[0].after._id="other"},
  value=>{value.entries.push(plain(value.entries[0]))},
  value=>{value.entries[0].status="arbitrary"},
  value=>{value.operation="delete"},
  value=>{value.site="office"},
  value=>{value.target="other"},
  value=>{value.entries[0].before.attr_no_edit=true},
  value=>{value.extra=true},
 ];
 for(const mutate of invalid){const value=plain(original);mutate(value);assert.throws(()=>core.validateJournal(value,"default"))}
 assert.throws(()=>core.validateJournal({...original,entries:Array(501).fill(original.entries[0])},"default"));
});

test("normal client apply uses native CSRF and full-rule PUT then verifies and clears journal",async()=>{
 const f=fixture({networks:[{...vpn,wireguard_client_configuration_file:"private-fixture-key"}],emptyPut:true});
 const before=await f.client.refresh();
 assert.deepEqual(plain(before.networks),[{_id:targetId,id:targetId,name:"Hiddify",enabled:true,purpose:"vpn-client"}]);
 const result=await f.client.apply(draft());
 assert.equal(result.network_error,"");assert.equal(result.journal,null);
 assert.deepEqual(plain(result.routes),[{...route,network_id:targetId}]);
 assert.equal(f.storage.getItem(key),null);
 const writes=putCalls(f.state);assert.equal(writes.length,1);
 assert.equal(writes[0].url,"/proxy/network/v2/api/site/default/trafficroutes/"+routeId);
 assert.equal(writes[0].headers["X-CSRF-Token"],"native-csrf");
 assert.deepEqual(writes[0].body,{...route,network_id:targetId});
 assert.ok(f.journals.some(value=>value?.entries[0].status==="pending"));
 assert.ok(f.journals.some(value=>value?.entries[0].status==="applied"));
});

test("apply rechecks enabled destinations and every before object without writing stale previews",async()=>{
 const disabled=fixture({networks:[{...vpn,enabled:false}]});
 await assert.rejects(disabled.client.apply(draft()),/destination VPN/);
 assert.equal(putCalls(disabled.state).length,0);assert.equal(disabled.storage.getItem(key),null);
 const changed=fixture({routes:[{...route,vendor_nested:{flag:false,order:[2,1]}}]});
 await assert.rejects(changed.client.apply(draft()),/changed since review/);
 assert.equal(putCalls(changed.state).length,0);assert.equal(changed.storage.getItem(key),null);
});

test("partial write failure retains uncertain state and reverse restore preserves all native conditions",async()=>{
 const routes=[route,{...route,_id:"route_2"},{...route,_id:"route_3"}],f=fixture({routes,
  afterPut:async(next,state)=>{if(next._id==="route_2"&&next.network_id===targetId)throw Error("Lost write response")},
 });
 await assert.rejects(f.client.apply(draft(routes)),/Lost write response/);
 let saved=JSON.parse(f.storage.getItem(key));
 assert.deepEqual(saved.entries.map(entry=>entry.status),["applied","unverified","not attempted"]);
 assert.equal(putCalls(f.state).length,2);
 const refreshed=await f.client.refresh();assert.equal(refreshed.journal.id,saved.id);
 const restored=await f.client.restore(refreshed.journal);
 assert.deepEqual(plain(restored.routes),routes);assert.equal(f.storage.getItem(key),null);
 assert.deepEqual(putCalls(f.state).map(call=>call.body._id),[routeId,"route_2","route_2",routeId]);
});

test("independent native edits block rollback and retain the journal without overwrite",async()=>{
 const f=fixture({afterPut:async()=>{throw Error("Lost write response")}});
 await assert.rejects(f.client.apply(draft()));
 const saved=JSON.parse(f.storage.getItem(key));
 f.state.routes[0].description="Edited elsewhere";
 await assert.rejects(f.client.restore(saved),/changed outside/);
 assert.equal(putCalls(f.state).length,1);
 assert.equal(JSON.parse(f.storage.getItem(key)).entries[0].status,"conflict");
 assert.equal(f.state.routes[0].description,"Edited elsewhere");
});

test("read-back mismatch stops the batch and retains an unverified journal",async()=>{
 const f=fixture({afterPut:async(next,state)=>{state.routes[0]={...next,server_added:true}}});
 await assert.rejects(f.client.apply(draft()),/Read-back differs/);
 assert.equal(JSON.parse(f.storage.getItem(key)).entries[0].status,"unverified");
 assert.equal(putCalls(f.state).length,1);
});

test("malformed journal is read-only and requires exact-current explicit discard",async()=>{
 const f=fixture();f.storage.setItem(key,'{"unknown":"not a journal"}');
 const result=await f.client.refresh();
 assert.equal(result.journal.invalid,true);assert.equal(result.journal.entries.length,0);
 await assert.rejects(f.client.restore(result.journal),/invalid/);
 await assert.rejects(f.client.discard({...plain(result.journal),id:"0".repeat(32)}),/changed/);
 assert.ok(f.storage.getItem(key));
 await f.client.discard(result.journal);
 assert.equal(f.storage.getItem(key),null);assert.equal(putCalls(f.state).length,0);
});

test("refresh clears only a completed journal whose complete native after state is verified",async()=>{
 const journal=draft();journal.entries[0].status="applied";
 const f=fixture({routes:[journal.entries[0].after]});f.storage.setItem(key,JSON.stringify(journal));
 assert.equal((await f.client.refresh()).journal,null);assert.equal(f.storage.getItem(key),null);
 journal.entries[0].status="unverified";f.storage.setItem(key,JSON.stringify(journal));
 assert.equal((await f.client.refresh()).journal.id,journal.id);assert.ok(f.storage.getItem(key));
 journal.entries[0].status="applied";f.storage.setItem(key,JSON.stringify(journal));
 f.state.routes.push(plain(f.state.routes[0]));
 assert.equal((await f.client.refresh()).journal.id,journal.id);assert.ok(f.storage.getItem(key));
});

test("native CSRF fallback is used and missing CSRF prevents all writes",async()=>{
 const available=fixture({token:null,fallbackToken:"fallback-native-token"});
 await available.client.apply(draft());
 assert.equal(putCalls(available.state)[0].headers["X-CSRF-Token"],"fallback-native-token");
 assert.ok(available.state.calls.some(call=>call.url.endsWith("/hiddify-native/api/state")));
 const missing=fixture({token:null});await assert.rejects(missing.client.apply(draft()),/CSRF/);
 assert.equal(putCalls(missing.state).length,0);assert.equal(missing.storage.getItem(key),null);
});

test("unavailable names keep the native policy table usable without assignment destinations",async()=>{
 const f=fixture({networkFailure:true}),result=await f.client.refresh();
 assert.deepEqual(plain(result.routes),[route]);assert.deepEqual(plain(result.networks),[]);
 assert.ok(result.network_error);
 const changed=await f.client.apply(draft([route],"disable"));
 assert.equal(changed.routes[0].enabled,false);assert.ok(changed.network_error);
});

test("cross-tab journal replacement is detected before PUT and never clobbered",async()=>{
 const foreign=draft([route],"disable"),foreignRaw=JSON.stringify(foreign);
 const f=fixture({onJournal:(journal,state,storage)=>{if(journal?.entries[0].status==="pending")storage.setItem(key,foreignRaw)}});
 await assert.rejects(f.client.apply(draft()),/another tab/);
 assert.equal(putCalls(f.state).length,0);assert.equal(f.storage.getItem(key),foreignRaw);
});

test("site changes prevent a stale preview writing any native policy",async()=>{
 let activeSite="default";
 const f=fixture({currentSite:()=>activeSite,onRead:async state=>{if(state.reads===2)activeSite="office"}});
 await assert.rejects(f.client.apply(draft()),/site changed/);
 assert.equal(putCalls(f.state).length,0);
 assert.ok(f.storage.getItem(key));
});

test("dispose aborts an uncertain PUT, retains recovery, and suppresses later UI callbacks",async()=>{
 let entered,release;
 const started=new Promise(resolve=>{entered=resolve});
 const f=fixture({afterPut:async(next,state,request)=>new Promise((resolve,reject)=>{
  release=resolve;entered();
  request.signal.addEventListener("abort",()=>reject(Object.assign(Error("aborted"),{name:"AbortError"})),{once:true});
 })});
 const operation=f.client.apply(draft());await started;
 const count=f.journals.length;f.client.dispose();
 await assert.rejects(operation,/cancelled|timed out/);
 assert.equal(f.journals.length,count);
 assert.equal(JSON.parse(f.storage.getItem(key)).entries[0].status,"unverified");
 release();
});

test("requests have finite AbortController deadlines",async()=>{
 const delays=[];
 const timed=load({setTimeout:(callback,delay)=>{delays.push(delay);return setTimeout(callback,1)}});
 const client=timed.createClient({site:"default",storage:new Storage(),locks:null,currentSite:()=>"default",
  fetch:async(url,request)=>new Promise((resolve,reject)=>request.signal.addEventListener("abort",()=>reject(Error("aborted")),{once:true})),
 });
 await assert.rejects(client.refresh(),/cancelled|timed out/);
 assert.deepEqual(delays,[15000]);
});

test("browser mutation lock prevents another tab discarding an active batch journal",async()=>{
 let held=false,entered,release;
 const locks={request:async(name,options,callback)=>{if(held)return callback(null);held=true;try{return await callback({name})}finally{held=false}}};
 const started=new Promise(resolve=>{entered=resolve}),pause=new Promise(resolve=>{release=resolve});
 const storage=new Storage(),first=fixture({storage,locks,beforePut:async()=>{entered();await pause}});
 const operation=first.client.apply(draft());await started;
 const second=fixture({storage,locks}),journal=(await second.client.refresh()).journal;
 await assert.rejects(second.client.discard(journal),/Another tab/);
 assert.ok(storage.getItem(key));release();await operation;
 assert.equal(storage.getItem(key),null);
});
