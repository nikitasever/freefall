const el=id=>document.getElementById(id);
const eligible=t=>!t.active&&!t.pinned&&!t.incognito&&/^https?:/.test(t.url)&&!t.pendingUrl;
async function split(source,selected){
  for(const tab of selected){
    const t=await chrome.tabs.get(tab.id);
    if(!eligible(t)||t.windowId!==source||t.url!==tab.url||(await chrome.windows.getLastFocused()).id!==source) throw Error("Окно или вкладка изменились");
    const w=await chrome.windows.create({tabId:t.id,focused:false,type:"normal"});
    if(w.focused||(await chrome.windows.getLastFocused()).id!==source||(await chrome.tabs.get(t.id)).windowId!==w.id) throw Error("Перенос или фокус не подтверждён");
  }
}
async function init(){
 const source=await chrome.windows.getCurrent(), choices=[];
 for(const n of [2,4,6,8]){
   const button=document.createElement("button");
   button.textContent=n+" окон";
   button.onclick=()=>{
     if(choices.length<n-1){el("status").textContent="Недостаточно вкладок";return}
     choices.forEach(([box],index)=>box.checked=index<n-1);
     el("status").textContent="Проверьте выбор и подтвердите перенос";
   };
   el("list").append(button);
 }
 for(const t of await chrome.tabs.query({windowId:source.id})){
   if(!eligible(t))continue;
   const box=document.createElement("input"),label=document.createElement("label");
   box.type="checkbox"; label.append(box,t.title);el("list").append(label);choices.push([box,t]);
 }
 el("go").onclick=async()=>{
   el("go").disabled=true;
   try{const tabs=choices.filter(([b])=>b.checked).map(x=>x[1]);
       await split(source.id,tabs);el("status").textContent="Перенесено "+tabs.length}
   catch(e){el("status").textContent=e.message}
 };
}
init().catch(e=>el("status").textContent=e.message);
