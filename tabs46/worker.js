function address(raw){
  try{
    const u=new URL(raw);
    if(u.protocol!=="https:"||u.port||u.username||u.password||u.search||u.hash||raw.length>1500||
       /(?:token|secret|password|reset|logout|signout|callback|oauth|verify|magic-link|invite|[a-z0-9_-]{32,})/i.test(decodeURIComponent(u.pathname)))return null;
    return u.href;
  }catch{return null}
}
function snapshot(tabs,sites){
  const list=[];
  for(const tab of tabs){
    if(tab.incognito)continue;
    const url=address(tab.pendingUrl||tab.url);
    if(url&&sites.includes(new URL(url).origin))list.push({url,pinned:!!tab.pinned});
  }
  return list.slice(0,100);
}
function missing(list,tabs,sites){
  const live=snapshot(tabs,sites);
  return list.filter(item=>{
    if(!address(item.url)||!sites.includes(new URL(item.url).origin))return false;
    const i=live.findIndex(t=>t.url===item.url);
    if(i<0)return true;
    live.splice(i,1);
    return false;
  });
}
if(typeof chrome!=="undefined"){
  const api=chrome.storage.local;
  let queue=Promise.resolve();
  function serial(fn){queue=queue.catch(()=>{}).then(fn);return queue}
  async function normal(){
    const windows=await chrome.windows.getAll({windowTypes:["normal"],populate:true});
    return windows.filter(w=>!w.incognito);
  }
  async function capture(force=false){
    const {sites=[],pending}=await api.get(["sites","pending"]);
    if(!sites.length||pending)return;
    const windows=await normal();
    if(!windows.length)return;
    const tabs=windows.flatMap(w=>w.tabs);
    if(!force&&tabs.some(t=>!t.url&&!t.pendingUrl))return;
    await api.set({list:snapshot(tabs,sites)});
  }
  async function restore(){
    const {sites=[],list=[]}=await api.get(["sites","list"]);
    const windows=await normal();
    if(!windows.length)return;
    const target=windows.find(w=>w.focused)||windows[0];
    const todo=missing(list,windows.flatMap(w=>w.tabs),sites);
    for(const item of todo){
      await chrome.tabs.create({windowId:target.id,url:item.url,active:false,pinned:item.pinned});
    }
    await api.set({pending:false});
  }
  function schedule(){chrome.alarms.create("snapshot",{when:Date.now()+2500})}
  async function startup(){
    if((await chrome.storage.session.get("initialized")).initialized)return;
    const {sites=[]}=await api.get("sites");
    if(sites.length){
      await api.set({pending:true});
      await chrome.alarms.create("restore",{when:Date.now()+12000});
    }
    await chrome.storage.session.set({initialized:true});
  }
  serial(startup);
  chrome.runtime.onStartup.addListener(()=>serial(startup));
  chrome.alarms.onAlarm.addListener(a=>serial(async()=>{
    if(a.name==="snapshot")await capture();
    if(a.name==="restore"&&(await api.get("pending")).pending)await restore();
  }));
  chrome.windows.onCreated.addListener(()=>serial(async()=>{
    if((await api.get("pending")).pending)await chrome.alarms.create("restore",{when:Date.now()+12000});
  }));
  chrome.tabs.onUpdated.addListener((id,changes)=>{if(changes.url||"pinned" in changes)schedule()});
  chrome.tabs.onRemoved.addListener((id,info)=>{if(!info.isWindowClosing)schedule()});
  chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
    if(sender.id!==chrome.runtime.id)return false;
    serial(async()=>{
      const a=msg.action;
      if(a==="clear"){await api.clear();await chrome.alarms.clearAll()}
      if(a==="add"||a==="remove"){
        const [tab]=await chrome.tabs.query({currentWindow:true,active:true});
        const u=new URL(tab.url);
        if(tab.incognito||u.protocol!=="https:"||u.port)throw Error("Нужен обычный HTTPS-сайт.");
        const {sites=[],list=[]}=await api.get(["sites","list"]);
        const next=sites.filter(x=>x!==u.origin);
        if(a==="add")next.push(u.origin);
        await api.set({sites:next,list:list.filter(x=>next.includes(new URL(x.url).origin)),pending:false});
        await capture(true);
      }
      if(a==="save"){await api.set({pending:false});await capture(true)}
      if(a==="restore")await restore();
      const {sites=[],list=[]}=await api.get(["sites","list"]);
      return {sites,count:list.length};
    }).then(reply,()=>reply({error:"Проверьте HTTPS-адрес или разрешения расширения."}));
    return true;
  });
}
if(typeof module!=="undefined")module.exports={address,snapshot,missing};
