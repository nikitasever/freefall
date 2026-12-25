const vm=require("node:vm"),assert=require("node:assert/strict");
let focus=1,calls=0;
const t={id:2,windowId:1,url:"https://example.org"};
const chrome={tabs:{get:async()=>t},windows:{getLastFocused:async()=>({id:focus}),create:async opts=>{
 assert.equal(opts.focused,false);assert.equal(opts.tabId,2);calls++;t.windowId=3;return {id:3,focused:false}
}}};
const split=vm.runInNewContext(require("fs").readFileSync("addons54/edge/popup.js","utf8").split("init().catch")[0]+"\nsplit",{chrome});
(async()=>{
 for(const key of ["pinned","active","incognito"]){t[key]=true;await assert.rejects(split(1,[t]));t[key]=false}
 focus=9;await assert.rejects(split(1,[t]));focus=1;await split(1,[t]);assert.equal(calls,1);
})().catch(e=>{console.error(e);process.exitCode=1});
