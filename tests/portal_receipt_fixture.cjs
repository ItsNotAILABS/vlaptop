const assert=require("node:assert/strict"), fs=require("node:fs"), vm=require("node:vm");
const source=fs.readFileSync("vlaptop/portal.html","utf8").split("<script>")[1].split("</script>")[0];
let writes=[], receipt=null, drop=true;
function context(storage=new Map()){
 const nodes=new Map(), e=id=>{if(!nodes.has(id))nodes.set(id,{textContent:"",value:"",disabled:false,hidden:false,removeAttribute(){},setAttribute(){},style:{},classList:{remove(){}},decode:async()=>{}});return nodes.get(id)};
 const fetch=async (path,params)=>{
   let data;
   if(path==="/v2/session")data={role:"operator",seat:"seat",principal:"alice"};
   else if(path==="/v1/screen/see")data={jpeg_b64:"",frame:{w:320,h:184}};
   else if(path.endsWith("?recent=1"))data={recent:receipt?[{id:receipt.id,state:"committed"}]:[],unresolved_id:null};
   else if(path.includes("?id="))data={operation:{id:receipt.id,state:"committed"},response:{ok:true,receipt:{id:"verified"}}};
   else if(path==="/v1/vcomp/memory"){const b=JSON.parse(params.body);writes.push(b);receipt={id:b.operation_id};if(drop){drop=false;throw Error("lost response")}data={operation:{id:b.operation_id,state:"committed"},receipt:{id:"verified"}};}
   else throw Error(path);
   return {ok:true,json:async()=>data};
 };
 const c=vm.createContext({AbortController,document:{getElementById:e,addEventListener(){},hidden:false},setTimeout,clearTimeout,fetch,sessionStorage:{setItem:(k,v)=>storage.set(k,v),getItem:k=>storage.get(k)},crypto:{randomUUID:()=>String(writes.length+1)},URL:{createObjectURL:()=>"",revokeObjectURL(){}},Blob,Uint8Array,atob,console});
 vm.runInContext(source,c);return {c,e};
}
(async()=>{
 const a=context();a.e("token").value="fixture";await a.e("connect").onclick();
 a.e("note").value="one";await a.e("save").onclick();
 assert.equal(writes.length,1);assert.equal(a.e("save").disabled,true);
 // Even a programmatic duplicate click cannot issue another mutation.
 await a.e("save").onclick();assert.equal(writes.length,1);
 await a.e("recover").onclick();assert.equal(a.e("save").disabled,false);assert.equal(a.e("note").value,"");assert.match(a.e("operation").textContent,/committed/);
 const b=context();b.e("token").value="fixture";await b.e("connect").onclick();
 assert.match(b.e("operation").textContent,/recover its receipt/);
 await b.e("recover").onclick();assert.match(b.e("operation").textContent,/committed/);assert.equal(writes.length,1);
 console.log("PASS lost response, duplicate click blocked, fresh-session receipt discovery; one synthetic mutation");
})().catch(e=>{console.error(e);process.exitCode=1});
