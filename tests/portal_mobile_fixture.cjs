const assert=require("node:assert/strict"), fs=require("node:fs"), vm=require("node:vm");
const source=fs.readFileSync("vlaptop/portal.html","utf8").split("<script>")[1].split("</script>")[0];
const flush=()=>new Promise(r=>setImmediate(r));
function context(role="operator"){
 let frames=0,writes=[],fail=false,scheduled=new Map(),seq=0,events={};
 const nodes=new Map(),e=id=>{if(!nodes.has(id))nodes.set(id,{textContent:"",value:"",disabled:false,hidden:true,style:{},clientWidth:318,clientHeight:182,clientLeft:1,clientTop:1,removeAttribute(){},setAttribute(k,v){this[k]=v;},classList:{remove(){}},decode:async()=>{},getBoundingClientRect:()=>({left:10,top:20,width:320,height:184})});return nodes.get(id)};
 const doc={getElementById:e,hidden:false,addEventListener:(k,f)=>events[k]=f};
 const fetch=async(path,params)=>{
  let data;
  if(path==="/v2/session")data={role,seat:"fixture",principal:"tester"};
  else if(path.includes("?recent=1"))data={recent:[],unresolved_id:null};
  else if(path==="/v1/screen/see"){frames++;if(fail)throw Error("lost frame");data={jpeg_b64:"",frame:{w:320,h:184}};}
  else if(path==="/v1/screen/touch"){const body=JSON.parse(params.body);writes.push(body);data={operation:{id:body.operation_id,state:"committed"},receipt:{id:"fixture"}};}
  else if(path==="/v1/screen/type"){const body=JSON.parse(params.body);writes.push(body);data={operation:{id:body.operation_id,state:"committed"},receipt:{id:"fixture"}};}
  else throw Error(path);
  return {ok:true,json:async()=>data};
 };
 const storage=new Map(), c=vm.createContext({document:doc,fetch,sessionStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)},crypto:{randomUUID:()=>String(writes.length+1)},URL:{createObjectURL:()=>"blob:fixture",revokeObjectURL(){}},Blob,Uint8Array,atob,console,setTimeout:(f)=>{scheduled.set(++seq,f);return seq;},clearTimeout:id=>scheduled.delete(id)});
 vm.runInContext(source,c);return {e,doc,events,scheduled,writes,get frames(){return frames},set fail(v){fail=v},async tick(){const f=[...scheduled.values()][0];scheduled.clear();if(f)await f();}};
}
(async()=>{
 const a=context();a.e("token").value="fixture";await a.e("connect").onclick();assert.equal(a.frames,1);assert.equal(a.e("screen").style.aspectRatio,"320/184");
 await a.e("screen").onclick({clientX:170,clientY:112});assert.equal(a.writes.length,1);assert.equal(a.writes[0].nx,.5);assert.equal(a.writes[0].ny,.5);assert.equal(a.frames,2);
 a.e("live").onclick();assert.equal(a.scheduled.size,1);await a.tick();assert.equal(a.frames,3);assert.equal(a.scheduled.size,1);
 a.doc.hidden=true;a.events.visibilitychange();assert.equal(a.scheduled.size,0);a.doc.hidden=false;a.events.visibilitychange();assert.equal(a.scheduled.size,1);
 a.fail=true;await a.tick();assert.match(a.e("frame-status").textContent,/touch paused/);await a.e("screen").onclick({clientX:170,clientY:112});assert.equal(a.writes.length,1);
 a.fail=false;await a.tick();await a.e("screen").onclick({clientX:170,clientY:112});assert.equal(a.writes.length,2);
 a.e("text").value="fixture";a.e("text").onkeydown({key:"Enter",isComposing:true,preventDefault(){throw Error("composition submitted")}});assert.equal(a.writes.length,2);
 a.e("text").onkeydown({key:"Enter",isComposing:false,preventDefault(){}});await flush();assert.equal(a.writes.length,3);assert.equal(a.writes[2].submit,false);
 a.e("disconnect").onclick();assert.equal(a.scheduled.size,0);assert.equal(a.e("screen").hidden,true);assert.equal(a.e("screen")["aria-disabled"],"true");
 const b=context("observer");b.e("token").value="fixture";await b.e("connect").onclick();b.e("live").onclick();await b.tick();assert.equal(b.frames,2);await b.e("screen").onclick({clientX:170,clientY:112});assert.equal(b.writes.length,0);assert.equal(b.e("type").disabled,true);
 console.log("PASS mobile geometry/tap, 1.5s read loop, visibility pause, failed-frame touch guard, text composition, operator/observer, disconnect");
})().catch(e=>{console.error(e);process.exitCode=1});
