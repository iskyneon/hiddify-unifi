"use strict";
// Render the shipped native module using only its public React contract.
const fs=require("node:fs"),path=require("node:path"),vm=require("node:vm");
const {assert,settle:microtasks,timers,fakeAPI,memoryStorage,visibleText,behaviorSuite}=require("./ui_test_support");
const {webcrypto}=require("node:crypto");
const source=fs.readFileSync(path.join(__dirname,"../web/native-panel.js"),"utf8");
function nodes(tree){return !tree||typeof tree!=="object"?[]:Array.isArray(tree)?tree.flatMap(nodes):[tree,...tree.children.flatMap(nodes)]}
const text=tree=>visibleText(tree).replace(/\s+/g," ").trim();
async function harness(state){
  const hooks=[],clock=timers(),api=fakeAPI(state),effects=[],storage=memoryStorage();
  const location={origin:"https://gateway.test",pathname:"/proxy/network/default/settings/vpn/hiddify",hash:""};
  let cursor=0,dirty=true,tree,alive=true,storageBlocked=false;
  const React={
    createElement(type,props,...children){return {type,props:props||{},children:children.flat(Infinity)}},
    cloneElement(element,props){return {...element,props:{...element.props,...props}}},
    useState(initial){const id=cursor++;if(!(id in hooks))hooks[id]=typeof initial==="function"?initial():initial;
      return [hooks[id],value=>{const next=typeof value==="function"?value(hooks[id]):value;if(!Object.is(next,hooks[id])){hooks[id]=next;dirty=true}}]},
    useRef(initial){const id=cursor++;if(!(id in hooks))hooks[id]={current:initial};return hooks[id]},
    useEffect(callback,deps){const id=cursor++,previous=hooks[id];
      if(!previous||deps.some((value,index)=>!Object.is(value,previous.deps[index]))){hooks[id]={deps,cleanup:previous?.cleanup};effects.push(()=>{hooks[id].cleanup?.();hooks[id].cleanup=callback()})}},
  };
  const exported={};
  const webpack=id=>{assert.ok([602086,997872,206725].includes(id),"independent native adapter import");return id===602086?React:{A:id===997872?"button":"input"}};
  webpack.d=(target,entries)=>{for(const [key,get] of Object.entries(entries))Object.defineProperty(target,key,{get})};
  const context={i:webpack,t:exported,fetch:api.fetch,AbortController,URL,location,crypto:webcrypto,...clock};
  Object.defineProperty(context,"localStorage",{get(){if(storageBlocked)throw Error("Browser storage is disabled");return storage}});
  vm.runInNewContext(source,context,{filename:"native-panel.js"});
  async function settle(){
    for(let turn=0;turn<8;turn++){
      if(dirty&&alive){dirty=false;cursor=0;tree=exported.A()}
      while(effects.length)effects.shift()();await microtasks();
    }
  }
  function fieldNode(label){
    const field=nodes(tree).find(node=>node.props.className==="hid-field"&&node.children.some(child=>child?.type==="label"&&text(child)===label));
    if(field)return field.children.find(child=>["input","select"].includes(child?.type));
    const checkbox=nodes(tree).find(node=>node.type==="label"&&text(node)===label);
    return checkbox?.children.find(node=>node?.type==="input")||nodes(tree).find(node=>node.type==="input"&&node.props["aria-label"]===label);
  }
  const driver={api,clock,storage,location,kind:"native",storageUnavailable:value=>{storageBlocked=value},settle,text:()=>text(tree),
    activeTab:()=>nodes(tree).find(node=>node.props.role==="tab"&&node.props["aria-selected"])?.children.join("").toLowerCase()||(nodes(tree).some(node=>node.props["aria-label"]==="Settings"&&node.props["aria-pressed"])?"settings":undefined),
    card(slot){const node=nodes(tree).find(item=>item.props["data-connection"]===slot);assert.ok(node,"connection card "+slot);return text(node)},
    field(label){const node=fieldNode(label);assert.ok(node,"field "+label);return {value:node.props.value,checked:node.props.checked,disabled:!!node.props.disabled,options:nodes(node).filter(item=>item.type==="option").map(item=>String(item.props.value))}},
    async change(label,value){const node=fieldNode(label);assert.ok(node,"field "+label);assert.ok(!node.props.disabled,"enabled field "+label);node.props.onChange({target:{value}});await settle()},
    async check(label,checked){const node=fieldNode(label);assert.ok(node&&!node.props.disabled,"checkbox "+label);node.props.onChange({target:{checked}});await settle()},
    button(label,slot){const scope=slot?.subscription?nodes(tree).find(node=>node.props["data-subscription"]===slot.subscription):slot?.dialog?nodes(tree).find(node=>node.props.role==="alertdialog"&&node.props["aria-label"]===slot.dialog):slot==null?tree:nodes(tree).find(node=>node.props["data-connection"]===slot);
      const node=nodes(scope).find(node=>node.type==="button"&&(text(node)===label||node.props["aria-label"]===label));if(!node)return null;
      return {disabled:!!node.props.disabled,invoke:()=>node.props.onClick()}},
    async click(label,slot){const button=this.button(label,slot);assert.ok(button,"button "+label);assert.ok(!button.disabled,"enabled button "+label);await button.invoke();await settle()},
    policyLink(){return nodes(tree).find(node=>node.type==="a"&&text(node)==="Open UniFi policy editor")?.props.href||null},
    policyRow(id){const row=nodes(tree).find(node=>node.props["data-policy"]===id);return row?text(row):null},
    reviewText(){return text(nodes(tree).find(node=>node.props["aria-label"]==="Review policy changes"))},
    resultRows(){return nodes(tree).filter(node=>node.props["data-result"]).map(node=>({id:node.props["data-result"],text:text(node)}))},
    historyStates(){return nodes(tree).filter(node=>node.props["data-health-state"]).map(node=>node.props["data-health-state"])},
    latencyChart(slot){
      const card=nodes(tree).find(node=>node.props["data-connection"]===slot),chart=nodes(card).find(node=>node.props["data-latency"]);
      assert.ok(chart,"latency chart "+slot);return {text:text(chart),points:nodes(chart).filter(node=>node.props["data-latency-timestamp"]!=null).map(node=>({timestamp:node.props["data-latency-timestamp"],value:node.props["data-latency-value"],x:node.props.cx,y:node.props.cy})),lines:nodes(chart).filter(node=>node.props["data-latency-line"]!=null).map(node=>node.props.points)};
    },
    async poll(){clock.tick();await settle()},
    async unmount(){if(!alive)return;alive=false;for(const hook of hooks)hook?.cleanup?.();await microtasks()},
  };
  await settle();return driver;
}
let completed=false;
process.on("beforeExit",()=>{if(!completed){console.error("Native behavior suite did not complete");process.exitCode=1}});
behaviorSuite("Native panel",harness).then(()=>{completed=true}).catch(error=>{completed=true;console.error(error);process.exitCode=1});
