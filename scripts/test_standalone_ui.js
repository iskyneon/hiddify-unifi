"use strict";
// Exercise the distributed browser script against a small DOM and fake API.
// No gateway socket or production network operations are used.
const assert=require("node:assert/strict");
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const root=path.resolve(__dirname,"..");
class Element{
  constructor(id="",tag="div"){
    this.id=id;this.tagName=tag;this.value="";this.textContent="";this.hidden=false;
    this.disabled=false;this.checked=false;this.children=[];this.handlers={};this.dataset={};
    this.classList={toggle(){}};
  }
  replaceChildren(...children){this.children=children;if(this.tagName==="select")this.value=children[0]?.value||"";}
  append(...children){this.children.push(...children);}
  add(child){this.children.push(child);}
  setAttribute(){} removeAttribute(){}
  addEventListener(event,handler){this.handlers[event]=handler;}
  async fire(event){assert.ok(this.handlers[event],this.id+" has "+event);await this.handlers[event]({preventDefault(){}});}
}
const html=fs.readFileSync(path.join(root,"web/index.html"),"utf8");
const elements=new Map();
for(const m of html.matchAll(/<([a-z]+)\b[^>]*\bid="([^"]+)"[^>]*>/g)){
  const el=new Element(m[2],m[1]);
  el.value=/\bvalue="([^"]*)"/.exec(m[0])?.[1]||"";
  elements.set(el.id,el);
}
const el=id=>{assert.ok(elements.has(id),"HTML contains "+id);return elements.get(id);};
const calls=[];
const state={version:"0.1.0-alpha.5",mode:"client-test",provision_disabled_supported:true,
  network_api_available:true,subscriptions:[{alias:"demo",count:1}],
  slots:[{slot:1,engine_staged:false,bridge_staged:false}],
  targets:[{id:"a".repeat(24),name:"LAN A"},{id:"b".repeat(24),name:"LAN B"}],
  native_pilot:{state:"not-provisioned",native_profile:"absent",pbr:"absent"},
  client:{state:"stopped",installed:true}};
const reply=body=>({ok:true,status:200,headers:{get:()=>"session-csrf"},json:async()=>structuredClone(body)});
const context={console,Option:function(label,value){return {textContent:label,value};},
  document:{getElementById:el,querySelectorAll:()=>[],createElement:tag=>new Element("",tag)},
  fetch:async(url,options)=>{
    const operation=url.split("/api/")[1],body=options.body?JSON.parse(options.body):null;
    calls.push({operation,body});
    if(operation==="state")return reply(state);
    if(operation==="endpoints")return reply({endpoints:[{id:"test-endpoint",name:"Test WS",protocol:"vless"}]});
    if(operation==="native/stage"){
      assert.deepEqual(body,{alias:"demo",endpoint_id:"test-endpoint"});
      state.slots[0].engine_staged=true;state.slots[0].bridge_staged=true;
      return reply({slot:1,state:"staged-only"});
    }
    if(operation==="native/plan")return reply({profile_name:body.name,profile_status:"disabled",route_status:"disabled",kill_switch:true});
    if(operation==="native/provision-disabled"){
      assert.equal(body.confirmed,true);assert.equal(body.target_value,"b".repeat(24));
      state.native_pilot={state:"ready-disabled",native_profile:"disabled-owned",pbr:"disabled-owned"};
      return reply({state:"ready-disabled",profile_verified:true,pbr_verified:true});
    }
    if(operation==="native/inspect")return reply({pilot:state.native_pilot});
    if(operation==="native/rollback-disabled"){
      assert.deepEqual(body,{slot:1,confirmed:true});
      state.native_pilot={state:"not-provisioned",native_profile:"absent",pbr:"absent"};
      return reply({state:"rolled-back"});
    }
    throw Error("Unexpected API operation: "+operation);
  }};
async function run(){
  vm.runInNewContext(fs.readFileSync(path.join(root,"web/app.js"),"utf8"),context);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(el("target-network").value,"");
  assert.equal(el("plan-button").disabled,true);
  assert.equal(el("native-create").disabled,true);
  el("native-subscription").value="demo";await el("native-subscription").fire("change");
  el("native-endpoint").value="test-endpoint";await el("native-endpoint").fire("change");
  assert.equal(el("native-stage").disabled,false);
  await el("native-stage-form").fire("submit");
  assert.equal(el("native-stage").disabled,true);
  assert.equal(el("native-profile").textContent,"Not created");
  el("target-network").value="a".repeat(24);await el("target-network").fire("change");
  await el("plan-form").fire("submit");
  assert.equal(el("native-create").disabled,true,"preview alone cannot create a profile");
  el("native-confirm").checked=true;await el("native-confirm").fire("change");
  assert.equal(el("native-create").disabled,false);
  el("target-network").value="b".repeat(24);await el("target-network").fire("change");
  assert.equal(el("native-confirm").checked,false,"a LAN change resets consent");
  assert.equal(el("native-create").disabled,true,"a LAN change invalidates preview");
  await el("native-create").fire("click");
  assert.equal(calls.filter(x=>x.operation==="native/provision-disabled").length,0);
  await el("plan-form").fire("submit");
  el("native-confirm").checked=true;await el("native-confirm").fire("change");
  await el("native-create").fire("click");
  assert.equal(calls.filter(x=>x.operation==="native/provision-disabled").length,1);
  assert.equal(el("native-profile").textContent,"Created · disabled");
  assert.equal(el("native-create").disabled,true,"successful creation cannot be submitted twice");
  await el("native-inspect").fire("click");
  assert.match(el("native-notice").textContent,/ready disabled/);
  el("native-rollback-confirm").checked=true;await el("native-rollback-confirm").fire("change");
  await el("native-rollback").fire("click");
  assert.equal(el("native-profile").textContent,"Not created");
  assert.equal(el("native-rollback-confirm").checked,false);
  const invalidStates=[
    ["Core staging removed",{slots:[{slot:1,engine_staged:false,bridge_staged:true}]}],
    ["bridge staging removed",{slots:[{slot:1,engine_staged:true,bridge_staged:false}]}],
    ["native capability removed",{provision_disabled_supported:false}],
    ["UniFi API unavailable",{network_api_available:false}],
    ["backend version changed",{version:"0.1.0-alpha.4"}],
    ["backend version missing",{version:undefined}],
    ["native objects need review",{native_pilot:{state:"manual-review",native_profile:"manual-review",pbr:"manual-review"}}],
  ];
  for(const [label,patch] of invalidStates){
    await el("plan-form").fire("submit");
    el("native-confirm").checked=true;await el("native-confirm").fire("change");
    assert.equal(el("native-create").disabled,false,"reviewed choices can create before "+label);
    const previous=structuredClone(state),before=calls.filter(x=>x.operation.startsWith("native/")).length;
    Object.assign(state,patch);await el("refresh").fire("click");
    assert.equal(el("native-confirm").checked,false,label+" clears consent");
    assert.equal(el("native-create").disabled,true,label+" disables creation");
    assert.equal(el("plan-result").hidden,true,label+" invalidates the displayed preview");
    // Invoke handlers directly, including the disabled controls: the request
    // guards must also protect a queued event from an earlier render.
    await el("native-create").fire("click");
    await el("plan-form").fire("submit");
    if(state.version!=="0.1.0-alpha.5"||state.provision_disabled_supported!==true||state.network_api_available!==true){
      await el("native-inspect").fire("click");
    }
    assert.equal(calls.filter(x=>x.operation.startsWith("native/")).length,before,label+" rejects native requests");
    Object.assign(state,previous);await el("refresh").fire("click");
    assert.equal(el("native-confirm").checked,false,label+" recovery cannot revive consent");
    assert.equal(el("native-create").disabled,true,label+" recovery requires another preview");
  }
  state.version="0.1.0-alpha.4";await el("refresh").fire("click");
  assert.equal(el("version-warning").hidden,false);
  assert.equal(el("plan-button").disabled,true,"mixed API/UI versions disable native changes");
  assert.ok(calls.every(x=>!x.operation.includes("enable")),"no route activation endpoint is invoked");
  console.log("PASS: standalone stage, explicit LAN, fresh consent, disabled creation, inspect and rollback");
  console.log("PASS: standalone native requests fail closed and refreshed prerequisites invalidate approval (7 states)");
}
run().catch(error=>{console.error(error);process.exitCode=1;});
