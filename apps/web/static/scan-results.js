import { esc } from "./chain-ui.js?v=1221a";

export const short = a => a ? a.slice(0, 4) + "…" + a.slice(-4) : "—";
const number = n => n != null && n !== "" && Number.isFinite(Number(n));
const pct = n => number(n) ? Number(n).toFixed(2) + "%" : "—";
const amount = n => number(n) ? Number(n).toLocaleString("en-US", {notation:"compact", maximumSignificantDigits:4}) : "—";
const price = n => number(n) ? "$" + (n > 0 && n < 0.00001 ? Number(n).toExponential(3) :
  Number(n).toLocaleString("en-US", {maximumSignificantDigits:5})) : "—";
const money = n => number(n) ? "$" + amount(n) : "—";
const change = n => number(n) ? `<span class="${n < 0 ? 'risk' : 'ok'}">${n > 0 ? '+' : ''}${pct(n)}</span>` : "—";
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : "Time unknown";
function age(ms) {
  if (!ms) return "—";
  const minutes = Math.max(0, (Date.now() - ms) / 60000);
  return minutes < 60 ? Math.floor(minutes) + "m" : minutes < 1440 ? Math.floor(minutes / 60) + "h" : Math.floor(minutes / 1440) + "d";
}

export function external(url, text) {
  return /^https:\/\//i.test(url) ? `<a target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(text)}</a>` : esc(text);
}
const tx = (sig, text = "tx ↗") => sig ? external("https://solscan.io/tx/" + encodeURIComponent(sig), text) : "—";
const address = (a, label = short(a)) => a ? `<a title="${esc(a)}" href="/static/chain.html?q=${encodeURIComponent(a)}">${esc(label)}</a>` : "—";
const linkify = text => esc(text).replace(/\b[1-9A-HJ-NP-Za-km-z]{32,44}\b/g, a => address(a));
const list = rows => rows?.length ? `<ul>${rows.map(row => `<li>${row}</li>`).join("")}</ul>` : "";
function table(headers, rows) {
  if (!rows.length) return "";
  return `<div class="table-scroll"><table><thead><tr>${headers.map(h => `<th>${h}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
export function sources(a, extra = []) {
  const coverage = a.data?.coverage || {};
  const reasons = [...(coverage.reasons || []), ...(coverage.untraced_reasons || [])];
  const lines = [a.status, a.stale ? "Stale data" : a.cached ? "Cached" : "", a.coverage, a.period,
    a.metric_definition, a.source?.join(", "), a.observed_at_iso, a.verification,
    ...(a.limitations || []), ...extra, ...reasons.map(r => (r.owner || r.wallet || r.token_account) + " · " + r.reason)];
  return `<details class="notes"><summary>Coverage &amp; sources</summary>${list(lines.filter(Boolean).map(esc))}
    ${list(a.evidence?.map(e => external(e.link, e.note || short(e.ref) || e.kind)))}</details>`;
}
function summary(signals, top, pair) {
  const status = name => signals.find(s => s.name === name)?.status;
  const mint = status("mint_authority"), freeze = status("freeze_authority");
  const lines = [mint === "ok" ? "The mint authority is revoked, so no more tokens can be issued."
    : mint === "risk" ? "The mint authority can still issue more tokens." : "SLAB could not verify who can mint more tokens."];
  if (freeze === "risk") lines.push("The freeze authority can still freeze token accounts.");
  if (number(top)) lines.push(`The largest visible accounts hold ${pct(top)} of the supply.`);
  if (["risk","caution"].includes(status("liquidity"))) lines.push("Liquidity is thin, so a large trade could move the price sharply.");
  else if (!pair) lines.push("SLAB could not verify a trading pair.");
  else if (["caution","risk"].includes(status("pair_age"))) lines.push("This trading pair is less than a day old.");
  if (lines.length === 1) lines.push(freeze === "ok" ? "The freeze authority has also been revoked." : "Holder concentration is unknown.");
  return lines.join(" ");
}

export function card(mint, a, quick) {
  const {token_meta: meta = {}, signals = [], pair, top10_pct: top} = a.data;
  const p = pair || {};
  const count = kind => signals.filter(s => s.status === kind).length;
  const authority = key => ({risk:"Active", ok:"Revoked"})[signals.find(s => s.name === key)?.status] || "Unknown";
  const metrics = [["Price",price(p.price_usd)],["Market cap",money(p.market_cap)],["Liquidity",money(p.liquidity_usd)],
    ["Pair age",age(p.created)],["1h",change(p.change_1h)],["24h",change(p.change_24h)],
    ["Mint",authority("mint_authority")],["Freeze",authority("freeze_authority")],["Top 10",pct(top)]];
  const counts = [["risk","🚨"],["caution","⚠️"],["ok","✅"],["unknown","?"]];
  return `<div class="identity"><h1>${esc(meta.name || "Unknown token")} <span>${meta.symbol ? "$"+esc(meta.symbol) : ""}</span></h1>
    <button id="copy" title="${mint}">Copy mint</button></div>
    <div class="links"><span>${short(mint)}</span> ${external(p.url || "https://dexscreener.com/solana/"+mint, "DEX")} ·
    ${external("https://solscan.io/token/"+mint, "Solscan")} · ${external("https://birdeye.so/token/"+mint+"?chain=solana","Birdeye")}</div>
    <dl>${metrics.map(([k,v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
    <div class="counts">SLAB signals ${counts.map(([k,icon]) => `<span aria-label="${count(k)} ${k}">${icon} ${count(k)}</span>`).join("")}</div>
    <div class="meter">${counts.map(([k]) => `<i class="${k}" style="flex:${count(k)}"></i>`).join("")}</div>
    <p class="summary">${summary(signals, top, pair)}</p>
    <details class="notes"><summary>Signal details · ${count("risk")+count("caution")} flagged</summary>
    ${signals.map(s => `<p><b class="${esc(s.status)}">${esc(s.status)}</b> ${linkify(s.line)}
      ${(s.evidence || []).map(e => external(e.link, short(e.ref)+" ↗")).join(" ")}</p>`).join("")}
    ${quick ? '<button id="full-check">Check creator holdings and early funding</button>' : ""}${sources(a)}</details>`;
}

export function holders(data) {
  return table(["#", "Account owner", "Balance", "Supply"], (data.holders || []).map((h, i) =>
    [i+1, address(h.owner || h.token_account), amount(h.amount), pct(h.pct)]));
}

function historyRows(data) {
  return (data.holder_rows || []).map(h => `<div class="holder"><b>#${h.rank} ${address(h.address)}</b> · ${pct(h.pct)} of supply
    ${list(h.transactions.map(t => tx(t.signature, t.text + " ↗"))) || " · No decoded activity"}</div>`).join("");
}

export function answer(a) {
  const d = a.data || {};
  let extra = "";
  if (d.holder_rows?.length) extra = a.intent === "holder_history" ? historyRows(d) :
    holders({holders:d.holder_rows.map(r => ({owner:r.address, amount:r.balance, pct:r.pct}))});
  else if (d.holders?.length) extra = holders(d);
  if (d.pairs) extra += table(["DEX","Price","Liquidity","Vol 24h"], d.pairs.map(p =>
    [external(p.url, p.dex), price(p.price_usd), money(p.liquidity_usd), money(p.volume_h24)]));
  if (d.transactions) extra += transactions(d);
  return `<p class="summary">${linkify(a.summary)}</p>${d.holder_rows?.length ? "" : list(a.facts?.map(linkify))}
    ${extra}${a.hypotheses?.length ? "<h3>Possible explanations</h3>" + list(a.hypotheses.map(linkify)) : ""}`;
}

export function transactions(d) {
  return table(["When","Status","Transaction"], (d.transactions || []).map(t =>
    [esc(t.time), t.failed ? "Failed" : "Success", tx(t.signature, short(t.signature))]));
}
export function moves(d) {
  return table(["Wallet","Net change","Time"], (d.moves || []).map(m =>
    [address(m.wallet), (Number(m.delta) > 0 ? "+" : "") + amount(m.delta), tx(m.signature, m.time)]));
}
export function holdings(d) {
  if (d.holdings?.length === 0) return "No SPL token accounts found.";
  return table(["Token","Units"], (d.holdings || []).map(([mint, units]) =>
    [address(mint, d.token_metas?.[mint]?.symbol || short(mint)), amount(units)]));
}
export function relationships(d) {
  return table(["Wallet","SOL","Transfer"], (d.edges || []).map(e => {
    const sent = e.source === d.wallet;
    return [address(sent ? e.target : e.source), (sent ? "−" : "+") + amount(e.lamports / 1e9), tx(e.evidence?.ref, when(e.time))];
  }));
}
export function creator(d) {
  if (!d.creator) return "";
  const role = d.creation_confirmed === false ? "Oldest fee payer (creator unconfirmed)" : "Creation fee payer";
  return `<p>${role} · ${address(d.creator)} · ${esc(when(d.created_at))}</p>` +
    (table(["Other mint", "Created"], (d.other_mints || []).map(o => [address(o.mint), tx(o.signature, o.time)])) || "No other launches found in this sample.");
}

export function activity(history, launch) {
  const timeline = launch.data?.timeline || [];
  const top = history.data?.holder_rows || [];
  const early = new Map(timeline.map(r => [r.wallet, r]));
  const exits = timeline.filter(r => r.later_decreases?.length);
  const changes = exits.map(r => [address(r.wallet), pct(r.retained_pct),
    r.later_decreases.map(d => tx(d.signature, "−" + amount(d.amount) + " ↗")).join(" ")]);
  const rows = top.map(h => {
    const receipt = early.get(h.owner);
    const visible = history.data.holders.filter(r => r.owner === h.owner).reduce((sum, r) => sum + Number(r.amount), 0);
    return [address(h.address), pct(h.pct), receipt ? pct(100 * visible / Number(receipt.amount)) : "—"];
  });
  return (table(["Top owner","Supply now","Now vs first receipt"], rows) || answer(history)) +
    (top.length ? "<h3>Recent wallet activity</h3>" + historyRows(history.data) : "") +
    "<h3>Possible early exits</h3>" +
    (changes.length ? table(["Wallet","Kept","Decreases"], changes) + "<p>A decrease can also be a transfer.</p>"
      : timeline.length ? "No decreases seen in the launch sample." : "Early receipts unavailable.") +
    sources(history, [launch.coverage, ...(launch.limitations || []),
      "Supply is per account. Now vs first receipt compares the owner's visible balances to their first observed increase. Later inflows can take it above 100%.",
      "Kept is the net share of incoming tokens remaining at the end of the decoded launch window. A dash means no comparable data. Only identified swaps are described as sales."]);
}

const launchGraph = `<div class="graph-layout">
  <canvas aria-label="Interactive launch connections"></canvas>
  <aside>Select a wallet to inspect its activity and evidence.</aside></div>
  <div class="legend">🟣 Mint · 🔵 Wallet · Matching colors mark funding groups</div>`;

export function launch(a) {
  const rows = a.data.timeline || [];
  const flags = (a.data.signals || []).map(s => linkify(s.hypothesis) +
    `<details class="notes"><summary>Evidence (${s.evidence.length})</summary>` +
    s.evidence.map(e => tx(e.ref, short(e.ref)+" ↗")).join(" ") + "</details>");
  const first = table(["First receipt", "Amount", "Slot", "Flags"], rows.map(r => [
    address(r.wallet), tx(r.signature, amount(r.amount)+" ↗"), esc(r.slot), esc(r.flags.join(" · ")) || "—"]));
  return (first ? "<p>First receipts can include transfers. Same-slot activity alone cannot confirm a bundle.</p>" +
    first + list(flags) : "<p>"+linkify(a.summary)+"</p>") +
    (a.data.nodes?.length ? launchGraph : "") + sources(a, [...(a.facts || []), ...rows.map(r =>
      short(r.wallet) + " · " + when(r.time) + " · " + pct(r.pct_of_current_supply) + " of current supply")]);
}
