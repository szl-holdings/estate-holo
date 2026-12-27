// SPDX-License-Identifier: Apache-2.0
// Offline DOM/clock and WebGL-call-contract harness. Not an actual browser/GPU test.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const marker = '<script data-holo3d="v1">';
const script = html.slice(html.indexOf(marker)+marker.length, html.indexOf("</script>", html.indexOf(marker)));
const owner="org:SZLHOLDINGS";
let now=1800000000000, timers=new Map(), seq=0, pending=[];
class Clock extends Date { static now(){return now;} }
function fixture(modelCount, spaceCount, prefix) {
 const models=Array.from({length:modelCount},(_,i)=>"SZLHOLDINGS/"+prefix+"-model-"+i);
 const spaces=Array.from({length:spaceCount},(_,i)=>"SZLHOLDINGS/"+prefix+"-space-"+i);
 const meta={status:"REPORTED", observed_at:Math.floor(now/1000), max_age_s:86400, pages:1};
 const nodes=[{id:owner,kind:"organization",label:"SZLHOLDINGS"}];
 for (const [kind,labels] of [["model",models],["space",spaces]]) {
   for(const label of labels)nodes.push({id:kind+":"+label,kind,label,observed_at:meta.observed_at});
 }
 return {models,spaces,inventory:{public_models:{...meta,count:modelCount},public_spaces:{...meta,count:spaceCount}},
  graph:{schema:"szl.estate-holo.catalog-graph/v1",scope:"PUBLIC_LISTING_METADATA_ONLY",nodes,
   edges:nodes.slice(1).map(n=>({source:owner,target:n.id,kind:"OBSERVED_NAMESPACE_MEMBER"}))}};
}
function node(){
 const events=new Map(), attributes=new Map();
 return {children:[],textContent:"",hidden:false,style:{},classList:{add(){},remove(){}},
  addEventListener(name,fn){events.set(name,fn);},emit(name,event={}){events.get(name)?.(event);},
  appendChild(child){this.children.push(child);},replaceChildren(){this.children=[];},
  setAttribute(k,v){attributes.set(k,v);},getAttribute(k){return attributes.get(k);},
  focus(){},getContext(){return null;}};
}
const nodes=Object.fromEntries(["holo-fab","holo-panel","holo-close","holo-canvas","holo-tip","holo-hud","holo-offline","holo-list-summary","holo-list-items"].map(id=>[id,node()]));
const document={readyState:"complete",activeElement:null,body:{contains(){return true;}},
 getElementById(id){return nodes[id];},createElement(){return node();},addEventListener(){}};
const window={matchMedia(){return {matches:true};},addEventListener(){}};
const context={console,document,window,Date:Clock,AbortController,Map,Set,
 performance:{now:()=>now},
 setTimeout(fn,delay){const id=++seq;timers.set(id,{fn,at:now+delay});return id;},
 clearTimeout(id){timers.delete(id);},cancelAnimationFrame(){},
 fetch(url,{signal}){assert.equal(url,"/api/estate");return new Promise((resolve,reject)=>{
   const request={signal,resolve(payload){resolve({ok:true,json:()=>Promise.resolve(payload)});},reject};
   pending.push(request);
   // Deliberately model a transport that can resolve late despite abort;
   // generation fencing must still reject its later payload.
 });}
};
vm.runInNewContext(script,context);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function tick(ms){now+=ms;for(const [id,timer] of [...timers])if(timer.at<=now){timers.delete(id);timer.fn();}}
async function testLifecycle(){
 nodes["holo-fab"].emit("click"); const old=pending[0];
 nodes["holo-close"].emit("click"); assert.ok(old.signal.aborted,"close aborts request");
 nodes["holo-fab"].emit("click"); const fresh=pending[1];
 old.resolve(fixture(1,1,"old")); await flush();
 assert.equal(nodes["holo-list-items"].children.length,0,"late closed generation ignored");
 fresh.resolve(fixture(100,92,"fresh")); await flush();
 assert.equal(nodes["holo-list-items"].children.length,193,"no-GPU fallback preserves every bounded typed record");
 assert.match(nodes["holo-offline"].textContent,/3D VIEW UNAVAILABLE/);
 assert.ok(nodes["holo-list-items"].children.every(x=>!x.textContent.includes("old-")));
 tick(86400000); await flush();
 assert.equal(nodes["holo-list-items"].children.length,0,"expiry removes accepted records");
 assert.match(nodes["holo-offline"].textContent,/EXPIRED/);
 nodes["holo-close"].emit("click"); nodes["holo-fab"].emit("click");
 const stalled=pending[2]; stalled.signal.addEventListener("abort",()=>stalled.reject(new Error("timeout")));
 tick(12000); await flush();
 assert.ok(stalled.signal.aborted,"bounded timeout abort");
 assert.match(nodes["holo-offline"].textContent,/ESTATE UNREACHABLE/);
 assert.equal(nodes["holo-list-items"].children.length,0);
 // A transport may resolve even after timeout, without a new generation.
 nodes["holo-close"].emit("click"); nodes["holo-fab"].emit("click");
 const timedOut=pending[3]; tick(12000); await flush();
 assert.ok(timedOut.signal.aborted);
 timedOut.resolve(fixture(1,1,"late-timeout")); await flush();
 assert.equal(nodes["holo-list-items"].children.length,0,"late current generation must not admit records");
 assert.match(nodes["holo-offline"].textContent,/ESTATE UNREACHABLE/);
 // Even if the timeout callback is not dispatched, the elapsed deadline holds.
 nodes["holo-close"].emit("click"); nodes["holo-fab"].emit("click");
 const delayedTimer=pending[4]; now+=12001;
 assert.equal(delayedTimer.signal.aborted,false,"callback deliberately not dispatched");
 delayedTimer.resolve(fixture(1,1,"late-clock")); await flush();
 assert.equal(nodes["holo-list-items"].children.length,0,"elapsed deadline must reject late catalog");
 assert.match(nodes["holo-offline"].textContent,/ESTATE UNREACHABLE/);
 // Test actual CPU projection against shader geometry at wide/tall viewports.
 const pstart=script.indexOf("function updateProjection("), pend=script.indexOf("function clearScene(",pstart);
 const projection=script.slice(pstart,pend);
 for(const [w,h,expected] of [[800,400,[500,100]],[400,800,[300,300]],[400,400,[300,100]]]){
   const state={positions:[[1,1,0]],labels:["synthetic"],proj:[],rotX:0,rotY:0,zoom:2};
   vm.runInNewContext(projection+";updateProjection();",
      {st:state,CANVAS_ID:"canvas",$(){return {clientWidth:w,clientHeight:h};}});
   assert.equal(state.proj[0][0],expected[0],"horizontal hit coordinate matches shader");
   assert.equal(state.proj[0][1],expected[1],"vertical hit coordinate matches shader");
 }
 // Verify the real render function rebinds attribute pointers after switching buffers.
 const start=script.indexOf("function render_body("),end=script.indexOf("function updateProjection(",start);
 const calls=[], attrs=new Map();let bound=null;
 const gl={ARRAY_BUFFER:34962,FLOAT:5126,LINES:1,POINTS:0,COLOR_BUFFER_BIT:16384,
  uniform1f(){},getUniformLocation(){return 0;},clear(){},
  bindBuffer(_target,buf){bound=buf;},getAttribLocation(_program,name){return name;},
  vertexAttribPointer(loc){attrs.set(loc,bound);},
  drawArrays(mode,_first,count){calls.push({mode,count,pos:attrs.get("aPos"),seed:attrs.get("aSeed")});}};
 const st={prog:{},lineBuf:"edges",posBuf:"nodes",edges:192,labels:Array(193).fill("synthetic"),rotX:0,rotY:0,zoom:2};
 vm.runInNewContext(script.slice(start,end)+";render_body(gl,0);",{gl,st,updateProjection(){}});
 assert.deepEqual(calls,[{mode:1,count:384,pos:"edges",seed:"edges"},{mode:0,count:193,pos:"nodes",seed:"nodes"}]);
 console.log("Lifecycle: close, late response, 193-record no-GL fallback, expiry, timeout, elapsed deadline, wide/tall projection, distinct vertex buffers PASS");
}
testLifecycle().catch(err=>{console.error(err);process.exitCode=1;});
