"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ago = (ts, now) => { const s = Math.max(0, now - ts); return s < 90 ? `${Math.round(s)}s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : `${(s / 3600).toFixed(1)} h ago`; };
const NAMES = { "solana_docs:val": "Solana", "tinystories:val": "English (stories)" };
const nm = (k) => NAMES[k] || k;

function scores(evals, base) {
  return Object.entries(evals || {}).map(([k, v]) => {
    let d = "";
    if (base && base[k] != null) {
      const diff = v - base[k];
      d = ` <span class="${diff < 0 ? "down" : "up"}">(${diff < 0 ? "" : "+"}${diff.toFixed(3)})</span>`;
    }
    return `<span class="num">${esc(nm(k))}: <b>${v.toFixed(3)}</b>${d}</span>`;
  }).join("");
}

function curve(live, svgId = "curve") {
  const pts = live.loss_curve || [], vals = live.val_curve || [];
  const svg = $(svgId);
  if (pts.length < 2) { svg.innerHTML = ""; return; }
  const total = live.total_steps || pts[pts.length - 1].step;
  const ys = pts.map((p) => p.loss).concat(vals.map((v) => v.val_loss));
  const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const X = (s) => (s / total) * 296 + 2, Y = (l) => 86 - ((l - lo) / span) * 80;
  const line = pts.map((p, i) => `${i ? "L" : "M"}${X(p.step).toFixed(1)},${Y(p.loss).toFixed(1)}`).join("");
  const dots = vals.map((v) => `<circle cx="${X(v.step).toFixed(1)}" cy="${Y(v.val_loss).toFixed(1)}" r="2.6" fill="#58a6ff"><title>step ${v.step}: test ${v.val_loss}</title></circle>`).join("");
  svg.innerHTML = `<path d="${line}" fill="none" stroke="#3fb950" stroke-width="1.6" vector-effect="non-scaling-stroke"/>${dots}`;
}

async function load() {
  let d;
  try { d = await (await fetch("/learning", { cache: "no-store" })).json(); }
  catch { $("now-body").textContent = "Can't reach SLAB right now."; return; }
  const now = d.now, g = d.gpu || {};
  const live = d.live;
  const studying = live && live.active;
  let state = d.status ? esc(d.status) : null;
  if (state) {}
  else if (d.paused) state = `Paused: ${esc(d.pause_reason || "")}`;
  else if (studying) state = "Studying now";
  else if (d.pretrain && d.pretrain.active) state = "Big English training running";
  else {
    const last = (d.events || []).find((e) => /not safe to train|deferr|waiting|next cycle/i.test(e.message));
    state = last ? `Waiting — ${esc(last.message)}` : "Waiting for the next study session";
  }
  const next = d.status ? "" : d.next_run_at ? ` · next try ${new Date(d.next_run_at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "";
  $("now-body").innerHTML = `<div class="big">${state}</div>
    <div class="row hint"><span>GPU ${g.util_pct ?? g.utilization ?? "?"}% busy</span><span>${g.temp_c ?? g.temperature ?? "?"}°C</span>
    <span>${d.metrics ? `${d.metrics.cycles_completed} sessions · ${d.metrics.candidates_promoted} kept` : ""}</span><span>${next}</span></div>`;

  $("live").hidden = !live;
  if (live) {
    const pct = live.total_steps ? Math.min(100, (100 * live.step) / live.total_steps) : 0;
    $("bar-fill").style.width = pct.toFixed(1) + "%";
    $("live-text").innerHTML = `<div class="row"><span class="num"><b>${live.step ?? 0}</b> / ${live.total_steps ?? "?"} steps (${pct.toFixed(0)}%)</span>
      <span class="num">loss ${live.loss ?? "–"}</span><span class="num">${(live.tokens_per_s || 0).toLocaleString()} tokens/s</span>
      <span class="hint">${studying ? "live" : "lesson ended " + ago(now - live.updated_s_ago, now)}</span></div>`;
    curve(live);
  }

  const runs = d.pretrain_runs || (d.pretrain ? [d.pretrain] : []);
  $("pre").hidden = !runs.length;
  $("pre-runs").innerHTML = runs.map((pre, i) => {
    const pct = pre.total_steps ? Math.min(100, (100 * pre.step) / pre.total_steps) : 0;
    const st = pre.done ? "finished" : pre.active ? `about ${pre.eta_hours} h left` : `paused (last update ${ago(now - pre.updated_s_ago, now)})`;
    return `<div class="pre-run"><h3>${esc(pre.where || "")} <span class="hint">${esc(pre.run)}</span></h3>
      <div class="bar"><div style="width:${pct.toFixed(1)}%"></div></div>
      <div class="row"><span class="num"><b>${pct.toFixed(1)}%</b> · step ${pre.step.toLocaleString()} / ${(pre.total_steps || 0).toLocaleString()}</span>
      <span class="num">loss ${pre.loss}</span><span class="num">${((pre.tokens_seen || 0) / 1e9).toFixed(2)}B words read</span>
      <span class="num">${(pre.tokens_per_s || 0).toLocaleString()} words/s</span><span class="hint">${st}</span></div>
      <svg id="pre-curve-${i}" viewBox="0 0 300 90" preserveAspectRatio="none" aria-label="Pretraining loss"></svg></div>`;
  }).join("");
  runs.forEach((pre, i) => curve(pre, `pre-curve-${i}`));

  const m = d.material;
  if (m) {
    const piles = (m.piles || []).map((p) => `<div class="row"><span>${esc(p.name)}</span><span class="num"><b>${(p.study || 0).toLocaleString()}</b> to study${p.written ? ` · ${p.written.toLocaleString()} written` : ""}</span></div>`).join("");
    const writers = (m.writers || []).map((w) => `<div class="row"><span>${w.running ? "✍ writing" : "· idle"} — ${esc(w.name)}</span><span class="num hint">${w.running && w.per_hour ? `${Math.round(w.per_hour).toLocaleString()}/h` : ""}${w.paid_usd != null ? ` · $${w.paid_usd.toFixed(3)} spent` : ""}</span></div>`).join("");
    $("material-body").innerHTML = piles + `<h3 class="hint">Writers</h3>` + writers;
  }
  const a = d.accepted || {};
  $("accepted").innerHTML = `<div class="big">${esc(a.generation || "—")}</div>
    <div class="row">${scores(a.evals)}</div>
    <p class="hint">Test loss — lower is better.${a.promoted_at ? " Kept " + ago(a.promoted_at, now) + "." : ""}</p>`;

  $("cycles").innerHTML = (d.cycles || []).map((c) => {
    const r = c.recipe ? Object.entries(c.recipe).map(([k, v]) => `${k} ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · ") : "";
    return `<div class="cyc"><div class="row"><span class="pill ${esc(c.decision)}">${c.decision === "promote" ? "kept" : esc(c.decision || "?")}</span>
      <span class="hint">${c.completed_at ? ago(c.completed_at, now) : ""}</span></div>
      <div class="row">${scores(c.evals, c.baseline)}</div>
      ${c.decision !== "promote" && c.reason ? `<div class="hint">${esc(c.reason)}</div>` : ""}
      ${r ? `<div class="hint">recipe: ${esc(r)}</div>` : ""}</div>`;
  }).join("") || "<p class='hint'>No sessions yet.</p>";

  $("events").innerHTML = (d.events || []).map((e) =>
    `<li><time>${new Date(e.ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</time>${esc(e.message)}</li>`).join("");
}
load();
setInterval(load, 5000);
