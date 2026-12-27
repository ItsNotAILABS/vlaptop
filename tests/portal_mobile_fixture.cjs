const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm");
const source=fs.readFileSync("vlaptop/portal.html","utf8").split("<script>")[1].split("</script>")[0];
const flush=()=>new Promise(r=>setImmediate(r));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b});return {promise,resolve,reject};};
function context(initialRole="operator"){
 let frames=0,writes=[],fail=false,scheduled=new Map(),seq=0,events={},windowEvents={},frameRequests=[],decodeQueue=[],fetchQueue=[],blob=0;
 const nodes=new Map(),e=id=>{if(!nodes.has(id))nodes.set(id,{textContent:"",value:id==="pointer-mode"?"tap":"",disabled:false,hidden:true,style:{},clientWidth:318,clientHeight:182,clientLeft:1,clientTop:1,removeAttribute(k){delete this[k];},setAttribute(k,v){this[k]=v;},classList:{remove(){}},captured:null,setPointerCapture(id){this.captured=id;},hasPointerCapture(id){return this.captured===id;},releasePointerCapture(id){if(this.captured===id)this.captured=null;},decode:()=>decodeQueue.shift()?.promise||Promise.resolve(),getBoundingClientRect:()=>({left:10,top:20,width:320,height:184})});return nodes.get(id)};
 const doc={getElementById:e,hidden:false,addEventListener:(k,f)=>events[k]=f};
 const fetch=async(path,params)=>{
  const credential=params.headers.Authorization;let data;
  if(path==="/v2/session")data={role:credential.endsWith("observer")?"observer":initialRole,seat:credential.endsWith("second")?"seat-b":"seat-a",principal:"tester",surface:"virtual-framebuffer"};
  else if(path.includes("?recent=1"))data={recent:[],unresolved_id:null};
  else if(path==="/v1/vcomp/sense")data={workspace:{schema:"vlaptop.workspace.v1",focus:"Field",caret:0,anchor:0,console_offset:0}};
  else if(path==="/v1/screen/see"){frames++;frameRequests.push(credential);if(fail)throw Error("lost frame");let gate=fetchQueue.shift();if(gate)await gate.promise;data={jpeg_b64:"",frame:{w:320,h:184}};}
  else if(["/v1/screen/touch","/v1/screen/type","/v2/seat/control"].includes(path)){const body=JSON.parse(params.body);writes.push({path,credential,...body});data={operation:{id:body.operation_id,state:"committed"},receipt:{id:"fixture"},workspace:{schema:"vlaptop.workspace.v1",focus:"Field",caret:0,anchor:0,console_offset:0}};}
  else throw Error(path);
  return {ok:true,json:async()=>data};
 };
 const storage=new Map(), c=vm.createContext({AbortController,document:doc,window:{addEventListener:(k,f)=>windowEvents[k]=f},fetch,sessionStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)},crypto:{randomUUID:()=>String(writes.length+1)},URL:{createObjectURL:()=>"blob:fixture-"+(++blob),revokeObjectURL(){}},Blob,Uint8Array,atob,console,setTimeout:(f)=>{scheduled.set(++seq,f);return seq;},clearTimeout:id=>scheduled.delete(id)});
 vm.runInContext(source,c);
 const ev=(pointerId=1,x=170,y=112)=>({clientX:x,clientY:y,pointerId,isPrimary:true,button:0,preventDefault(){}});
 return {e,doc,events,windowEvents,scheduled,writes,frameRequests,get frames(){return frames},set fail(v){fail=v},
   holdFetch(){const d=deferred();fetchQueue.push(d);return d;},holdDecode(){const d=deferred();decodeQueue.push(d);return d;},
   hide(){doc.hidden=true;events.visibilitychange();},show(){doc.hidden=false;events.visibilitychange();},
   down(id=1){e("screen").onpointerdown(ev(id));},up(id=1){return e("screen").onpointerup(ev(id));},
   click(id=1){return e("screen").onclick(ev(id));},async tap(id=1){this.down(id);await this.up(id);await this.click(id);},
   async tick(){const f=[...scheduled.values()][0];scheduled.clear();if(f)await f();},
   async connect(token="fixture"){e("token").value=token;await e("connect").onclick();}}
}
(async()=>{
 const a=context();await a.connect();assert.equal(a.frames,1);assert.equal(a.e("screen").style.aspectRatio,"320/184");
 await a.tap();assert.equal(a.writes.length,1);assert.equal(a.writes[0].nx,.5);assert.equal(a.writes[0].ny,.5);assert.equal(a.frames,2);
 // Live off: first quick tap and typing after restore must not send until explicit refresh.
 a.down(2);a.hide();a.show();assert.equal(a.frames,2);assert.equal(a.scheduled.size,0);assert.match(a.e("frame-status").textContent,/stale.*Refresh/);
 await a.up(2);await a.click(2);await a.tap(3);await a.e("type").onclick();assert.equal(a.writes.length,1);
 const decode=a.holdDecode();const refresh=a.e("refresh").onclick();await flush();assert.equal(a.frames,3);await a.tap(4);assert.equal(a.writes.length,1);
 decode.resolve();await refresh;await a.tap(5);assert.equal(a.writes.length,2);
 // A drag started on a prior frame cannot complete after a new frame is decoded.
 a.e("pointer-mode").value="select";a.down(6);assert.equal(a.e("screen").captured,6);a.hide();assert.equal(a.e("screen").captured,null);a.show();await a.e("refresh").onclick();
 await a.up(6);await a.click(6);assert.equal(a.writes.length,2);
 a.down(7);await a.up(7);assert.equal(a.writes.length,3);assert.equal(a.writes[2].action,"select");
 a.e("pointer-mode").value="tap";
 // BFCache events work even if the page still claims visible.
 a.windowEvents.pagehide({persisted:true});a.windowEvents.pageshow({persisted:true});await a.tap(8);assert.equal(a.writes.length,3);await a.e("refresh").onclick();
 // Live mode still maintains its 1.5s timer; on return, start the refresh immediately.
 a.e("live").onclick();assert.equal(a.scheduled.size,1);let count=a.frames;await a.tick();assert.equal(a.frames,count+1);
 const preHide=a.holdDecode();const preWork=a.tick();await flush();count=a.frames;
 a.hide();assert.equal(a.scheduled.size,0);const newDecode=a.holdDecode();a.show();assert.equal(a.frames,count);await a.tap(9);assert.equal(a.writes.length,3);
 preHide.resolve();await preWork;await flush();assert.equal(a.frames,count+1);assert.equal(a.e("screen")["aria-disabled"],"true");
 await a.tap(10);assert.equal(a.writes.length,3);newDecode.resolve();await flush();assert.equal(a.e("screen")["aria-disabled"],"false");
 await a.tap(11);assert.equal(a.writes.length,4);
 // Failed immediate Live refresh keeps input cold, then normal poll can recover.
 a.fail=true;a.hide();a.show();await flush();assert.match(a.e("frame-status").textContent,/touch paused/);await a.tap(12);assert.equal(a.writes.length,4);
 a.fail=false;await a.tick();await a.tap(13);assert.equal(a.writes.length,5);
 a.e("text").value="fixture";a.e("text").onkeydown({key:"Enter",isComposing:true,preventDefault(){throw Error("composition submitted")}});assert.equal(a.writes.length,5);
 a.e("text").onkeydown({key:"Enter",isComposing:false,preventDefault(){}});await flush();assert.equal(a.writes.length,6);assert.equal(a.writes[5].submit,false);
 // A late pre-disconnect response cannot overwrite or unblock another seat.
 a.e("live").onclick();const oldFetch=a.holdFetch();const old=a.e("refresh").onclick();await flush();
 a.e("disconnect").onclick();assert.equal(a.scheduled.size,0);assert.equal(a.e("screen").hidden,true);
 await a.connect("second");const newSrc=a.e("screen").src;assert.match(a.e("session-info").textContent,/seat-b/);
 oldFetch.resolve();await old;assert.equal(a.e("screen").src,newSrc);assert.equal(a.e("screen")["aria-disabled"],"false");
 await a.tap(14);assert.equal(a.writes[6].credential,"Bearer second");
 // Manual refresh failure never unlocks the stale image.
 a.hide();a.show();a.fail=true;await a.e("refresh").onclick();await a.tap(15);assert.equal(a.writes.length,7);assert.match(a.e("frame-status").textContent,/touch paused/);
 a.fail=false;await a.e("refresh").onclick();await a.tap(16);assert.equal(a.writes.length,8);
 const b=context("observer");await b.connect();b.e("live").onclick();await b.tick();b.hide();b.show();await flush();await b.tap();await b.e("type").onclick();assert.equal(b.writes.length,0);assert.equal(b.e("type").disabled,true);
 console.log("PASS live-on/off resume, newly decoded gate, stale tap/type/drag suppression, pre-hide decode race, BFCache, failed refresh, seat change/reconnect, observer and original geometry/receipt controls");
})().catch(e=>{console.error(e);process.exitCode=1});
