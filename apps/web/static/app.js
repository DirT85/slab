const $ = (id) => document.getElementById(id);

// ---- health (real functional checks) ----
async function refreshHealth() {
  try {
    const h = await (await fetch("/health")).json();
    const el = $("health");
    const nOk = Object.values(h.checks || {}).filter(v => v.ok).length;
    const nTot = Object.keys(h.checks || {}).length;
    el.textContent = `${h.ok ? "ok" : "degraded"} · ${nOk}/${nTot} checks ok`;
    el.className = "health " + (h.ok ? "ok" : "bad");
    if (h.checks.nvml_gpu) $("g-name").textContent = h.checks.nvml_gpu.name || "n/a";
  } catch { $("health").textContent = "API unreachable"; $("health").className = "health bad"; }
}

// ---- status / GPU poll ----
async function refreshStatus() {
  try {
    const s = await (await fetch("/status")).json();
    const m = s.checkpoint_meta || {};
    $("st-gen").textContent = s.generation || m.generation || "—";
    $("st-params").textContent = m.num_params ? m.num_params.toLocaleString() : "—";
    $("st-step").textContent = s.step != null ? s.step : (m.step ?? "—");
    $("st-loss").textContent = s.train_loss != null ? s.train_loss.toFixed(3) : "—";
    $("st-val").textContent = s.val_loss != null ? s.val_loss.toFixed(3) : "—";
    $("st-tokens").textContent = s.tokens != null ? s.tokens.toLocaleString() : (m.tokens_seen ? m.tokens_seen.toLocaleString() : "—");
    const g = s.gpu || {};
    if (g.available) {
      $("g-util").textContent = g.util_pct != null ? g.util_pct + " %" : "n/a";
      $("g-temp").textContent = g.temp_c != null ? g.temp_c + " °C" : "n/a";
      $("g-power").textContent = g.power_w != null ? g.power_w.toFixed(1) + " W" : "n/a";
      $("g-vram").textContent = g.vram_used_mb && g.vram_total_mb ? `${Math.round(g.vram_used_mb)} / ${Math.round(g.vram_total_mb)} MB` : "n/a";
    }
  } catch {}
}

// ---- loss chart (real recorded values only) ----
const series = { train: [], val: [] };
function drawChart() {
  const c = $("loss-chart"), ctx = c.getContext("2d");
  const W = c.width, H = c.height;
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "#1c2030"; ctx.beginPath(); ctx.moveTo(0, H - 1); ctx.lineTo(W, H - 1); ctx.stroke();
  const all = [...series.train, ...series.val].map(p => p.y);
  if (!all.length) { ctx.fillStyle = "#7a8199"; ctx.fillText("no data yet — start training", 10, 20); return; }
  const xs = [...series.train, ...series.val].map(p => p.x);
  const x0 = Math.min(...xs), x1 = Math.max(...x0 + 1, ...xs);
  const y0 = Math.min(...all) * 0.95, y1 = Math.max(...all) * 1.05;
  const px = x => ((x - x0) / (x1 - x0)) * (W - 20) + 10;
  const py = y => H - 10 - ((y - y0) / (y1 - y0)) * (H - 25);
  for (const [pts, color] of [[series.train, "#3b82f6"], [series.val, "#10b981"]]) {
    if (pts.length < 2) continue;
    ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.beginPath();
    pts.forEach((p, i) => i ? ctx.lineTo(px(p.x), py(p.y)) : ctx.moveTo(px(p.x), py(p.y)));
    ctx.stroke();
  }
  ctx.fillStyle = "#3b82f6"; ctx.fillText("train", W - 90, 14);
  ctx.fillStyle = "#10b981"; ctx.fillText("val", W - 45, 14);
}
async function refreshHistory() {
  try {
    const h = await (await fetch("/history?limit=200")).json();
    series.train = []; series.val = [];
    for (const r of h) {
      if (r.train_loss != null && r.is_train) series.train.push({ x: r.step, y: r.train_loss });
      if (r.val_loss != null) series.val.push({ x: r.step, y: r.val_loss });
    }
    drawChart();
  } catch {}
}

// ---- SSE live events ----
function addEvent(e) {
  const li = document.createElement("li");
  li.className = e.severity;
  const ts = new Date(e.ts * 1000).toLocaleTimeString();
  li.innerHTML = `<span class="ts">${ts}</span><span class="cat">${e.category}</span><span>${e.message}</span>`;
  $("events").prepend(li);
  while ($("events").children.length > 200) $("events").lastChild.remove();
}
function connectSSE() {
  const es = new EventSource("/events");
  es.onopen = () => { $("sse-state").textContent = "live (SSE)"; };
  es.onerror = () => { $("sse-state").textContent = "reconnecting…"; };
  es.onmessage = (m) => { addEvent(JSON.parse(m.data)); refreshHistory(); };
}

// ---- chat ----
$("chat-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const text = $("chat-in").value.trim();
  if (!text) return;
  const log = $("chat-log");
  const u = document.createElement("div"); u.className = "msg user"; u.textContent = text; log.appendChild(u);
  const m = document.createElement("div"); m.className = "msg model"; m.textContent = "…"; log.appendChild(m);
  $("chat-in").value = "";
  try {
    const r = await fetch("/generate", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ prompt: text, max_new_tokens: 120, temperature: 0.8 }) });
    const d = await r.json();
    m.textContent = d.text || JSON.stringify(d);
    $("chat-stats").textContent = d.tok_s ? `${d.tok_s.toFixed(0)} tok/s · ttft ${(d.ttft_s * 1000).toFixed(0)} ms · step ${d.model_step}` : "";
  } catch (e) { m.textContent = "error: " + e; }
  log.scrollTop = log.scrollHeight;
});

// ---- train controls ----
async function ctl(path, msg) {
  const token = localStorage.getItem("slab_owner_token") || "";
  $("ctl-msg").textContent = msg;
  try {
    const r = await fetch(path, { method: "POST", headers: { authorization: "Bearer " + token } });
    const d = await r.json();
    $("ctl-msg").textContent = JSON.stringify(d);
  } catch (e) { $("ctl-msg").textContent = String(e); }
}
$("btn-start").onclick = () => ctl("/train/start", "starting…");
$("btn-stop").onclick = () => ctl("/train/stop", "stopping…");

refreshHealth(); refreshStatus(); refreshHistory(); connectSSE();
setInterval(refreshHealth, 5000);
setInterval(refreshStatus, 2000);