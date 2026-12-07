"use strict";
// Exercise the distributed browser script against its real HTML and a small DOM.
const fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const {assert,settle,timers,fakeAPI,memoryStorage,visibleText,behaviorSuite}=require("./ui_test_support");
const {webcrypto}=require("node:crypto");
const root=path.resolve(__dirname,"..");
const html=fs.readFileSync(path.join(root,"web/index.html"),"utf8");
function nodes(root){return [root,...(root.children||[]).filter(item=>typeof item==="object").flatMap(nodes)]}
function visible(node){for(let current=node;current;current=current.parent)if(current.hidden)return false;return true}
const text=node=>visibleText(node).replace(/\s+/g," ").trim();
class Element{
  constructor(document,tag){this.document=document;this.type=tag;this.tagName=tag;this.id="";this.value="";this._text="";
    this.hidden=false;this.disabled=false;this.checked=false;this.children=[];this.handlers={};this.dataset={};this.attributes={};this.className="";
    this.classList={toggle:(name,on)=>{const classes=new Set(this.className.split(/\s+/));if(on)classes.add(name);else classes.delete(name);this.className=[...classes].filter(Boolean).join(" ")}};
  }
  get textContent(){return this._text+this.children.map(item=>typeof item==="string"?item:item.textContent).join("")}
  set textContent(value){this._text=String(value);this.children=[]}
  append(...children){for(const child of children){if(typeof child==="object")child.parent=this;this.children.push(child)}if(this.tagName==="select"&&this.children.length===1)this.value=this.children[0]?.value||""}
  replaceChildren(...children){for(const child of this.children)if(typeof child==="object")child.parent=null;this.children=[];this._text="";if(this.tagName==="select")this.value="";this.append(...children)}
  add(child){this.append(child)}
  setAttribute(name,value){this.attributes[name]=String(value);if(name==="id"||name==="type"||name==="class")this[name==="class"?"className":name]=String(value)}
  removeAttribute(name){delete this.attributes[name]}
  addEventListener(event,handler){this.handlers[event]=handler}
  async fire(event){assert.ok(this.handlers[event],this.id+" has "+event);return this.handlers[event]({target:this,preventDefault(){}})}
  focus(){this.document.activeElement=this}
}
function documentFromHTML(){
  const document={activeElement:null};document.root=new Element(document,"document");
  document.getElementById=id=>nodes(document.root).find(node=>node.id===id)||null;
  document.createElement=tag=>new Element(document,tag);
  document.createElementNS=(_,tag)=>new Element(document,tag);
  document.querySelectorAll=selector=>nodes(document.root).filter(node=>selector==="[data-tab]"?!!node.dataset.tab:selector===".screen"?node.className.split(/\s+/).includes("screen"):false);
  const stack=[document.root],voids=new Set(["meta","link","input","br","hr","img"]);
  for(const token of html.match(/<!--[\s\S]*?-->|<\/?[^>]+>|[^<]+/g)){
    if(token.startsWith("<!"))continue;
    if(token.startsWith("</")){const tag=/^<\/([a-z0-9]+)/i.exec(token)?.[1];while(stack.length>1&&stack.pop().tagName!==tag){};continue}
    if(token.startsWith("<")){
      const tag=/^<([a-z0-9]+)/i.exec(token)?.[1];if(!tag)continue;const element=document.createElement(tag);
      for(const match of token.slice(tag.length+1,-1).matchAll(/([\w:-]+)(?:="([^"]*)"|'([^']*)'|=([^\s]+))?/g)){
        const [_,name,quoted,single,bare]=match,value=quoted??single??bare??"";element.setAttribute(name,value);
        if(name==="value")element.value=value;else if(["hidden","disabled","checked"].includes(name))element[name]=true;else if(name.startsWith("data-"))element.dataset[name.slice(5)]=value;
      }
      stack.at(-1).append(element);if(!voids.has(tag))stack.push(element);
    }else stack.at(-1).append(token);
  }
  return document;
}
async function harness(state){
  const document=documentFromHTML(),api=fakeAPI(state),clock=timers(),events={},storage=memoryStorage();let alive=true,dispatchError,storageBlocked=false;
  const location={origin:"https://gateway.test",pathname:"/proxy/network/hiddify-native/ui",hash:""};
  async function finish(){await settle();if(dispatchError)throw dispatchError}
  const $=id=>{const node=document.getElementById(id);assert.ok(node,"HTML element "+id);return node};
  const context={console,document,fetch:api.fetch,AbortController,URL,location,crypto:webcrypto,...clock,
    Option:function(label,value){const option=document.createElement("option");option.textContent=label;option.value=value;return option},
    window:{addEventListener:(event,handler)=>{events[event]=handler}}};
  Object.defineProperty(context,"localStorage",{get(){if(storageBlocked)throw Error("Browser storage is disabled");return storage}});
  vm.runInNewContext(fs.readFileSync(path.join(root,"web/app.js"),"utf8"),context,{filename:"app.js"});
  const fields={"Connection name":"connection-name",Subscription:"connection-subscription",Server:"connection-endpoint","Initial server":"connection-endpoint","Server selection":"connection-mode","Use all compatible servers":"connection-pool-all","Enable connection":"connection-enabled","Subscription name":"subscription-alias","HTTPS subscription URL":"subscription-url",Search:"policy-search","Current interface":"policy-source",Action:"policy-operation","Destination VPN":"policy-target","Display name":"subscription-edit-name","Replacement subscription URL":"subscription-edit-url","Test subscription":"diagnostic-subscription","Test all compatible servers":"diagnostic-pool-all","Health check URL":"settings-health-url","Check interval (seconds)":"settings-interval","Timeout (seconds)":"settings-timeout","Failures before switching":"settings-failures","Switch cooldown (seconds)":"settings-cooldown"};
  const fieldNode=label=>fields[label]?$(fields[label]):nodes(document.root).find(node=>visible(node)&&node.attributes["aria-label"]===label);
  const driver={api,clock,storage,location,kind:"standalone",storageUnavailable:value=>{storageBlocked=value},settle:finish,
    text:()=>text(nodes(document.root).find(node=>node.tagName==="body")),
    activeTab:()=>document.querySelectorAll("[data-tab]").find(node=>node.attributes["aria-current"]==="page")?.dataset.tab,
    card(slot){const node=nodes($("connection-cards")).find(node=>node.dataset.connection===String(slot));assert.ok(node,"connection card "+slot);return text(node)},
    field(label){const node=fieldNode(label);assert.ok(node,"field "+label);return {value:node.value,checked:node.checked,disabled:node.disabled,options:node.children.filter(item=>item.tagName==="option").map(item=>String(item.value))}},
    async change(label,value){const node=fieldNode(label);assert.ok(node&&!node.disabled,"enabled field "+label);node.value=value;node.fire(node.tagName==="select"?"change":"input").catch(error=>{dispatchError=error});await finish()},
    async check(label,value){const node=fieldNode(label);assert.ok(node&&!node.disabled,"enabled checkbox "+label);node.checked=value;await node.fire("change");await settle()},
    button(label,slot){const scope=slot?.subscription?nodes($("subscription-rows")).find(node=>node.dataset.subscription===slot.subscription):slot?.dialog?$(slot.dialog==="Delete subscription"?"subscription-delete-dialog":"delete-dialog"):slot==null?document.root:nodes($("connection-cards")).find(node=>node.dataset.connection===String(slot));
      const node=scope&&nodes(scope).find(node=>node.tagName==="button"&&visible(node)&&(text(node)===label||node.attributes["aria-label"]===label));if(!node)return null;
      return {disabled:node.disabled,invoke:async()=>{if(node.handlers.click)return node.fire("click");if(node.type==="submit"){let form=node.parent;while(form&&form.tagName!=="form")form=form.parent;assert.ok(form);return form.fire("submit")}throw Error("No button action: "+label)}};
    },
    async click(label,slot){const button=this.button(label,slot);assert.ok(button,"button "+label);assert.ok(!button.disabled,"enabled button "+label);await button.invoke();await settle()},
    policyLink(){return $("policy-editor-link").hidden?null:$("policy-editor-link").attributes.href||null},
    policyRow(id){const row=nodes($("policy-rows")).find(node=>node.dataset.policy===id);return row?text(row):null},
    reviewText(){return $("policy-preview").hidden?"":text($("policy-preview"))},
    resultRows(){return nodes($("diagnostic-results")).filter(node=>node.dataset.result).map(node=>({id:node.dataset.result,text:text(node)}))},
    historyStates(){return nodes($("history-rows")).filter(node=>node.dataset.healthState).map(node=>node.dataset.healthState)},
    latencyChart(slot){
      const card=nodes($("connection-cards")).find(node=>node.dataset.connection===String(slot)),chart=nodes(card).find(node=>node.dataset.latency);
      assert.ok(chart,"latency chart "+slot);return {text:text(chart),points:nodes(chart).filter(node=>node.attributes["data-latency-timestamp"]!=null).map(node=>({timestamp:Number(node.attributes["data-latency-timestamp"]),value:Number(node.attributes["data-latency-value"]),x:Number(node.attributes.cx),y:Number(node.attributes.cy)})),lines:nodes(chart).filter(node=>node.attributes["data-latency-line"]!=null).map(node=>node.attributes.points)};
    },
    async poll(){clock.tick();await settle()},
    async unmount(){if(!alive)return;alive=false;events.pagehide();await settle()},
    async restore(){events.pageshow();alive=true;await settle()},
  };
  await settle();return driver;
}
let completed=false;
process.on("beforeExit",()=>{if(!completed){console.error("Standalone behavior suite did not complete");process.exitCode=1}});
behaviorSuite("Standalone panel",harness).then(()=>{completed=true}).catch(error=>{completed=true;console.error(error);process.exitCode=1});
