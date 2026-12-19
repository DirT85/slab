/* The proof and the upload log are independent read-only snapshots. */
import { $, esc, get, copyAddress } from "./chain-ui.js?v=1221a";

const short = (a) => (a ? a.slice(0, 6) + "…" + a.slice(-4) : "—");
const acct = (a) => (a ? `<a href="https://explorer.solana.com/address/${esc(a)}?cluster=devnet" target="_blank" rel="noopener">${esc(short(a))}</a>` : "—");
const mb = (n) => (n == null ? "—" : (n / 1e6).toFixed(n < 1e6 ? 3 : 1) + " MB");
let current = null, selected = null, lastTest = null;

function eta(u) {
  if (!u.started_at || !u.pieces_done || u.status === "done") return null;
  const rate = u.pieces_done / Math.max(1, u.updated_at - u.started_at);
  const left = (u.pieces_total - u.pieces_done) / rate;
  if (!isFinite(left)) return null;
  const h = Math.floor(left / 3600), m = Math.round((left % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m`;
}

function renderStatus(u) {
  if (!u) {
    let t = "brain      <b>not uploaded yet</b>\nnetwork    solana devnet\n\n<span class=\"dim\">SLAB is still learning to chat; its brain goes on-chain once it can answer simple questions.</span>";
    if (lastTest) t += `\n\n<span class="dim">last test upload: ${esc(lastTest.generation)} · ${lastTest.pieces_done.toLocaleString()} of ${lastTest.pieces_total.toLocaleString()} pieces · ${lastTest.status === "done" ? "passed ✓" : esc(lastTest.status)}</span>` + (lastTest.manifest_address ? ` ${acct(lastTest.manifest_address)}` : "");
    $("status").innerHTML = t;
    $("progress").hidden = true; $("progress-txt").textContent = ""; $("grid").innerHTML = "";
    return;
  }
  const pct = u.pieces_total ? (100 * u.pieces_done / u.pieces_total) : 0;
  const st = u.status === "done" ? "<b>on solana ✓</b>" : u.status === "error" ? `<span class="warn">error</span>` : "<b>uploading…</b>";
  const lines = [
    `brain      <b>${esc(u.generation || "SLAB")}</b>`,
    `status     ${st}`,
    `network    solana devnet`,
    `pieces     <b>${u.pieces_done.toLocaleString()}</b> of ${u.pieces_total.toLocaleString()}` + (u.pieces_sent ? ` <span class="dim">(+${u.pieces_sent} waiting)</span>` : ""),
    `bytes      ${mb(u.bytes_done)} of ${mb(u.blob_size)}`,
    `sol spent  ${u.spent_sol == null ? "—" : u.spent_sol.toFixed(6) + " devnet SOL"}`,
  ];
  const e = eta(u); if (e) lines.push(`time left  ~${e}`);
  lines.push(`anchor     ${acct(u.anchor)}`);
  if (u.manifest_address) lines.push(`map        ${acct(u.manifest_address)}`);
  if (u.last_error && u.status !== "done") lines.push(`<span class="warn">last error ${esc(u.last_error)}</span>`);
  $("status").innerHTML = lines.join("\n");
  $("progress").hidden = false;
  $("progress").querySelector(".fill").style.width = pct.toFixed(2) + "%";
  $("progress-txt").textContent = `${pct.toFixed(pct < 10 ? 2 : 1)}% of SLAB's brain is on solana`;
}

function renderGrid(u) {
  const grid = $("grid");
  if (!u) return;
  if (grid.children.length !== u.bins.length) {
    grid.innerHTML = "";
    u.bins.forEach((_, i) => {
      const b = document.createElement("button");
      b.setAttribute("role", "listitem");
      b.addEventListener("click", () => { selected = i; showDetail(); paintSel(); });
      grid.appendChild(b);
    });
  }
  u.bins.forEach((bin, i) => {
    const el = grid.children[i];
    el.className = "";
    el.style.removeProperty("--p");
    if (bin.done >= bin.size) el.classList.add("s2");
    else if (bin.done > 0) { el.classList.add("part"); el.style.setProperty("--p", Math.round(100 * bin.done / bin.size) + "%"); }
    else if (bin.sent > 0) el.classList.add("s1");
    el.title = `pieces ${bin.from}–${bin.to}`;
    el.setAttribute("aria-label", `pieces ${bin.from} to ${bin.to}: ${bin.done} of ${bin.size} on solana`);
  });
  paintSel();
}

function paintSel() {
  [...$("grid").children].forEach((el, i) => el.classList.toggle("sel", i === selected));
}

function showDetail() {
  if (!current || selected == null) return;
  const bin = current.bins[selected];
  if (!bin) return;
  const range = bin.from === bin.to ? `piece ${bin.from}` : `pieces ${bin.from}–${bin.to}`;
  const bytes = current.piece_size ? ` (~${mb(bin.size * current.piece_size)})` : "";
  let s = `${range}${bytes}\n${bin.done} of ${bin.size} on solana` + (bin.sent ? `, ${bin.sent} waiting` : "");
  if (bin.link) s += `\nfirst tx: <a href="${esc(bin.link)}" target="_blank" rel="noopener">${esc(short(bin.sig))} ↗</a>`;
  $("detail").innerHTML = s;
}

async function poll() {
  try {
    const r = await fetch("/ledger/status", { cache: "no-store" });
    const d = await r.json();
    const ups = d.uploads || [];
    current = ups.find((u) => !u.test) || null;
    lastTest = ups.find((u) => u.test) || null;
    renderStatus(current); renderGrid(current); showDetail();
  } catch (e) {
    $("status").innerHTML = `<span class="warn">can't reach SLAB (${esc(e.message)})</span>`;
  }
}


let ready = false, sending = false, lastProof = "";
function chatState() {
  $("term-in").disabled = $("term-send").disabled = !ready || sending;
  $("term-in").placeholder = ready ? "Ask the rebuilt brain…" : "Waiting for verification…";
  $("term-send").textContent = sending ? "…" : "Send";
}

function duration(seconds) {
  const s = Math.round(seconds);
  return s < 60 ? `${s}s` : `${Math.floor(s/60)}m ${s%60}s`;
}

function copyBox(label, value, hash = false) {
  const display = hash ? value.slice(0, 12) + "…" + value.slice(-8) : value;
  return `<div class="copy-row"><span>${label}</span><code>${esc(display)}</code>
    <button type="button" data-copy="${esc(value)}" aria-label="Copy ${label}">Copy</button></div>`;
}

function proofMarkup(p) {
  if (p.status === "pending") {
    return "<p>When the upload finishes, SLAB's brain will be pulled straight off Solana and checked.</p>";
  }
  const read = (p.pieces_read ?? 0).toLocaleString("en-US");
  if (p.status === "running") {
    const percent = Math.min(100, 100 * p.pieces_read / Math.max(1, p.pieces_total));
    return `<div class="rebuilding"><b>Rebuilding · ${percent.toFixed(1)}%</b>
      <span>${Math.round(p.pieces_per_second || 0)} pieces/s</span></div>
      <div class="progress" role="progressbar" aria-label="Rebuild" aria-valuenow="${Math.round(percent)}">
        <div class="fill" style="width:${percent}%"></div></div>
      <p>${read} of ${p.pieces_total.toLocaleString("en-US")} pieces read</p>`;
  }
  const different = p.sha256_got && p.sha256_expected !== p.sha256_got;
  const failed = different || (p.status === "done" && !p.match);
  if (!ready && !failed) return '<p class="bad">Rebuild could not be verified. Chat is unavailable.</p>';
  const command = `scripts/slab ledger-fetch ${p.manifest_address} --rpc helius --out brain/`;
  return `<div class="match ${ready ? "ok" : "bad"}">${ready ? "✅ Fingerprint matches" : "❌ Fingerprint mismatch"}</div>
    <div class="proof-stats">${esc(p.generation)} · ${read} pieces · ${ready ? "rebuilt in" : "checked in"} ${duration(p.seconds)}</div>
    <div class="hashes">${copyBox("Expected SHA-256", p.sha256_expected, true)}
      ${p.sha256_got ? copyBox("Got SHA-256", p.sha256_got, true) : ""}</div>
    <div class="proof-links">Manifest ${acct(p.manifest_address)} · Registry ${acct(p.registry_address)}</div>
    ${copyBox("Rebuild it yourself", command)}`;
}

async function pollProof() {
  try {
    const p = await get("/ledger/rebuild");
    const key = JSON.stringify(p);
    if (lastProof === key) return;
    ready = p.status === "done" && p.match === true && !!p.sha256_got && p.sha256_got === p.sha256_expected;
    $("proof").innerHTML = proofMarkup(p);
    lastProof = key;
  } catch {
    ready = false;
    lastProof = "";
    $("proof").textContent = "Rebuild status unavailable. Retrying…";
  }
  chatState();
}

$("proof").onclick = event => {
  const button = event.target.closest("button[data-copy]");
  if (button) copyAddress(button.dataset.copy, button);
};

function line(kind, text) {
  const row = document.createElement("div");
  row.className = kind;
  row.textContent = text;
  $("term-out").append(row);
  $("term-out").scrollTop = $("term-out").scrollHeight;
}

$("term-form").onsubmit = async event => {
  event.preventDefault();
  const message = $("term-in").value.trim();
  if (!message || !ready || sending) return;
  sending = true;
  chatState();
  line("you", "> " + message);
  $("term-in").value = "";
  try {
    const r = await fetch("/chat/onchain", {method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({message})});
    const d = await r.json();
    if (r.ok) {
      line("slab", d.text || "No tokens returned.");
      line("dim", d.label);
    } else line("bad", d.detail || d.error || "The rebuilt brain is unavailable.");
  } catch {
    line("bad", "Could not reach the rebuilt brain. Try again.");
  } finally {
    sending = false;
    chatState();
    $("term-in").focus();
  }
};

async function refresh() {
  await Promise.all([poll(), pollProof()]);
  setTimeout(refresh, 5000);
}
refresh();
