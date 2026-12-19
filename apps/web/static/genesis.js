/* SLAB Genesis: direct devnet reads, local verification, and CPU browser inference. */
(function (root) {
  "use strict";
  const RPC = "https://api.devnet.solana.com";
  const RECORD_PROGRAM = "recr1L3PCGKLbckBqMNcJhuuyU1zgo8nBhfLVsJNwr5";
  const HEADER = 33;
  const f32 = Math.fround;

  function bytesFromBase64(s) {
    if (typeof atob !== "undefined") return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
    return Uint8Array.from(Buffer.from(s, "base64"));
  }
  function canonical(value) {
    if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
    if (value && typeof value === "object") return "{" + Object.keys(value).sort().map((k) => JSON.stringify(k) + ":" + canonical(value[k])).join(",") + "}";
    return JSON.stringify(value);
  }
  async function sha256(bytes) {
    const subtle = root.crypto?.subtle || (typeof require === "function" ? require("node:crypto").webcrypto.subtle : null);
    if (!subtle) throw Error("WebCrypto SHA-256 is unavailable");
    const hash = await subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  async function rpc(method, params) {
    const response = await fetch(RPC, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }) });
    if (!response.ok) throw Error(`Devnet RPC HTTP ${response.status}`);
    const json = await response.json();
    if (json.error) throw Error(`Devnet RPC: ${json.error.message}`);
    return json.result;
  }
  async function accounts(addresses) {
    const result = await rpc("getMultipleAccounts", [addresses, { encoding: "base64", commitment: "confirmed" }]);
    if (!result.value || result.value.length !== addresses.length) throw Error("Incomplete devnet account response");
    return result.value.map((value, i) => {
      if (!value) throw Error(`Missing devnet account ${addresses[i]}`);
      if (value.owner !== RECORD_PROGRAM) throw Error(`Unexpected owner: ${addresses[i]}`);
      const raw = bytesFromBase64(value.data[0]);
      if (raw.length < HEADER || raw[0] !== 1 || raw.slice(1, HEADER).some((b) => b !== 0))
        throw Error(`Unsealed or invalid Record: ${addresses[i]}`);
      return { payload: raw.slice(HEADER), lamports: value.lamports };
    });
  }
  async function loadFromDevnet(registryAddress, manifestAddress, onProgress = () => {}) {
    onProgress("Reading registry and manifest from devnet…");
    const [registryAccount, manifestAccount] = await accounts([registryAddress, manifestAddress]);
    const registry = JSON.parse(new TextDecoder().decode(registryAccount.payload));
    const manifest = JSON.parse(new TextDecoder().decode(manifestAccount.payload));
    if (registry.format !== "slab-generation-v1" || registry.storage_provider !== "solana-native" ||
        registry.locator !== manifestAddress || registry.sha256 !== manifest.blob_sha256)
      throw Error("Registry does not match manifest");
    if (manifest.format !== "slab-int8-v1" || !Array.isArray(manifest.chunks) || !manifest.chunks.length)
      throw Error("Unsupported manifest");
    onProgress(`Reading ${manifest.chunks.length} weight records from devnet…`);
    const chunks = await accounts(manifest.chunks.map((c) => c.address));
    const size = chunks.reduce((n, c) => n + c.payload.length, 0);
    const blob = new Uint8Array(size);
    let offset = 0;
    for (let i = 0; i < chunks.length; i++) {
      const piece = chunks[i].payload, expected = manifest.chunks[i];
      if (piece.length !== expected.size || await sha256(piece) !== expected.sha256)
        throw Error(`Weight chunk ${i + 1} failed SHA-256 verification`);
      blob.set(piece, offset); offset += piece.length;
    }
    await verifyBlob(blob, manifest);
    onProgress("Hashes verified. Weights loaded into this browser.");
    return { model: fromBlob(blob, manifest), manifest, registry,
      rentLamports: chunks.reduce((n, c) => n + c.lamports, 0) + manifestAccount.lamports + registryAccount.lamports };
  }
  async function verifyBlob(blob, manifest) {
    if (blob.length !== manifest.blob_size || await sha256(blob) !== manifest.blob_sha256)
      throw Error("Whole model SHA-256 mismatch");
    const spec = { kind: "utf8-bytes-v1", pad: 0, bos: 1, eos: 2, byte_offset: 3 };
    if (canonical(manifest.tokenizer) !== canonical(spec) ||
        await sha256(new TextEncoder().encode(canonical(spec))) !== manifest.tokenizer_sha256)
      throw Error("Tokenizer SHA-256 mismatch");
  }
  function fromBlob(blob, manifest) {
    if (manifest.format !== "slab-int8-v1") throw Error("Unsupported model format");
    const tensors = {};
    let cursor = 0;
    for (const item of manifest.layout) {
      const count = item.shape.reduce((a, b) => a * b, 1);
      if (item.offset !== cursor || item.length !== count || cursor + count > blob.length || tensors[item.name])
        throw Error(`Invalid tensor layout: ${item.name}`);
      const data = new Float32Array(count);
      for (let i = 0; i < count; i++) {
        const v = blob[cursor + i];
        data[i] = f32((v >= 128 ? v - 256 : v) * item.scale);
      }
      tensors[item.name] = { data, shape: item.shape };
      cursor += count;
    }
    if (cursor !== blob.length) throw Error("Tensor layout does not cover blob");
    const cfg = manifest.config;
    if (cfg.arch_id !== "slab-dec-v1" || !cfg.tie_embeddings || cfg.vocab_size !== 259 ||
        cfg.dim % cfg.n_heads || cfg.dim / cfg.n_heads % 2 || cfg.n_layers < 1)
      throw Error("Unsupported SLAB configuration");
    return { tensors, cfg };
  }
  function matvec(t, x) {
    const [rows, cols] = t.shape, out = new Float32Array(rows), w = t.data;
    if (cols !== x.length) throw Error("Matrix shape mismatch");
    for (let r = 0; r < rows; r++) {
      let sum = 0;
      for (let c = 0; c < cols; c++) sum = f32(sum + f32(w[r * cols + c] * x[c]));
      out[r] = sum;
    }
    return out;
  }
  function norm(x, weight) {
    let square = 0;
    for (let i = 0; i < x.length; i++) square = f32(square + f32(x[i] * x[i]));
    const factor = f32(1 / Math.sqrt(f32(square / x.length + 1e-6)));
    const out = new Float32Array(x.length);
    for (let i = 0; i < x.length; i++) out[i] = f32(f32(x[i] * factor) * weight.data[i]);
    return out;
  }
  function linearTokens(t, sequence) { return sequence.map((x) => matvec(t, x)); }
  function rope(vec, position, heads, headDim, theta) {
    for (let h = 0; h < heads; h++) for (let j = 0; j < headDim; j += 2) {
      const at = h * headDim + j, angle = position / Math.pow(theta, j / headDim);
      const cos = f32(Math.cos(angle)), sin = f32(Math.sin(angle));
      const a = vec[at], b = vec[at + 1];
      vec[at] = f32(f32(a * cos) - f32(b * sin));
      vec[at + 1] = f32(f32(a * sin) + f32(b * cos));
    }
  }
  function attention(sequence, prefix, tensors, cfg) {
    const dim = cfg.dim, heads = cfg.n_heads, hd = dim / heads;
    const q = [], k = [], v = [];
    for (let pos = 0; pos < sequence.length; pos++) {
      const x = norm(sequence[pos], tensors[prefix + "attn_norm.weight"]);
      const qkv = matvec(tensors[prefix + "attn.qkv.weight"], x);
      q.push(qkv.slice(0, dim)); k.push(qkv.slice(dim, 2 * dim)); v.push(qkv.slice(2 * dim));
      rope(q[pos], pos, heads, hd, cfg.rope_theta);
      rope(k[pos], pos, heads, hd, cfg.rope_theta);
    }
    const outputs = [];
    for (let pos = 0; pos < sequence.length; pos++) {
      const merged = new Float32Array(dim);
      for (let h = 0; h < heads; h++) {
        const scores = new Float32Array(pos + 1);
        let maximum = -Infinity;
        for (let prior = 0; prior <= pos; prior++) {
          let dot = 0;
          for (let d = 0; d < hd; d++) dot = f32(dot + f32(q[pos][h * hd + d] * k[prior][h * hd + d]));
          scores[prior] = f32(dot / Math.sqrt(hd));
          maximum = Math.max(maximum, scores[prior]);
        }
        let total = 0;
        for (let prior = 0; prior <= pos; prior++) { scores[prior] = f32(Math.exp(scores[prior] - maximum)); total += scores[prior]; }
        for (let d = 0; d < hd; d++) {
          let value = 0;
          for (let prior = 0; prior <= pos; prior++)
            value = f32(value + f32(f32(scores[prior] / total) * v[prior][h * hd + d]));
          merged[h * hd + d] = value;
        }
      }
      const projected = matvec(tensors[prefix + "attn.proj.weight"], merged);
      const residual = new Float32Array(dim);
      for (let i = 0; i < dim; i++) residual[i] = f32(sequence[pos][i] + projected[i]);
      outputs.push(residual);
    }
    return outputs;
  }
  function forward(model, ids) {
    const { cfg, tensors } = model, dim = cfg.dim, embed = tensors["embed.weight"].data;
    if (!ids.length || ids.length > cfg.max_seq_len) throw Error("Invalid sequence length");
    let sequence = ids.map((id) => embed.slice(id * dim, (id + 1) * dim));
    for (let layer = 0; layer < cfg.n_layers; layer++) {
      const p = `blocks.${layer}.`;
      sequence = attention(sequence, p, tensors, cfg).map((x) => {
        const normalized = norm(x, tensors[p + "ffn_norm.weight"]);
        const gate = matvec(tensors[p + "ffn.w_gate.weight"], normalized);
        const up = matvec(tensors[p + "ffn.w_up.weight"], normalized);
        const hidden = new Float32Array(gate.length);
        for (let i = 0; i < gate.length; i++)
          hidden[i] = f32(f32(gate[i] / (1 + Math.exp(-gate[i]))) * up[i]);
        const down = matvec(tensors[p + "ffn.w_down.weight"], hidden);
        const out = new Float32Array(dim);
        for (let i = 0; i < dim; i++) out[i] = f32(x[i] + down[i]);
        return out;
      });
    }
    return matvec(tensors["embed.weight"], norm(sequence[sequence.length - 1], tensors["norm.weight"]));
  }
  function encode(text) { return [1, ...Array.from(new TextEncoder().encode(text), (b) => b + 3)]; }
  function decode(ids) { return new TextDecoder().decode(Uint8Array.from(ids.filter((x) => x >= 3 && x <= 258), (x) => x - 3)); }
  function generateTokens(model, prompt, count = 40, temperature = 0) {
    const ids = encode(prompt).slice(0, model.cfg.max_seq_len - 1), out = [];
    for (let step = 0; step < count && ids.length < model.cfg.max_seq_len; step++) {
      const logits = forward(model, ids);
      let token = 0;
      if (temperature <= 0) {
        for (let i = 1; i < logits.length; i++) if (logits[i] > logits[token]) token = i;
      } else {
        let max = -Infinity, sum = 0;
        for (const v of logits) max = Math.max(max, v);
        const probs = Array.from(logits, (v) => { const p = Math.exp((v - max) / temperature); sum += p; return p; });
        let draw = Math.random() * sum;
        for (let i = 0; i < probs.length; i++) { draw -= probs[i]; if (draw <= 0) { token = i; break; } }
      }
      out.push(token);
      if (token === 2) break;
      ids.push(token);
    }
    return out;
  }
  const api = { loadFromDevnet, verifyBlob, fromBlob, forward, generateTokens, decode, encode, sha256 };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.SlabGenesis = api;
})(typeof window !== "undefined" ? window : globalThis);

if (typeof document !== "undefined") {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const link = (a) => `https://explorer.solana.com/address/${encodeURIComponent(a)}?cluster=devnet`;
  let rows = [], loaded = null;
  const notice = (message) => { $("browser-status").textContent = message; };
  async function get(url) {
    const response = await fetch(url), data = await response.json();
    if (!response.ok) throw Error(data.detail || `HTTP ${response.status}`);
    return data;
  }
  async function show() {
    try {
      rows = await get("/genesis/generations");
      $("generations").innerHTML = rows.map((g) => `<article class="generation">
        <h3>${esc(g.id)}</h3><div class="details">Provider: <b>${esc(g.provider)}</b> · Created: ${g.created ? esc(new Date(g.created * 1000).toLocaleString()) : "unknown"}</div>
        <div class="details">${g.params ? `${Number(g.params).toLocaleString()} parameters · ` : ""}${g.weights_bytes ? `${Number(g.weights_bytes).toLocaleString()} weight bytes · ` : ""}${g.eval?.val_loss != null ? `Validation loss ${Number(g.eval.val_loss).toFixed(4)}` : ""}</div>
        <div class="details">Weights SHA-256: <code>${esc(g.sha256)}</code></div>
        <div class="details">Parent: ${esc(g.parent ?? "Genesis")} · <a href="${link(g.registry_address)}" target="_blank" rel="noopener">Registry account ↗</a></div>
        <div class="details">Location: ${g.provider === "solana-native" ? `<a href="${link(g.locator)}" target="_blank" rel="noopener">${esc(g.locator)}</a>` : esc(g.locator)}</div>
        <div class="buttons">${g.provider === "solana-native" ? `<button data-verify="${esc(g.registry_address)}">Verify on server</button>
          <button data-run="${esc(g.locator)}" data-registry="${esc(g.registry_address)}">Run in my browser</button>` :
          `<button data-hash="${esc(g.registry_address)}">Verify hash of local file</button><input type="file" data-file="${esc(g.registry_address)}" hidden accept=".safetensors">`}</div>
        <div class="verification" id="v-${esc(g.registry_address)}"></div></article>`).join("");
    } catch (e) { $("generations").textContent = `Could not read generation registry: ${e.message}`; }
  }
  $("generations").addEventListener("click", async (event) => {
    const verify = event.target.closest("button[data-verify]");
    const run = event.target.closest("button[data-run]");
    const hash = event.target.closest("button[data-hash]");
    if (hash) { $("generations").querySelector(`input[data-file="${hash.dataset.hash}"]`).click(); return; }
    if (verify) {
      const address = rows.find((g) => g.registry_address === verify.dataset.verify)?.locator, target = $("v-" + verify.dataset.verify);
      target.textContent = "Verifying from devnet…";
      try {
        const result = await get("/genesis/verify/" + encodeURIComponent(address));
        target.innerHTML = `<p class="good">Verified ${result.bytes.toLocaleString()} bytes · ${result.chunks} chunks · SHA-256 ${esc(result.blob_sha256)}</p>
          <p>Rent deposited: ${result.rent_sol.toFixed(9)} devnet SOL${result.cached ? " · cached up to 5 min" : ""}</p>
          <ul>${result.accounts.map((a) => `<li><a href="${link(a.address)}" target="_blank" rel="noopener">${esc(a.address)}</a> · ${a.size.toLocaleString()} bytes · ${esc(a.sha256)}</li>`).join("")}</ul>`;
      } catch (e) { target.textContent = `Verification failed: ${e.message}`; }
    }
    if (run) {
      try {
        const address = run.dataset.run, registry = run.dataset.registry;
        notice("Loading from Solana devnet…");
        loaded = await SlabGenesis.loadFromDevnet(registry, address, notice);
        $("inference").hidden = false;
        $("inference").scrollIntoView({ behavior: "smooth", block: "nearest" });
      } catch (e) { loaded = null; notice(`Browser load failed: ${e.message}`); }
    }
  });
  $("generations").addEventListener("change", async (event) => {
    const input = event.target.closest("input[data-file]");
    if (!input?.files?.length) return;
    const row = rows.find((g) => g.registry_address === input.dataset.file);
    const target = $("v-" + input.dataset.file);
    target.textContent = `Hashing ${input.files[0].name} in this browser…`;
    try {
      const bytes = await input.files[0].arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const actual = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
      target.textContent = actual === row.sha256 ? "Verified: local file matches the devnet registry SHA-256." :
        `Hash mismatch. Expected ${row.sha256}; got ${actual}.`;
      target.className = "verification " + (actual === row.sha256 ? "good" : "bad");
    } catch (e) { target.textContent = `Hash verification failed: ${e.message}`; }
    input.value = "";
  });
  $("run-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!loaded) return;
    const prompt = $("prompt").value, temperature = Number($("temperature").value);
    notice("Running transformer in this browser…");
    setTimeout(() => {
      try {
        const started = performance.now();
        const tokens = SlabGenesis.generateTokens(loaded.model, prompt, 40, temperature);
        const ms = performance.now() - started;
        $("output").textContent = prompt + SlabGenesis.decode(tokens);
        notice(`${tokens.length} tokens in ${ms.toFixed(1)} ms · browser CPU · no server inference`);
      } catch (e) { notice(`Inference failed: ${e.message}`); }
    }, 0);
  });
  show();
}
