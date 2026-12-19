import { esc, copyAddress } from "./chain-ui.js?v=1221a";
import { external, short, sources } from "./scan-results.js?v=1221a";
import { holderMap, pack } from "./bubble-model.js?v=1221a";

const share = pct => pct == null ? "Unknown share" : pct > 0 && pct < .01 ? "<0.01%" : pct.toFixed(2) + "%";
const supply = group => group.pct == null ? "Share unknown" : share(group.pct) + " of supply";
const account = id => "https://solscan.io/account/" + encodeURIComponent(id);
const neutral = "#7996b5";

function walletPanel(w) {
  const group = w.cluster;
  const path = w.path.map(e => {
    const sig = e.evidence?.ref || e.signature;
    const link = sig ? "https://solscan.io/tx/"+encodeURIComponent(sig) : e.evidence?.link;
    return `<div>${external(account(e.source), short(e.source))} → ${external(account(e.target), short(e.target))}
      · ${external(link, (e.sol == null ? "Transaction" : e.sol + " SOL") + " ↗")}</div>`;
  }).join("");
  return `<div class="wallet-heading"><strong>Holder #${w.rank} · ${share(w.pct)}</strong>
    <button type="button" class="copy-wallet">Copy address</button></div>
    <div class="wallet-address">${esc(w.id)}</div>
    <div class="wallet-links">${external(account(w.id), "Solscan ↗")}
      <a href="/static/chain.html?q=${encodeURIComponent(w.id)}">Scan this wallet →</a></div>
    <p>${group ? group.name+" · "+supply(group) : "No shared funding path observed"}</p>
    <div class="wallet-path">${path ? "Funding path"+path : "No funding transfer found yet."}</div>`;
}

function clusterRow(group, i) {
  return `<button class="cluster-row" type="button" data-index="${i}" aria-pressed="false" style="--tint:${group.color}">
    <strong>${group.name}</strong> · ${group.members.length} wallets · ${supply(group)}</button>`;
}

function gestures(svg, select) {
  const scene = svg.querySelector(".scene");
  let x = 0, y = 0, zoom = 1;
  const pointers = new Map();
  let start, moved;
  function draw() {
    scene.setAttribute("transform", `translate(${x} ${y}) scale(${zoom})`);
  }
  function change(ratio, from, to = from) {
    const next = Math.max(.55, Math.min(5, zoom * ratio));
    x = to.x - (from.x-x) * next/zoom;
    y = to.y - (from.y-y) * next/zoom;
    zoom = next;
    draw();
  }
  function point(e) {
    const box = svg.getBoundingClientRect();
    return {x:e.clientX-box.left, y:e.clientY-box.top};
  }
  function measure() {
    const [a,b] = pointers.values();
    return b ? {x:(a.x+b.x)/2, y:(a.y+b.y)/2, distance:Math.max(1,Math.hypot(a.x-b.x,a.y-b.y))}
      : {...a, distance:1};
  }
  svg.onpointerdown = e => {
    if (e.button !== 0 || pointers.size >= 2) return;
    svg.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, point(e));
    moved = pointers.size > 1;
    start = {point:point(e), wallet:e.target.closest("[data-rank]")};
  };
  svg.onpointermove = e => {
    if (!pointers.has(e.pointerId)) return;
    const before = measure(), p = point(e);
    if (!moved && Math.hypot(p.x-start.point.x,p.y-start.point.y) < 5) return;
    moved = true;
    pointers.set(e.pointerId, p);
    const after = measure();
    change(after.distance/before.distance, before, after);
  };
  svg.onpointerup = e => {
    if (!pointers.delete(e.pointerId) || moved) return;
    select(start.wallet);
  };
  svg.onlostpointercapture = svg.onpointercancel = e => pointers.delete(e.pointerId);
  svg.onwheel = e => {
    e.preventDefault();
    change(e.deltaY < 0 ? 1.15 : 1/1.15, point(e));
  };
  svg.onkeydown = e => {
    if (e.key === "Escape") select(null);
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      select(e.target.closest("[data-rank]"));
    }
  };
  return {
    zoomBy: ratio => change(ratio, {x:svg.clientWidth/2, y:svg.clientHeight/2}),
    reset() { x = y = 0; zoom = 1; draw(); }
  };
}

// Both Scan and the standalone page provide one answer per render. All
// selection, zoom and resizing work locally, without additional chain reads.
export function bubbleMap(root, answer, signal, continueTrace) {
  const data = answer.data || {};
  const model = holderMap(data);
  const {wallets, clusters, links} = model;
  const other = wallets.filter(w => !w.cluster).length;
  const notes = sources(answer, ["Rank and share combine visible token accounts per wallet. Only observed transfers between displayed holders are drawn."]);
  if (!wallets.length) {
    root.innerHTML = `<p>${esc(answer.summary || "No holder wallets available.")}</p>${notes}`;
    return;
  }
  const indicators = (data.indicators || []).map(item => `<p>${esc(item.line)}
    ${(item.evidence || []).map(url => external(url, "Verify ↗")).join(" ")}</p>`).join("");
  root.innerHTML = `<div class="holder-map">
    <div class="map-tools">
      <span>${wallets.length} wallet${wallets.length === 1 ? "" : "s"} · ${clusters.length} cluster${clusters.length === 1 ? "" : "s"}</span>
      <button id="zoom-in" type="button" aria-label="Zoom in">+</button>
      <button id="zoom-out" type="button" aria-label="Zoom out">−</button>
      <button id="reset" type="button">Reset</button>
    </div>
    <svg class="bubble-plot" role="group" aria-label="Holders sized by supply and colored by funding cluster">
      <defs><radialGradient id="sheen" cx="33%" cy="24%" r="78%">
        <stop stop-color="white" stop-opacity=".23"/><stop offset=".5" stop-opacity="0"/>
        <stop offset="1" stop-color="#02091c" stop-opacity=".52"/>
      </radialGradient></defs>
      <g class="scene">
        ${links.map(() => "<line/>").join("")}
        ${wallets.map(w => `<g role="button" tabindex="0" data-rank="${w.rank}" aria-pressed="false"
          aria-label="Holder ${w.rank}, ${esc(short(w.id))}, ${esc(share(w.pct))}" style="color:${w.cluster?.color || neutral}">
          <circle fill="currentColor" fill-opacity=".78"/><circle fill="url(#sheen)" stroke="currentColor"/>
          <circle class="rim" fill="none"/></g>`).join("")}
      </g>
    </svg>
    <div class="map-hint">Tap a wallet · drag to pan · pinch or scroll to zoom</div>
    <div class="wallet-info" hidden></div>
    <div class="cluster-list">${clusters.map(clusterRow).join("")}
      <div class="unlinked">${other} wallet${other === 1 ? "" : "s"} without a known link</div>
    </div>
    <div class="trace-actions"></div>
    ${indicators ? `<details class="notes"><summary>Indicators</summary>${indicators}</details>` : ""}
    ${notes}</div>`;

  const svg = root.querySelector("svg");
  const nodes = [...svg.querySelectorAll("[data-rank]")];
  const rows = [...root.querySelectorAll(".cluster-row")];
  const lines = [...svg.querySelectorAll("line")];
  const info = root.querySelector(".wallet-info");
  let activeGroup;
  function highlight(wallet, group = wallet?.cluster) {
    activeGroup = group;
    lines.forEach((line, i) => {
      const related = group?.members.some(w => w.id === links[i].target);
      line.style.opacity = wallet || group ? (related ? ".9" : ".1") : "";
    });
    nodes.forEach((node, i) => {
      const w = wallets[i];
      node.classList.toggle("muted", !!(wallet || group) && w !== wallet && (!group || w.cluster !== group));
      node.classList.toggle("related", !!group && w.cluster === group);
      node.setAttribute("aria-pressed", w === wallet);
    });
    rows.forEach((row, i) => row.setAttribute("aria-pressed", clusters[i] === group));
    info.hidden = !wallet;
    info.innerHTML = wallet ? walletPanel(wallet) : "";
    if (wallet) {
      info.style.setProperty("--tint", group?.color || neutral);
      const copy = info.querySelector(".copy-wallet");
      copy.onclick = () => copyAddress(wallet.id, copy);
    }
  }
  const view = gestures(svg, node => highlight(node && wallets[Number(node.dataset.rank)-1]));
  rows.forEach((row, i) => row.onclick = () => {
    view.reset();
    highlight(null, activeGroup === clusters[i] && info.hidden ? null : clusters[i]);
  });
  root.querySelector("#zoom-in").onclick = () => view.zoomBy(1.25);
  root.querySelector("#zoom-out").onclick = () => view.zoomBy(.8);
  root.querySelector("#reset").onclick = () => { view.reset(); highlight(null); };

  function layout() {
    if (!svg.clientWidth || !svg.clientHeight) return;
    const positions = pack(model, svg.clientWidth, svg.clientHeight);
    nodes.forEach((node, i) => {
      const {x,y,r} = positions.get(wallets[i].id);
      node.setAttribute("transform", `translate(${x} ${y})`);
      for (const c of node.children) c.setAttribute("r", c.classList.contains("rim") ? r+1 : r);
    });
    lines.forEach((line, i) => {
      const {source,target} = links[i];
      const a = positions.get(source), b = positions.get(target);
      for (const [key,v] of Object.entries({x1:a.x,y1:a.y,x2:b.x,y2:b.y})) line.setAttribute(key, v);
    });
  }
  const observer = new ResizeObserver(layout);
  observer.observe(svg);
  const stop = () => observer.disconnect();
  signal.addEventListener("abort", stop, {once:true});
  if (continueTrace && answer.status === "incomplete") {
    const actions = root.querySelector(".trace-actions");
    actions.innerHTML = '<button type="button">Continue tracing</button><span role="status"></span>';
    const button = actions.querySelector("button"), status = actions.querySelector("span");
    button.onclick = async () => {
      button.disabled = true;
      status.textContent = "Tracing…";
      try {
        const next = await continueTrace();
        if (signal.aborted) return;
        if (!next.data?.holders?.length) throw new Error(next.summary || "No further data available.");
        stop();
        signal.removeEventListener("abort", stop);
        bubbleMap(root, next, signal, continueTrace);
      } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
      }
    };
  }
}
