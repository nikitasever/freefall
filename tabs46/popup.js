async function send(action){
  const info=document.getElementById("info");
  try{
    const res=await chrome.runtime.sendMessage({action});
    info.textContent=res.error || ("Вкладок в копии — "+res.count+". Сайты — "+(res.sites.join(", ")||"не выбраны"));
  }catch{info.textContent="Откройте расширение повторно."}
}
for(const button of document.querySelectorAll("button"))button.onclick=()=>send(button.id);
send("status");
