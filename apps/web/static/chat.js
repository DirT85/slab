const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const conversation = $("conversation");
const session = (() => {
  let value = localStorage.getItem("slab_chat_session");
  if (!value || !/^[A-Za-z0-9_-]{16,128}$/.test(value)) {
    // crypto.randomUUID only exists on https pages; getRandomValues works on plain http (Tailscale) too
    value = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("slab_chat_session", value);
  }
  return value;
})();
const scrollEnd = () => conversation.scrollTop = conversation.scrollHeight;
document.querySelectorAll(".example-prompts [data-prompt]").forEach((button) => button.addEventListener("click", () => {
  $("message").value = button.dataset.prompt;
  $("compose").requestSubmit();
}));
function addTurn(kind, label, content) {
  const turn = document.createElement("article");
  turn.className = `turn ${kind}`;
  const name = document.createElement("div"); name.className = "label"; name.textContent = label;
  const body = document.createElement("div"); body.className = "body";
  if (typeof content === "string") body.textContent = content;
  else body.appendChild(content);
  turn.append(name, body); conversation.appendChild(turn); scrollEnd();
  return {turn, body, name};
}
function list(title, values) {
  if (!values?.length) return "";
  return `<h3>${title}</h3><ul>${values.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
}
function compactAmount(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  for (const [limit, suffix] of [[1e9,"B"],[1e6,"M"],[1e3,"K"]]) if (Math.abs(number) >= limit) {
    const scaled = number / limit;
    return `${Math.abs(scaled) >= 1000 ? Math.round(scaled).toLocaleString() : Number(scaled.toPrecision(3))}${suffix}`;
  }
  return Number(number.toPrecision(3)).toString();
}
function renderChain(target, payload) {
  const a = payload.answer;
  const image = a.data?.token_meta?.image;
  const thumb = typeof image === "string" && image.startsWith("https://")
    ? `<img class="token-thumb" src="${esc(image)}" alt="" referrerpolicy="no-referrer" loading="lazy">` : "";
  target.name.textContent = payload.label;
  const rows = a.data?.holder_rows || [];
  const holderList = rows.length ? `<ol class="holder-list">${rows.map((row) => `<li>
    <div><strong>#${Number(row.rank)}</strong> <span class="holder-address" title="${esc(row.address)}">${esc(String(row.address || "").slice(0,4) + "…" + String(row.address || "").slice(-4))}</span>
    <span>${row.pct == null ? "share unknown" : `${Number(row.pct).toFixed(2)}%`}</span>
    <span>${esc(row.balance == null ? "balance unknown" : compactAmount(row.balance) + " tokens")}</span>${row.label ? `<span>${esc(row.label)}</span>` : ""}</div>
    ${(row.transactions || []).slice(0,3).map((tx, i) => `<div class="holder-tx">${esc(tx.text)}${i === 0 && tx.link ? ` · <a href="${esc(tx.link)}" target="_blank" rel="noopener">tx ↗</a>` : ""}</div>`).join("")}
    </li>`).join("")}</ol>` : "";
  target.body.innerHTML = `<div class="tool-status ${esc(a.status)}">${esc(a.status)} · ${esc(a.intent)}</div>
    <div class="chain-summary">${thumb}<div class="text">${esc(a.summary)}</div></div>${holderList}${rows.length ? "" : list("Facts", a.facts)}${list("Hypotheses", a.hypotheses)}
    <div class="source">Sources: ${esc((a.source || []).join(", ") || "unavailable")}</div>
    <div class="source">Coverage: ${esc(a.coverage || "not specified")}</div>${list("Limits", a.limitations)}
    ${(a.evidence || []).length ? `<h3>Evidence</h3><ul>${a.evidence.slice(0, 12).map((e) => `<li><a href="${esc(e.link)}" target="_blank" rel="noopener">${esc(e.note || e.ref)}</a></li>`).join("")}</ul>` : ""}`;
}
function renderModel(target, payload) {
  target.name.textContent = payload.label;
  const model = payload.model || {};
  target.body.innerHTML = `<div class="text">${esc(payload.text)}</div><div class="meta">${esc(model.id || "unregistered checkpoint")}
    ${model.params ? ` · ${Number(model.params).toLocaleString()} params` : ""}
    ${payload.source ? ` · looked up: ${esc(payload.source.title)} (${esc(payload.source.from)})` : ""}
    ${model.registry_link ? ` · <a href="${esc(model.registry_link)}" target="_blank" rel="noopener">On-chain registry ↗</a>` : " · not yet registered on-chain"}
    ${payload.tok_s ? ` · ${Number(payload.tok_s).toFixed(1)} tokens/s` : ""}</div>`;
}
$("compose").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("send").disabled) return;
  const message = $("message").value.trim();
  if (!message) return;
  addTurn("user", "You", message);
  $("message").value = "";
  const responseTurn = addTurn("assistant", "SLAB", "Thinking…");
  $("send").disabled = true;
  try {
    const response = await fetch("/chat", {method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({message, session})});
    const result = await response.json();
    if (!response.ok) throw Error(result.detail || `HTTP ${response.status}`);
    if (result.kind === "chain_tool") renderChain(responseTurn, result);
    else renderModel(responseTurn, result);
  } catch (error) { responseTurn.body.textContent = `Could not answer: ${error.message}`; }
  $("send").disabled = false; $("message").focus(); scrollEnd();
});
$("message").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); $("compose").requestSubmit(); }
});
