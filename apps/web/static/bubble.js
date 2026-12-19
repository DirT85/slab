import { bubbleMap } from "./bubble-map.js?v=1221a";
import { $, get } from "./chain-ui.js?v=1221a";

const address = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
let active;
async function load() {
  const mint = $("mint").value.trim();
  if (!address.test(mint)) {
    $("message").textContent = "Enter a valid Solana token mint.";
    return;
  }
  active?.abort();
  active = new AbortController();
  const {signal} = active;
  $("result").hidden = true;
  $("message").textContent = "Loading holder wallets…";
  try {
    const answer = await get("/chain/bubble/" + mint, signal);
    if (signal.aborted) return;
    $("result").hidden = false;
    bubbleMap($("result"), answer, signal);
    $("message").textContent = answer.summary;
  } catch (error) {
    if (!signal.aborted) $("message").textContent = "Map unavailable. " + error.message;
  }
}

$("bubble-form").addEventListener("submit", e => { e.preventDefault(); load(); });
const initial = new URLSearchParams(location.search).get("mint");
if (initial) { $("mint").value = initial; load(); }
$("load-launches").addEventListener("click",async()=>{
  $("launch-status").textContent="Checking the bounded public RPC launch sample…";
  try {const response=await fetch("/chain/launches?limit=10"),data=await response.json();
    if(!response.ok)throw Error(data.detail||`HTTP ${response.status}`);
    $("launch-status").textContent=`${data.status}${data.reason?` · ${data.reason}`:""} · ${data.coverage}`;
    const list=$("launch-list");list.replaceChildren();
    for(const row of data.launches||[]){if(!address.test(row.mint))continue;
      const item=document.createElement("div");item.className="launch-item";
      const mint=document.createElement("a");mint.textContent=row.mint;mint.href="/static/chain.html?mint="+row.mint;
      const button=document.createElement("button");button.type="button";button.textContent="Map holders";
      button.addEventListener("click",()=>{$("mint").value=row.mint;history.replaceState(null,"",`?mint=${encodeURIComponent(row.mint)}`);load();$("bubble-form").scrollIntoView({behavior:"smooth",block:"start"});});
      item.append(mint,button);list.append(item);}
    if(!list.children.length)list.textContent="No token mints found in the current bounded sample. Paste a mint above or try the feed later.";
    else if(list.children.length===10){
      const more=document.createElement("a");more.href="/static/explore.html";more.textContent="Show more launches on Explore ↗";list.append(more);
    }
  }catch(e){$("launch-status").textContent=`Launch sample unavailable: ${e.message}`;}
});
