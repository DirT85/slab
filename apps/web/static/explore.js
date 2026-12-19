import { $, esc, usd, bytes, ago, get } from "./chain-ui.js?v=1221a";

function bars(canvas, values, color) {
  const c = canvas, ctx = c.getContext("2d"), dpr = devicePixelRatio || 1;
  c.width = c.clientWidth * dpr; c.height = c.clientHeight * dpr;
  ctx.clearRect(0, 0, c.width, c.height);
  if (!values.length) return;
  const max = Math.max(...values), w = c.width / values.length;
  ctx.fillStyle = color;
  values.forEach((v, i) => { const h = (v / max) * (c.height - 4); ctx.fillRect(i * w + 1, c.height - h, Math.max(1, w - 2), h); });
}

async function network() {
  try {
    const a = await get("/chain/network");
    $("n-tps").textContent = Math.round(a.data.tps_total).toLocaleString();
    $("n-nv").textContent = Math.round(a.data.tps_nonvote).toLocaleString();
    $("n-epoch").textContent = `${a.data.epoch.epoch} (${(a.data.epoch.slotIndex / a.data.epoch.slotsInEpoch * 100).toFixed(0)}%)`;
    $("n-slot").textContent = a.data.epoch.absoluteSlot.toLocaleString();
    $("net-meta").textContent = `— last ${Math.round(a.data.window_s / 60)} min · ${ago(a.observed_at_iso)}`;
    bars($("n-chart"), a.data.samples.slice().reverse().map((s) => s.tx / s.secs), "#8b5cf6");
  } catch (e) { $("net-meta").textContent = "— unavailable: " + e.message; }
}

async function dex() {
  try {
    const a = await get("/chain/dex-volume");
    if (a.status !== "ok") { $("dex-meta").textContent = "— " + a.summary; return; }
    $("d-y").textContent = usd(a.data.volume_usd);
    $("d-7").textContent = usd(a.data.last_7d.reduce((s, p) => s + p.usd, 0));
    $("dex-meta").textContent = `— DefiLlama (third-party) · ${ago(a.observed_at_iso)}`;
    bars($("d-chart"), a.data.last_7d.map((p) => p.usd), "#3b82f6");
  } catch (e) { $("dex-meta").textContent = "— unavailable: " + e.message; }
}

async function infra() {
  try {
    const d = await get("/chain/infrastructure");
    $("i-cost").textContent = "$" + d.external_costs_usd.today.toFixed(2);
    $("i-hit").textContent = d.cache.hit_rate == null ? "—" : (d.cache.hit_rate * 100).toFixed(0) + "%";
    $("i-tx").textContent = d.index.indexed_transactions.toLocaleString();
    $("i-range").textContent = d.index.earliest ? `${d.index.earliest.slice(0, 10)} → ${d.index.latest.slice(0, 10)}` : "—";
    $("i-db").textContent = bytes(d.index.db_bytes);
    $("i-disk").textContent = bytes(d.disk.free_bytes);
    if (d.helius) {
      const h = d.helius, a = h.account || {};
      $("helius-credits").textContent = `Helius SLAB allocation: ${h.remaining_daily.toLocaleString()} / ${h.allocated_daily.toLocaleString()} credits left today; ` +
        `${h.remaining_monthly.toLocaleString()} / ${h.allocated_monthly.toLocaleString()} this month. ` +
        (a.verified ? `Account-wide included balance: ${a.credits_remaining.toLocaleString()} credits.` : `Account-wide balance unverified: ${a.reason || "project usage unavailable"}.`);
      $("helius-warnings").textContent = (h.warnings || []).slice(-3).join(" · ");
      const ownerToken = localStorage.getItem("slab_owner_token") || "";
      if (ownerToken) {
        const ownerResponse = await fetch("/chain/credits/owner", {headers:{authorization:`Bearer ${ownerToken}`}});
        if (ownerResponse.ok) {
          const owner = await ownerResponse.json();
          $("helius-breakdown").hidden = false;
          $("helius-breakdown").querySelector("tbody").innerHTML = (owner.breakdown || []).map((x) =>
            `<tr><td>${esc(x.method)}</td><td>${esc(x.investigation)}</td><td>${x.requests}</td><td>${x.credits}</td></tr>`).join("");
        }
      }
    }
    $("providers").querySelector("tbody").innerHTML = d.providers.map((p) => {
      const dec = p.declaration, h = p.health || {}, u = p.usage_today || {};
      const dot = dec.enabled === false ? "off" : h.ok === false ? "bad" : h.ok ? "ok" : "";
      const st = dec.enabled === false ? "off (opt-in)" : h.ok === false ? "error" : h.ok ? `ok ${h.latency_ms ?? ""}ms` : "idle";
      return `<tr><td>${esc(dec.name)}</td><td><span class="dot ${dot}"></span>${st}</td><td>${esc(dec.pricing)}</td>
        <td>${u.calls_used ?? "—"}</td><td>${u.calls_left ?? "—"}</td><td>${esc(dec.freshness)}</td></tr>`;
    }).join("");
  } catch (e) { /* infra panel stays at — */ }
}

network(); dex(); infra();
setInterval(network, 60000); setInterval(infra, 15000); setInterval(dex, 30 * 60000);

const phone = matchMedia("(max-width: 720px)");
let launches = [];
let offset = 0;
let liveVisible = false;
let liveBusy = false;

function launchRow(row) {
  const mint = row.mint;
  const meta = row.token_meta || {};
  const token = meta.symbol || meta.name;
  const short = mint.slice(0, 5) + "…" + mint.slice(-5);
  const age = row.time ? ago(new Date(row.time * 1000).toISOString()) : "—";
  const signals = (row.signals || []).map(s =>
    `<li>${esc(s.kind.replaceAll("_", " "))} · ${esc(s.hypothesis)}</li>`).join("");
  const flags = (row.signals || []).map(s => s.kind.replaceAll("_", " ")).join(" · ");
  return `<div class="live-item">
    <a class="token" href="/static/chain.html?mint=${mint}" title="Scan ${mint}">
      <strong>${esc(token || short)}</strong>${token ? `<span class="dim">${short}</span>` : ""}
      <span class="analysis">${esc([row.analysis_status, flags].filter(Boolean).join(" · "))}</span>
    </a>
    <span class="dim">${age}</span>
    <details>
      <summary>Details</summary>
      <div class="identity">
        ${meta.image?.startsWith("https://") ? `<img width="32" height="32" loading="lazy" referrerpolicy="no-referrer" alt="" src="${esc(meta.image)}">` : ""}
        <div>${esc(meta.name || meta.symbol)}<div>${mint}</div><div>Creator · ${esc(row.creator || "unknown")}</div></div>
      </div>
      <div class="dim">${esc(row.analysis_status)} · ${esc(row.coverage || "early-buyer flags pending")}</div>
      ${signals ? `<ul>${signals}</ul>` : ""}
      <a href="/static/bubble.html?mint=${mint}">Bubble map ↗</a>
    </details>
  </div>`;
}

function renderLaunches() {
  const size = phone.matches ? 5 : 10;
  if (offset >= launches.length) offset = 0;
  const rows = launches.slice(offset, offset + size);
  $("live-list").innerHTML = rows.map(launchRow).join("") || "No new mints in this sample yet.";
  $("range").textContent = `${offset + 1}–${offset + rows.length} of ${launches.length}`;
  $("previous").disabled = offset === 0;
  $("more").disabled = offset + size >= launches.length;
  document.querySelector(".pager").hidden = launches.length <= size;
}
function movePage(direction) {
  offset += direction * (phone.matches ? 5 : 10);
  renderLaunches();
  if ($("live-launches-panel").getBoundingClientRect().top < 0) $("live-launches-panel").scrollIntoView();
}
$("more").onclick = () => movePage(1);
$("previous").onclick = () => movePage(-1);
phone.addEventListener("change", () => { offset = 0; renderLaunches(); });

async function refreshLive() {
  // Keep the sample stable while someone reads details or pages through older launches.
  if (!liveVisible || document.hidden || liveBusy || offset || $("live-list").querySelector("details[open]")) return;
  liveBusy = true;
  try {
    const data = await get("/chain/launches?limit=20");
    if (offset || $("live-list").querySelector("details[open]")) return;
    launches = data.launches.filter(row => /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(row.mint));
    $("live-status").textContent = `Public RPC sample · ${data.status}${data.reason ? " · " + data.reason : ""}`;
    $("live-coverage").textContent = data.coverage;
    renderLaunches();
  } catch (error) {
    $("live-status").textContent = "Live sample unavailable: " + error.message;
  } finally {
    liveBusy = false;
  }
}
new IntersectionObserver(entries => {
  liveVisible = entries.some(entry => entry.isIntersecting);
  if (liveVisible) refreshLive();
}).observe($("live-launches-panel"));
document.addEventListener("visibilitychange", refreshLive);
setInterval(refreshLive, 30000);
