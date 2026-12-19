import { $, esc, get, copyAddress } from "./chain-ui.js?v=1221a";
import { bubbleMap } from "./bubble-map.js?v=1221a";
import { fundingGraph } from "./forensics.js?v=1221a";
import * as view from "./scan-results.js?v=1221a";

const address = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;
const question = q => "/chain/ask?q=" + encodeURIComponent(q);
const recentsKey = "slab.recentScans";
const result = $("result");
let active;

function recent(value) {
  let saved = [];
  try {
    const items = JSON.parse(localStorage.getItem(recentsKey));
    if (Array.isArray(items)) saved = items.filter(s => typeof s === "string" && s.length <= 500).slice(0, 6);
    if (value) {
      saved = [value, ...saved.filter(s => s !== value)].slice(0, 6);
      localStorage.setItem(recentsKey, JSON.stringify(saved));
    }
  } catch { /* Private browsing may disable local storage. */ }
  const root = $("recent");
  root.hidden = !saved.length;
  root.replaceChildren("Recent scans");
  for (const item of saved) {
    const chip = document.createElement("button");
    chip.textContent = address.test(item) || item.length >= 87 ? view.short(item) : item;
    chip.title = item;
    chip.onclick = () => scan(item);
    root.append(chip);
  }
}

// Native toggles keep loaded data and the interactive maps intact across reopenings.
function section(id, title, signal, populate, subtitle = "") {
  const panel = document.createElement("details");
  panel.className = "section";
  panel.id = id;
  panel.innerHTML = `<summary>${esc(title)}${subtitle ? `<small>${esc(subtitle)}</small>` : ""}</summary><div class="content" aria-live="polite"></div>`;
  result.append(panel);
  const body = panel.lastElementChild;
  let started = false;
  async function load() {
    started = true;
    body.textContent = "Reading the chain…";
    try {
      await populate(body, load);
    } catch (error) {
      if (signal.aborted) return;
      body.innerHTML = `${esc(error.message)} <button>Retry</button>`;
      body.querySelector("button").onclick = load;
    }
  }
  panel.ontoggle = () => {
    if (panel.open && !started && !signal.aborted) load();
  };
}

function simpleSection(id, title, path, signal, format, extra) {
  section(id, title, signal, async body => {
    const a = await get(path, signal);
    body.innerHTML = (format?.(a.data || {}) || view.answer(a)) + view.sources(a, extra);
  });
}

function wallet(key, info, signal) {
  const label = {wallet:"Wallet", account:"Account", program:"Program", token_account:"Token account", empty:"No active account"}[info.kind];
  const balance = info.lamports == null ? "Balance unavailable" :
    (info.lamports / 1e9).toLocaleString("en-US", {maximumFractionDigits:9}) + " SOL";
  result.innerHTML = `<article class="card"><div class="identity"><h1>${label}</h1><strong>${balance}</strong></div>
    ${view.external("https://solscan.io/account/"+key, key+" ↗")}</article>`;
  const path = "/chain/wallet/" + key;
  simpleSection("tokens", "Tokens held", question("biggest holdings " + key), signal, view.holdings,
    ["Five largest SPL token balances by units. Token-2022 accounts are excluded."]);
  simpleSection("funding", "First SOL funding", path+"/funding", signal);
  simpleSection("relationships", "Linked wallets", path+"/relationships", signal, view.relationships);
  simpleSection("history", "Recent activity", path, signal, view.transactions);
}

function token(mint, signal) {
  const tokenPath = "/chain/token/" + mint;
  const card = document.createElement("article");
  card.className = "card";
  result.append(card);
  async function check(quick) {
    card.textContent = "Checking signals…";
    try {
      const a = await get(tokenPath + "/rug-check" + (quick ? "?quick=true" : ""), signal);
      if (signal.aborted) return;
      card.innerHTML = view.card(mint, a, quick);
      $("copy").onclick = event => copyAddress(mint, event.currentTarget);
      if (quick) $("full-check").onclick = () => check(false);
    } catch (error) {
      card.innerHTML = `${esc(error.message)} <button>Retry check</button>`;
      card.querySelector("button").onclick = () => check(quick);
    }
  }
  check(true);

  const follow = document.createElement("div");
  follow.className = "chips";
  result.append(follow);
  for (const [label, id] of [["who's the dev?", "creator"], ["first buyers?", "launch"],
    ["is it bundled?", "launch"], ["top holders selling?", "activity"]]) {
    const chip = document.createElement("button");
    chip.textContent = label;
    chip.onclick = () => {
      $(id).open = true;
      $(id).scrollIntoView({block:"start"});
    };
    follow.append(chip);
  }
  simpleSection("holders", "Top holders", question("top 20 holders "+mint), signal, view.holders);
  section("bubble", "Bubble map", signal, async body => {
    const trace = () => get("/chain/graph/" + mint, signal);
    const answer = await trace();
    if (!signal.aborted) bubbleMap(body, answer, signal, trace);
  }, "holders & funding connections");

  // Both panels consume the same launch pass. Only a user click advances the index.
  let launchRequest, history, activityBody, firstN = 150;
  function launch() {
    const windowQuery = firstN === 150 ? "" : "?first_n_tx=" + firstN;
    launchRequest ??= get("/chain/launch/"+mint+windowQuery, signal).catch(error => {
      launchRequest = null;
      throw error;
    });
    return launchRequest;
  }
  simpleSection("moves", "Recent moves / transfers", tokenPath+"/moves", signal, view.moves);
  section("activity", "Top-holder activity since buying", signal, async body => {
    const [recentHistory, early] = await Promise.all([
      get(question("top 5 holders activity "+mint), signal), launch()
    ]);
    history = recentHistory;
    activityBody = body;
    body.innerHTML = view.activity(history, early);
  });
  let stopLaunchGraph;
  section("launch", "Launch & first buyers", signal, async (body, reload) => {
    stopLaunchGraph?.();
    const a = await launch();
    if (signal.aborted) return;
    body.innerHTML = view.launch(a);
    if (body.querySelector("canvas")) stopLaunchGraph = fundingGraph(body, a, signal);
    if (activityBody) activityBody.innerHTML = view.activity(history, a);
    const label = document.createElement("label");
    const size = document.createElement("select");
    const button = document.createElement("button");
    for (let n = 1; n <= 150; n++) size.add(new Option(n, n));
    size.value = firstN;
    label.append("First transactions ", size);
    size.onchange = () => {
      const changed = Number(size.value) !== firstN;
      button.disabled = !changed && a.status !== "incomplete";
      button.textContent = changed ? "Trace window" : "Dig deeper";
    };
    size.onchange();
    button.onclick = () => {
      firstN = Number(size.value);
      launchRequest = null;
      reload();
    };
    body.prepend(label, " ", button);
  });
  simpleSection("creator", "Creator / dev wallet & other launches", question("who created "+mint), signal, view.creator);
}

async function scan(input) {
  const value = input.trim();
  active?.abort();
  active = new AbortController();
  const {signal} = active;
  result.replaceChildren();
  $("scan-input").value = value;
  if (value.length < 2 || value.length > 500) {
    $("status").textContent = "Enter between 2 and 500 characters.";
    return;
  }
  history.replaceState(null, "", "?q=" + encodeURIComponent(value));
  recent(value);
  $("status").textContent = "Looking it up…";
  try {
    if (address.test(value)) {
      const info = await get("/chain/account/"+value, signal);
      if (signal.aborted) return;
      if (info.kind === "mint" || info.supply != null) token(value, signal);
      else wallet(value, info, signal);
    } else {
      // Signatures also use ask until there is a dedicated transaction summary route.
      const a = await get(question(value), signal);
      if (signal.aborted) return;
      result.innerHTML = `<article class="card">${view.answer(a)}${view.sources(a)}</article>`;
    }
    $("status").textContent = "";
  } catch (error) {
    if (!signal.aborted) $("status").textContent = error.message;
  }
}

$("scan-form").onsubmit = event => {
  event.preventDefault();
  scan($("scan-input").value);
};
const params = new URLSearchParams(location.search);
const initial = params.get("q") || params.get("mint");
if (initial) scan(initial);
else {
  recent();
  get("/chain/examples").then(({questions}) => {
    if (active) return;
    const examples = document.createElement("div");
    examples.className = "chips";
    for (const q of questions.filter(q => !q.includes("<"))) {
      const button = document.createElement("button");
      button.textContent = q;
      button.onclick = () => scan(q);
      examples.append(button);
    }
    result.append(examples);
  }).catch(() => {});
}
