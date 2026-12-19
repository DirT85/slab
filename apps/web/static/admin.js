const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const say = (t, bad) => { $("msg").innerHTML = `<span class="${bad ? "bad" : "ok"}">${esc(t)}</span>`; };

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || d.error || r.status);
  return d;
}

async function refresh() {
  let o;
  try { o = await api("/admin/overview"); } catch { $("panel").hidden = true; $("login").hidden = false; return; }
  if ($("panel").hidden) loadPlans(); // Do not overwrite edits during the overview poll.
  $("login").hidden = true; $("panel").hidden = false;
  $("brain").innerHTML = `<span class="k">brain:</span> ${esc(o.brain)}`;
  const l = o.lessons;
  $("lessons").innerHTML = `<div><span class="k">status:</span> ${l.paused ? '<span class="bad">paused</span>' : '<span class="ok">running</span>'}${l.in_progress ? ` · training: ${esc(l.in_progress)}` : ""}</div>` +
    l.recent.map((c) => `<div class="k">${esc(c.objective)} → ${esc(c.decision)} ${c.reason ? "· " + esc(c.reason).slice(0, 90) : ""}</div>`).join("");
  const f = o.public.funnel, s = o.public.stats || {};
  $("public").innerHTML = `<div><span class="k">status:</span> ${f.on ? `<span class="ok">PUBLIC</span> · <a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.url)}</a>` : "private (tailnet only)"}</div>` +
    `<div class="k">since restart: ${s.allowed || 0} served · ${s.rate_limited || 0} slowed down · ${s.blocked || 0} blocked</div>`;
  $("services").innerHTML = Object.entries(o.services).map(([k, v]) => `<div>${esc(k)}: <span class="${v === "active" ? "ok" : "bad"}">${esc(v)}</span></div>`).join("");
}

$("go").onclick = async () => {
  try { await api("/admin/login", {username: $("u").value, password: $("p").value}); $("p").value = ""; say("logged in"); refresh(); }
  catch (e) { say(e.message, true); }
};
$("p").addEventListener("keydown", (e) => { if (e.key === "Enter") $("go").click(); });
$("out").onclick = async () => { await api("/admin/logout", {}); say("logged out"); refresh(); };
$("pause").onclick = async () => { try { await api("/autonomy/pause", {reason: "admin page"}); say("lessons paused"); } catch (e) { say(e.message, true); } refresh(); };
$("resume").onclick = async () => { try { await api("/autonomy/resume", {}); say("lessons resumed"); } catch (e) { say(e.message, true); } refresh(); };
$("fon").onclick = async () => { if (!confirm("Make SLAB's chat, chain tools and on-chain page public on the internet?")) return;
  try { await api("/admin/funnel", {on: true}); say("public"); } catch (e) { say(e.message, true); } refresh(); };
$("foff").onclick = async () => { try { await api("/admin/funnel", {on: false}); say("private again"); } catch (e) { say(e.message, true); } refresh(); };
refresh(); setInterval(refresh, 15000);

async function loadPlans() {
  $("save-plans").disabled = true;
  $("plan-fields").replaceChildren();
  $("plan-status").textContent = "loading…";
  try {
    const {plans} = await api("/admin/plans");
    $("plan-fields").innerHTML = plans.map(p => `
      <fieldset data-id="${esc(p.id)}"><legend>${esc(p.id)}</legend>
        <label>label<input name="label" required maxlength="48" value="${esc(p.label)}"></label>
        <label>SOL<input name="sol" type="number" required min="0" max="100" step="any" value="${esc(p.sol)}"></label>
        <label>on<input name="enabled" type="checkbox" ${p.enabled === false ? "" : "checked"}></label>
      </fieldset>`).join("");
    $("save-plans").disabled = false;
    $("plan-status").textContent = "";
  } catch (e) { $("plan-status").textContent = e.message; }
}

$("plans").onsubmit = async event => {
  event.preventDefault();
  const plans = [...$("plan-fields").querySelectorAll("fieldset")].map(row => ({
    id: row.dataset.id, label: row.elements.label.value.trim(),
    sol: row.elements.sol.valueAsNumber, enabled: row.elements.enabled.checked
  }));
  if (plans.some(p => !p.label || !(p.sol > 0 && p.sol <= 100))) {
    $("plan-status").textContent = "Enter a label and a price above 0 and up to 100 SOL.";
    return;
  }
  $("save-plans").disabled = true;
  try {
    await api("/admin/plans", {plans});
    $("plan-status").textContent = "plans saved";
  } catch (e) { $("plan-status").textContent = e.message; }
  finally { $("save-plans").disabled = false; }
};
