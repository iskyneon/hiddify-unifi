"use strict";
// Real Chromium rendering of the exact shipped assets in a synthetic UniFi host.
// All API responses are public test fixtures. No gateway or subscription is used.
// CI: npm install --no-save playwright@1.56.1 react@18.3.1 react-dom@18.3.1
//     npx playwright install --with-deps chromium
//     node scripts/test_beta_browser.js
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {chromium}=require("playwright");
const {fixture,connection,fakeAPI,policyRoute}=require("./ui_test_support");
const root=path.resolve(__dirname,".."),output=path.resolve(process.env.UI_SCREENSHOT_DIR||path.join(root,"dist/ui-smoke"));
const origin="https://synthetic-unifi.test",id="1".repeat(32),now=Math.floor(Date.now()/1000),hour=3600,start=now-24*hour;
const asset=name=>fs.readFileSync(path.join(root,"web",name),"utf8");
const packageAsset=(name,file)=>fs.readFileSync(path.join(path.dirname(require.resolve(name+"/package.json")),file),"utf8");
const react=packageAsset("react","umd/react.production.min.js"),reactDOM=packageAsset("react-dom","umd/react-dom.production.min.js");
const nativeHTML=`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Synthetic UniFi host</title><style>
*{box-sizing:border-box}body{margin:0;color:#293545;background:#fff;font:13px/1.45 Arial,sans-serif}.fixture-label{background:#f5f7f9;color:#637182;font-size:10px;padding:7px 14px}.host{display:grid;grid-template-columns:180px minmax(0,1fr);gap:10px;padding:14px}.host aside{padding:10px;background:#f7f8fa;border-radius:6px;color:#74808d}.host aside strong{display:block;color:#293545;margin:10px 0}.native-button{font:inherit;font-size:12px;border:1px solid #dce1e6;border-radius:5px;padding:6px 11px;background:white;color:inherit;cursor:pointer;min-height:32px}.native-button.primary{background:#006fff;border-color:#006fff;color:white}.native-button.danger{background:#e04c54;border-color:#e04c54;color:white}.native-button:disabled{opacity:.35;cursor:default}.native-input{font:inherit;min-height:34px;width:100%;border:1px solid #cfd5dc;border-radius:5px;padding:6px;background:inherit;color:inherit}button,input,select{font:inherit}button:disabled,input:disabled,select:disabled{opacity:.5}#root{min-width:0}@media(max-width:700px){.host{grid-template-columns:1fr;padding:4px}.host aside{display:none}}
</style><script src="/fixture/react.js"></script><script src="/fixture/react-dom.js"></script></head><body><div class="fixture-label">Synthetic UniFi host · public UI smoke fixtures · no gateway connection</div><div class="host"><aside>Settings → VPN<strong>VPN Client</strong><strong>Hiddify Client</strong>Subscriptions and connections</aside><main id="root"></main></div><script>
window.t={};window.i=function(id){if(id===602086)return window.React;if(id===997872)return {A:function Button(props){var p=Object.assign({},props);delete p.variant;p.className='native-button '+(props.variant||'')+' '+(props.className||'');return window.React.createElement('button',p,props.children)}};if(id===206725)return {A:function Input(props){return window.React.createElement('input',Object.assign({},props,{className:'native-input'}))}};throw Error('Unexpected native import '+id)};window.i.d=function(target,exports){Object.keys(exports).forEach(function(key){Object.defineProperty(target,key,{get:exports[key]})})};
</script><script src="/fixture/native-panel.js"></script><script>window.ReactDOM.createRoot(document.getElementById('root')).render(window.React.createElement(window.t.A));</script></body></html>`;
function sampleState(){
  return fixture({connections:[connection({enabled:true,state:"online",selection_mode:"automatic",public_ip:"203.0.113.8",latency_ms:48,message:"Native connection verified.",policies:[{id:"guest",name:"Guest network",enabled:true,kill_switch_enabled:true}]})],
    subscriptions:[{alias:"demo",name:"Demo servers",count:2,revision:"demo-1",used_by:[{connection_id:id,name:"Home VPN"}]}],
    policy_routes:[policyRoute({_id:"guest",description:"Guest network",network_id:"native-1"})],
    policy_networks:[{_id:"native-1",name:"Home VPN",enabled:true,purpose:"vpn-client"},{_id:"other-vpn",name:"Other VPN",enabled:true,purpose:"vpn-client"}],
    test_events:[{id:"e2",timestamp:now-120,name:"Home VPN",kind:"online",message:"Native connection verified online."},{id:"e1",timestamp:now-900,name:"Home VPN",kind:"failover",message:"Switched to a healthy candidate after repeated failures."}],
    test_history:{start,end:now,updated:now,connections:[{connection_id:id,slot:1,name:"Home VPN",availability:20.5/21.5*100,observed_seconds:22*hour,
      latency:{start:now-300,end:now,gap_seconds:28,points:[48,45,52,50,null,60,58,55,57,50,46,44,45,49,43,42,44,46,48,47,49,48,51,45,48,47,46,50,49,48].map((latency_ms,index)=>({timestamp:now-290+index*10,latency_ms}))},segments:[
      {start,end:start+2*hour,state:"unknown"},{start:start+2*hour,end:start+20*hour,state:"online"},{start:start+20*hour,end:start+22*hour,state:"failover"},{start:start+22*hour,end:start+23*hour,state:"offline"},{start:start+23*hour,end:start+23.5*hour,state:"disabled"},{start:start+23.5*hour,end:now,state:"online"},
    ]}]}});
}
async function exercise(browser){
  const context=await browser.newContext({viewport:{width:2560,height:1000},deviceScaleFactor:1}),page=await context.newPage(),api=fakeAPI(sampleState()),errors=[];
  Object.assign(api.servers.demo[0],{transport:"ws",security:"tls"});Object.assign(api.servers.demo[1],{transport:"xhttp",security:"tls"});
  const navClick=name=>page.getByRole("tab",{name,exact:true}).click();
  const fullWidth=async selectors=>{
    const layout=await page.evaluate(selectors=>{
      const panel=document.querySelector("[data-hid-panel]"),bounds=panel.getBoundingClientRect(),style=getComputedStyle(panel);
      return {main:document.querySelector("#root").getBoundingClientRect().width,panel:bounds.width,content:bounds.width-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight),
        sections:selectors.map(selector=>({selector,width:document.querySelector(selector)?.getBoundingClientRect().width}))};
    },selectors);
    assert.ok(Math.abs(layout.panel-layout.main)<=1,"Native panel must fill the UniFi content column");
    for(const section of layout.sections)assert.ok(Number.isFinite(section.width)&&Math.abs(section.width-layout.content)<=1,section.selector+" must fill the available content width");
    return layout;
  };
  const actionStyle=async(name,variant,color)=>{
    const style=await page.getByRole("button",{name,exact:true}).evaluate((button,variant)=>({native:button.classList.contains("native-button"),owned:button.classList.contains("hid-button"),variant:button.classList.contains(variant),color:getComputedStyle(button).backgroundColor}),variant);
    assert.deepEqual(style,{native:true,owned:true,variant:true,color},name+" must receive the explicit native "+variant+" variant");
  };
  page.setDefaultTimeout(15000);
  page.on("pageerror",error=>errors.push(error.message));
  await page.route("**/*",async route=>{
    try{
      const request=route.request(),url=new URL(request.url());
      assert.equal(url.origin,origin,"Only the synthetic host may be requested");
      let body,type;
      if(url.pathname==="/proxy/network/default/settings/vpn/hiddify"){body=nativeHTML;type="text/html"}
      else if(url.pathname==="/fixture/react.js"){body=react;type="application/javascript"}
      else if(url.pathname==="/fixture/react-dom.js"){body=reactDOM;type="application/javascript"}
      else if(url.pathname==="/fixture/native-panel.js"){body=asset("native-panel.js");type="application/javascript"}
      else if(url.pathname==="/favicon.ico")return route.fulfill({status:204});
      else{
        const headers=request.headers(),result=await api.fetch(url.pathname,{method:request.method(),body:request.postData()||undefined,credentials:"same-origin",cache:"no-store",signal:new AbortController().signal,headers:{"X-CSRF-Token":headers["x-csrf-token"]}});
        return route.fulfill({status:result.status,headers:{"Content-Type":"application/json","X-CSRF-Token":"ui-test-csrf"},body:JSON.stringify(await result.json())});
      }
      await route.fulfill({status:200,contentType:type,body});
    }catch(error){errors.push(error.message);await route.abort()}
  });
  await page.goto(origin+"/proxy/network/default/settings/vpn/hiddify");
  await page.getByRole("heading",{name:"Home VPN",exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelectorAll("[data-health-state]").length>0);
  await page.waitForFunction(()=>document.querySelectorAll("[data-latency-timestamp]").length>0);
  assert.deepEqual(await page.locator("[data-latency-timestamp]").evaluateAll(points=>points.map(point=>({timestamp:Number(point.dataset.latencyTimestamp),latency_ms:Number(point.dataset.latencyValue)}))),api.history.connections[0].latency.points.filter(point=>point.latency_ms!==null),"The live chart must use the saved API measurements");
  assert.equal(await page.locator("[data-latency-timestamp]").first().evaluate(point=>point.namespaceURI),"http://www.w3.org/2000/svg");
  assert.equal(await page.getByText("Hiddify subscriptions and connections.",{exact:true}).isVisible(),true);
  await actionStyle("Stop","danger","rgb(224, 76, 84)");
  await actionStyle("Delete","danger","rgb(224, 76, 84)");
  await actionStyle("Edit","primary","rgb(0, 111, 255)");
  const wide=await fullWidth([".hid-stack",".hid-grid",".hid-history"]);
  await page.setViewportSize({width:1440,height:1000});
  const standard=await fullWidth([".hid-stack",".hid-grid",".hid-history"]);
  assert.ok(wide.content-standard.content>1000,"Connections must grow with the desktop content column");
  for(let index=0;index<wide.sections.length;index++)assert.ok(Math.abs((wide.sections[index].width-standard.sections[index].width)-(wide.content-standard.content))<=1,"Connections and Health Check must grow together with the content column");
  assert.equal(await page.getByText("Beta",{exact:true}).count(),0);
  assert.equal(await page.getByRole("button",{name:"Refresh",exact:true}).count(),0);
  await page.getByRole("button",{name:"24 h",exact:true}).click();
  await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(button=>button.textContent==="24 h"&&button.getAttribute("aria-pressed")==="true"));
  await page.screenshot({path:path.join(output,"native-connections-desktop.png"),fullPage:true});
  api.history={...api.history,start:now-hour,connections:api.history.connections.map(row=>({...row,availability:100,observed_seconds:hour,segments:row.segments.filter(segment=>segment.end>now-hour).map(segment=>({...segment,start:Math.max(segment.start,now-hour)}))}))};
  Object.assign(api.history.connections[0].latency,{start:now-295,end:now+5});api.history.connections[0].latency.points.push({timestamp:now+5,latency_ms:37});
  await page.getByRole("button",{name:"1 h",exact:true}).click();
  await page.waitForFunction(()=>[...document.querySelectorAll("button")].some(button=>button.textContent==="1 h"&&button.getAttribute("aria-pressed")==="true"));
  await page.waitForFunction(stamp=>document.querySelector('[data-latency-timestamp="'+stamp+'"]'),now+5);
  await page.getByRole("button",{name:"Settings",exact:true}).click();
  await page.getByLabel("Health check URL",{exact:true}).waitFor();
  await page.waitForFunction(()=>document.querySelector('input[type="url"]')?.value.includes("cdn-cgi"));
  await page.setViewportSize({width:2560,height:1000});await fullWidth([".hid-stack"]);
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(output,"native-settings-desktop.png"),fullPage:true});
  await page.getByLabel("Check interval (seconds)",{exact:true}).fill("20");
  await page.getByRole("button",{name:"Save settings",exact:true}).click();
  await page.getByText("Monitoring settings saved.",{exact:true}).waitFor();assert.equal(api.settings.settings.health_interval,20);
  await navClick("Events");
  await page.getByText("Switched to a healthy candidate after repeated failures.",{exact:true}).waitFor();
  await page.setViewportSize({width:2560,height:1000});await fullWidth([".hid-stack"]);
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(output,"native-events-desktop.png"),fullPage:true});
  await navClick("Diagnostics");
  await page.getByLabel("Test subscription",{exact:true}).selectOption("demo");
  await page.getByRole("button",{name:"Test servers",exact:true}).click();
  await page.getByText(/Waiting to test servers/).waitFor();
  api.diagnosticJob.state="completed";
  for(const item of api.diagnosticJob.results)Object.assign(item,{state:"healthy",healthy:true,success_count:3,sample_count:3,latency_ms:item.id==="ws"?83:29});
  await page.getByText("29 ms",{exact:true}).waitFor();
  const resultRows=await page.locator("[data-result]").evaluateAll(rows=>rows.map(row=>row.dataset.result));assert.deepEqual(resultRows,["xhttp","ws"]);
  await page.setViewportSize({width:2560,height:1000});await fullWidth([".hid-stack"]);
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(output,"native-diagnostics-desktop.png"),fullPage:true});
  await navClick("Policies");
  await page.getByLabel("Select Guest network",{exact:true}).check();
  await page.getByLabel("Destination VPN",{exact:true}).selectOption("other-vpn");
  await page.getByRole("button",{name:"Review changes",exact:true}).click();
  await page.getByRole("button",{name:"Apply changes",exact:true}).waitFor();
  await page.setViewportSize({width:2560,height:1000});await fullWidth([".hid-stack"]);
  await page.setViewportSize({width:1440,height:1000});
  await page.screenshot({path:path.join(output,"native-policies-desktop.png"),fullPage:true});
  await page.getByRole("button",{name:"Cancel review",exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await navClick("Connections");
  await page.getByRole("heading",{name:"Home VPN",exact:true}).waitFor();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1),"Mobile page must not overflow horizontally");
  await page.screenshot({path:path.join(output,"native-connections-mobile.png"),fullPage:true});
  // Reproduce the reported stopped -> Automatic + Enable edit with a blocked
  // enqueue response, then leave the accepted candidate worker in selection.
  await page.setViewportSize({width:1440,height:1000});
  Object.assign(api.state.connections[0],{enabled:false,native_enabled:false,state:"disabled",selection_mode:"manual",public_ip:null,latency_ms:null});
  await page.getByRole("button",{name:"Connect",exact:true}).waitFor();
  await page.getByRole("button",{name:"Edit",exact:true}).click();
  await page.getByLabel("Server selection",{exact:true}).selectOption("automatic");
  await page.getByLabel("Enable connection",{exact:true}).check();
  const enqueue=api.holdNext("connections/update"),readsBefore=api.calls.filter(call=>call.path==="state").length;
  await page.getByRole("button",{name:"Save changes",exact:true}).click();
  await page.getByText("Requesting server selection…",{exact:true}).first().waitFor();
  await navClick("Events");await page.getByText("Native connection verified online.",{exact:true}).waitFor();
  await page.getByRole("button",{name:"Settings",exact:true}).click();
  assert.equal(await page.getByLabel("Check interval (seconds)",{exact:true}).inputValue(),"20");
  await page.waitForResponse(response=>response.url().endsWith("/api/state")&&response.status()===200);
  assert.ok(api.calls.filter(call=>call.path==="state").length>readsBefore,"State polling must continue while enqueue is blocked");
  await navClick("Connections");
  const historyRead=page.waitForResponse(response=>response.url().endsWith("/api/history")&&response.status()===200);
  await page.getByRole("button",{name:"1 h",exact:true}).click();await historyRead;
  assert.equal(enqueue.signal.aborted,false,"Navigation must not cancel the submitted selection");
  enqueue.release();await page.getByRole("button",{name:"Save changes",exact:true}).waitFor({state:"hidden"});
  await page.getByText("Waiting to select a server…",{exact:true}).waitFor();
  Object.assign(api.state.connection_operation,{state:"running",phase:"selecting",tested:1,healthy:1});
  await page.getByText("1 of 2 servers checked · 1 healthy",{exact:true}).waitFor();
  assert.equal(await page.getByRole("button",{name:"Edit",exact:true}).isDisabled(),true);
  assert.ok(await page.getByRole("button",{name:"Edit",exact:true}).evaluate(button=>Number(getComputedStyle(button).opacity)<=.4),"A conflicting Edit action must appear pale while selection runs");

  assert.equal(await page.getByRole("button",{name:"Stop",exact:true}).isEnabled(),true);
  await page.getByRole("button",{name:"Cancel selection",exact:true}).click();
  await page.getByText("Cancelling server selection…",{exact:true}).waitFor();
  api.completeSelection("cancelled");await page.getByText("Server selection cancelled",{exact:true}).waitFor();
  assert.equal(api.state.connections[0].network_id,"native-1");assert.equal(api.state.connections[0].enabled,false);
  assert.equal(api.calls.filter(call=>call.path==="connections/update").length,1,"A slow selection must not cause a repeated mutation");
  assert.deepEqual(errors,[],"Browser errors");
  assert.equal(api.calls.filter(call=>call.method==="PUT").length,0,"Review must not write policy rules");
  await context.close();console.log("PASS native: exact asset rendered, saved latency history updates, settings/events/history/diagnostics/policies exercised, desktop/mobile screenshots captured; blocked selection keeps navigation and reads active, then cancels");
}
(async()=>{
  fs.mkdirSync(output,{recursive:true});
  const browser=await chromium.launch({headless:true});
  try{await exercise(browser)}finally{await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
