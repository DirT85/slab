# DECISIONS

Technical and process decisions, newest first. Each entry: date, decision, why.

## 2026-12-15 — Solana developer objective is configured; autonomy selection needs Anvil's change
The `solana-dev` objective now declares Anchor and Program Examples training data,
both validation splits, and Solana docs/TinyStories replay and forgetting checks.
`objective_priority` orders it after `solana-docs`. The current autonomy loop in
`apps/autonomy/__init__.py` still calls `get_objective("solana-docs")` directly,
and has no stored convergence marker or transition logic. Thus the new objective
cannot be selected automatically yet. The brief reserves loop changes for Anvil;
Anvil should select the first unconverged ID from `objective_priority`, define
and persist convergence, and reset or choose a recipe rung when advancing.
The loop's promotion gate uses only the primary `anchor_docs:val` objective metric;
`program_examples:val` is measured and recorded but is not an additional gate.

## 2026-12-15 — M1 model sized by probe: dim 768 / 12 layers / 12 heads (88.1M params)
The GPU is otherwise idle (~11.2 GiB free), so the owner asked to size M1 to use
it while keeping the BALANCED profile's 80°C pause in force. Measured probe peaks
(train step incl. AdamW + grad, bf16 autocast, fp32 logits):
- 88.1M (768/12/12), batch 28, seq 512 → 9,405 MiB peak, ~22 ktok/s. Chosen.
- 140.2M (896/14/14) OOMs above batch 24 and does ~15 ktok/s — worse and more
  prone to overfitting on our 4.55M-token slice. Rejected.
The 4096 vocab is kept (matches the tokenizer and cached .npy ids; a larger vocab
would waste embedding and break comparability with M0). Disk is ~4.7 GB free, so
checkpoint retention dropped from "last 3" to "last 2 + best-by-val-loss".

## 2026-12-15 — Project lives at its own folder, not a subfolder of Work
The work order suggested `a subfolder of Work` but also stated the working directory is
its own folder. The folder existed and was empty; we initialized git there.
One repo, no duplicates.

## 2026-12-15 — M0 dashboard is plain static HTML/JS + SSE, not React/Next.js
M0 needs real live telemetry with minimal moving parts. FastAPI serves a static
dashboard and streams events over Server-Sent Events. The React/Next.js
production frontend is deferred to M5 where it belongs.

## 2026-12-15 — PyTorch cu128 wheels via uv venv (Python 3.12)
Arch system Python is 3.14; PyTorch stable wheels target ≤3.13. `uv` installs a
user-level CPython 3.12 and project-local venv — no sudo, no pacman, nothing
system-wide. Driver here is CUDA 13.4-capable; cu128 runtime bundles in the
wheel and only needs the driver.

## 2026-12-15 — Training corpus: TinyStories validation split (small slice)
CC BY 4.0 (verified on the HF dataset card). We download a bounded slice
(~tens of MB), not the full multi-GB corpus, to control disk use (/home has
~11 GB free). Provenance recorded in DATASETS.md + datasets/registry.json.

## 2026-12-15 — GPU sharing with LM Studio is expected, not a blocker
The desktop runs an LM Studio Qwen4-35B server (~11 GB VRAM) owned by the user.
We never kill or reconfigure it. SLAB-G0000 (2–4M params, small batches) fits
in the remaining ~500 MB with headroom; trainer defaults to ECO-leaning
settings and monitors VRAM/temperature.

## 2026-12-15 — Checkpoints: safetensors for weights, torch.load(weights_only=True) for optimizer state
Never deserialize arbitrary pickles. Optimizer/RNG state files are only ever
written and read by this project's own trainer; still loaded with
weights_only=True as defense in depth.

## 2026-12-15 — API binds 127.0.0.1 only
No public exposure without explicit owner approval (Tailscale funnel etc.).
Remote access is documented but not enabled by default.

## 2026-12-16 — Bounded shared Helius intelligence

The website, Telegram and natural-language chain router now consume one shared bubble-map and wallet-relationship backend. The map uses cached/local transaction data first, native free Solana RPC next, and one bounded Helius `getTokenAccounts` page when available. [Helius pricing](https://www.helius.dev/pricing) currently lists ordinary RPC reads at one credit and DAS calls at ten; the ledger reserves method-specific costs before each attempt. A shared SQLite ledger enforces 300,000 monthly credits, 10,000 daily credits and three requests per second by default, with hard cutoffs and 50/75/90% warnings. When `SLAB_HELIUS_PROJECT_ID` is configured, the feature-gated [Admin project usage API](https://docs.rs/helius/latest/src/helius/admin.rs.html) supplies provider-wide included balance so other applications' consumption reduces the available headroom. Without it, provider-wide balance is explicitly unverified and no claim of unused account credits is made. A full `getTokenAccounts` page is a sample, and a top-ten concentration figure is withheld unless the largest-account RPC succeeds or the holder page is demonstrably complete. Funding edges show verified first plain-SOL transfers; shared funding is never labeled common ownership.

## 2026-12-15 — Reviewed chat trees and two licensed Solana sources

We chose [OASST2 at revision `179dd21`](https://huggingface.co/datasets/OpenAssistant/oasst2/tree/179dd21fc55192153d94adb0e0ce8f69e222bf75) for conversation training. The Hugging Face dataset API reports `cardData.license: apache-2.0` for that pinned revision. We use the ready tree archive, accept reviewed, nondeleted, nonsynthetic English turns with assistant quality at least 0.5 and low toxicity, and choose the lowest ranked acceptable assistant reply per turn. This keeps one conversation tree entirely in one split.

For additional Solana prose, GitHub's repository license API reports `Apache-2.0` for [`solana-program/token`](https://github.com/solana-program/token/blob/a33cf713bb4372a7fdfd530deb43d72db6c5b939/LICENSE), and its LICENSE at pinned commit `a33cf713bb4372a7fdfd530deb43d72db6c5b939` is Apache 2.0. GitHub reports `MIT` for [`solana-foundation/solana-dev-skill`](https://github.com/solana-foundation/solana-dev-skill/blob/a21c280e4e4175a496169fd8c63660da1ccf724d/LICENSE), and its LICENSE at pinned commit `a21c280e4e4175a496169fd8c63660da1ccf724d` is MIT. We use SPL Token README pages and Solana Dev Skill reference guides, respectively, under those licenses with source attribution. The SPL Token slice is small (six examples), so its held-out metric will be noisy; it remains a replay source rather than the primary objective metric.

We checked and rejected `solana-foundation/solana-improvement-documents`: GitHub did not identify a license or provide a LICENSE file, and its package metadata said ISC, outside the brief's strict allowlist. We also rejected `solana-foundation/developer-content` and `solana-developers/solana-cookbook` because GitHub did not identify a license or provide a LICENSE file at the checked revisions. `solana-program/token-wrap` and `solana-program/stake-pool` were Apache-2.0 candidates but had fewer prose pages; we used the two richer sources above.

## 2026-12-15 — Genesis uses deployed SPL Record on devnet
The [SPL Record program](https://github.com/solana-program/record) is deployed on
devnet as `recr1L3PCGKLbckBqMNcJhuuyU1zgo8nBhfLVsJNwr5`. It accepts writes
at offsets to program-owned accounts with a 33-byte header. This avoids a custom
program deployment. Publish the model as 8,192-byte records, then a manifest and
generation registry record. After verifying each write, transfer its authority to
the default all-zero public key, making further authorized writes impractical.
Each record's SHA-256 and the whole blob's SHA-256 are verified on retrieval.
Live devnet rent quotes decide deposit cost; no mainnet endpoint is accepted.

## 2026-12-15 — Tiny byte-token Genesis model for affordable publication
The existing 4.26M-parameter checkpoint is approximately 4 MB even at int8 and
would require many devnet transactions. Genesis instead trains a 24,768-byte
one-layer SLAB decoder from random initialization on the existing local
TinyStories slice using CPU. Its UTF-8 byte tokenizer is completely specified
in the on-chain manifest, with a hash of the canonical tokenizer specification.
The manifest distinguishes this intentionally small proof model from the larger
G0000 training run. Larger generations can use the registry's external-provider
locator rather than native account storage.
## 2026-12-15 — M2 recipe ladder: converge instead of repeating the same rejected recipe
The first 800-step cycle overfit Solana docs and regressed TinyStories (+0.266),
but the loop would have repeated the identical recipe every cycle forever. We
added a bounded recipe ladder so a forgetting rejection automatically steps to a
more conservative recipe next cycle: replay share 0.25→0.5→1.0, LR 6e-4→3e-4→
1.5e-4, steps 800→400→200. The current rung lives in state.json (survives
reboot). A forgetting rejection advances one rung; a non-forgetting rejection
(e.g. no objective improvement) does not; acceptance keeps the winning recipe as
the new baseline. At the top of the ladder we fall back to a long interval rather
than spin. Each cycle records its full recipe in generations.json.

The first adapted cycle (0.5 share / 3e-4 / 400) cut forgetting from +0.266 to
+0.045 while improving Solana val 4.22→3.55. Still above the 0.02 bound, so the
ladder advanced to 1.0 share / 1.5e-4 / 200 steps.
