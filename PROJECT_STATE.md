# PROJECT STATE

Last updated: 2026-12-15 — M2, M2.5, M3 complete; M4 Genesis on devnet and M1 registration merged.

## Current milestone
**M2 / M2.5 / M3 DONE. M4 (Solana-native Genesis on devnet) and M1 registration
merged.** 88.1M-param model trained 1200 steps on GPU; unattended autonomous
learning cycle (M2), zero-cost Solana chain intelligence (M2.5), and local
browser inference (M3) all verified. A Learning page lives at
`/static/learning.html`. See `docs/GAP-AUDIT.md` for a criterion-by-criterion
gap audit with run evidence.

## Environment (measured 2026-12-15)
- OS: Omarchy Linux (Arch). Kernel 6.18.33. CPU: Ryzen 7 5800X. RAM 32 GB.
- GPU: RTX 3060 12 GB, driver 615.78.08 (CUDA UMD 13.4). Shared with LM Studio
  (~11 GB VRAM used by the user's Qwen4-35B server — SLAB never touches it).
- Python: project venv = uv-managed CPython 3.12 (system 3.14.1 is too new for torch).
- Disk: /home was ~11 GB free (tight); dataset slices are bounded and small.
- Tailscale: up; API binds loopback only (no funnel enabled).

## Completed work (M0 — all verified)
- [x] Machine inspection and repo skeleton + docs
- [x] venv + deps + CUDA verified (torch saw the RTX 3060)
- [x] Data pipeline (TinyStories bounded slice) → BPE tokenizer (vocab 4096)
- [x] Transformer model (G0000: 4.26M params) + inference + checkpoints (safetensors)
- [x] Trainer with NVML telemetry, checkpoint/resume, keep-last-3
- [x] API (health / status / history / events SSE / generate / train control)
- [x] Live dashboard (static HTML/JS + SSE) — verified rendering in browser
- [x] `scripts/slab` CLI (doctor / start / stop / status / logs / train / generate)
- [x] pytest suite: **19/19 pass** (ran 5× consecutively, no flakes)
- [x] Real training run + live verification (numbers below)

## Real training run (G0000, verified)
- Initial validation loss: **8.363** (≈ ln 4096, as expected for random init)
- Final validation loss: **3.2495** @ step 400 (below initial ✓)
- Final train loss: 3.2008 @ step 400; tokens seen: 1,638,400
- GPU: ~210 MB VRAM alloc, ~119k tok/s peak (AMP, tiny batch — leaves LM Studio alone)
- Checkpoint: `checkpoints/g0000/step_000400/` (safetensors + state.pt, sha256-verified)
- Generation: real sampled text at `model_step 400` (e.g. "Once upon a time, there was a
  bird who was very happy…"), ~385 tok/s, ttft ~4 ms on CPU inference path
- Dashboard: health 4/4 checks ok, live SSE stream, loss chart rendered

## Test results
`pytest -q` → **19 passed** (tests/test_api.py, test_model.py, test_checkpoint.py,
test_tokenizer.py). Health, checkpoint integrity, SSE streaming, train control
(owner-token gated), generation, deterministic model, tokenizer round-trip.

## Known problems / constraints
- ~500 MB VRAM headroom while LM Studio runs; trainer stays small-batch and
  monitors memory. Long runs may need the owner to pause LM Studio (their call).
- /home disk is tight; keep dataset slices bounded (M0 used a small TinyStories slice).
- Resume runs append to `history.jsonl` out of step order; the API scans for the
  highest step (fixed), and `latest()` selects by step number (fixed).

## M1 training run (COMPLETE — real numbers as measured)
- Config: `configs/m1.json` — dim 768, 12 layers, 12 heads, vocab 4096, seq 512.
  **88,099,584 params** (~88.1M). Preset-independent; CLI flags override config.
- VRAM peak: **9,457 MiB (~9.2 GiB)** during training (BF16 autocast, AdamW fused).
- Throughput: **~14.1–14.3k tokens/s** sustained (measured across the run).
- Initial val loss: **8.466** (≈ ln 4096 random init). Final @ step 1200:
  train loss **1.878**, val loss **2.123** (4.0× below initial ✓).
- Checkpoints kept: `checkpoints/m1/step_001000` + `step_001200` (last 2; disk-aware).
- Resume verified twice: killed at 245→250 and 660→680, each with correct
  token/RNG/optimizer state.
- Evaluation CLI (`python -m packages.evaluation checkpoints/m1`) → val_loss
  **2.147**, ppl **8.56** @ step 1200; verified identical to running the trainer's
  own `evaluate()` on the same checkpoint. Trainer's in-run recorded val was 2.123
  (tiny tf32 cross-process variance).

## Pending approvals
Solana devnet work is now in scope (see amendment); **mainnet SOL still needs
explicit owner approval**, and there is a hard $0 external operating budget.

## Roadmap (from amendments — M0, M1 done)
- **M0** — Working original model training, real GPU telemetry, actual generated
  text, checkpoint recovery. ✅ DONE
- **M1** — First meaningful original SLAB model; general language training;
  evaluation infrastructure. ✅ DONE
- **M2** — Complete unattended autonomous learning cycle; persistent lifecycle
  management; automatic candidate evaluation and rejection/promotion.
- **M2.5** — Zero-cost Solana intelligence vertical slice: local blockchain index,
  cached network stats, basic wallet investigation, NL query routing,
  evidence-backed answers (no mandatory Helius).
- **M3** — Local browser inference. ✅ DONE (pre-existing, merged from the
  `genesis` branch: `apps/web/static/genesis.js` hand-written JS transformer runs
  browser-CPU inference from safetensors; `tests/test_genesis_js.py` proves greedy
  parity with the Python model). This session only recorded it as complete.
- **M4** — Solana-native Genesis publication on devnet; decentralized release
  storage; independent reconstruction and verification. *(Solana Genesis amendment)*
- **M5** — Public dashboard, blockchain intelligence, forensics, autonomous
  activity + infrastructure-cost monitoring.
- **M6** — Treasury integration, funding proposals, launch readiness, security review.

## Next actions
1. Begin M2 (unattended autonomous learning cycle; candidate eval/rejection).
2. Flag (pre-existing, not M1): `tests/test_chain.py::test_concurrent_identical_requests_coalesce`
   is flaky (a coalescing race in the M2.5 chain code).

## M2 handoff (in progress)
**M2 is complete — acceptance tests 3, 4, 5 all proven.**

- **#3 (unattended full cycle)** — PROVEN: the systemd --user daemon ran the
  full observe→objective→train→eval→promote/reject→preserve→schedule loop
  unattended; `observe` no longer blocks on the missing idle hint (returns None,
  falls back to GPU-util/VRAM/temp/load guards).
- **#4 (rejected candidates never replace accepted)** — PROVEN: the 800-step and
  400-step candidates improved Solana val but regressed TinyStories, were
  REJECTED, and the accepted model was unchanged.
- **#5 (resume after interruption)** — PROVEN: rung-2 cycle killed at step 30,
  resumed from step_000030 (no restart from 0), finished with a PROMOTE decision.

Final rung-2 result (1.0 share / 1.5e-4 LR / 200 steps, resumed):
- Solana val 3.531 (baseline 5.442, −1.91 nats), bpc 1.896
- TinyStories val 2.160 (baseline 2.169, delta −0.009 — no forgetting), bpc 0.785
- Verdict: **PROMOTED** → accepted model SLAB-G1797363981.

Done and committed:
- `packages/autonomy/{config,state,objectives,evaluate}.py` — policy config (env
  override `SLAB_AUTONOMY_CONFIG`), durable lifecycle state, `solana-docs`
  objective (train solana_docs, replay tinystories at mix weight 0.25),
  multi-split checkpoint eval reporting val_loss + bits/char per dataset.
- `packages/datasets/tokens.py` — tokenizer-hash-keyed token cache for any
  dataset split; measured chars/token (Unicode chars / tokens, corrected from a
  reciprocal mislabel): solana_docs 2.687, tinystories 3.970. bits_per_char is
  the single source of truth: loss_nats / ln2 / chars_per_token.
- Trainer (`apps/trainer/train.py`): `--objective`, `--resume-from` (seed weights
  as fresh candidate), `--eval-splits`; evaluates every eval_every on all splits
  (solana_docs:val AND tinystories:val) with bits/char; weighted dataset mix.
  Smoke-tested end-to-end on CPU (2 steps, both evals reported).
- Orchestrator (`apps/autonomy/__init__.py`): OBSERVE (GPU temp/load/idle guards)
  -> bootstrap accepted from checkpoints/m1 if none -> baseline eval of accepted
  -> train candidate with bounded retries -> multi-split eval -> promote only if
  solana val improves AND tinystories val doesn't regress past bound -> preserve
  (accepted/ + generations.json + state) -> schedule next; daily report; daemon loop.
- API `/autonomy` endpoint; `slab autonomy {start,stop,once,status,report}` CLI;
  `infra/slab-autonomy.service` systemd --user unit (not yet installed/enabled).

Remaining (todo):
1. **Debug the failed smoke cycle** — DONE: the eco profile caps VRAM at 10%
   (~1.17 GiB) but the M1 resume is an 88M-param model; the OOM was the
   optimizer step under a profile meant for the tiny pipeline model. Added a
   `min_free_vram_mb` guard in `observe` so a busy GPU (e.g. LM Studio) defers
   the cycle instead of OOM-crashing.
2. **Real cycle run** — DONE and verified: 800 steps, balanced GPU profile,
   ~21.7k tok/s, ~330ms/step. Candidate improved Solana val 5.44→4.22 but
   regressed TinyStories val 2.17→2.43 (+0.266 > 0.02 bound). Verdict: REJECTED
   (forgetting guard fired; accepted model G1797360418 NOT replaced — proves
   acceptance test #4). The 0.25 TinyStories replay share is too weak to hold
   against 800 steps of domain training.
3. Install + enable `infra/slab-autonomy.service` (systemctl --user). DONE:
   unit installed, enabled on boot, daemon active (guard defers on busy desktop).
4. **Recipe ladder** — DONE: forgetting rejection auto-advances a bounded ladder
   (replay share 0.25→0.5→1.0, LR 6e-4→3e-4→1.5e-4, steps 800→400→200); rung
   persists in state.json; recipe recorded per cycle. First adapted cycle (0.5/
   3e-4/400) cut forgetting +0.266→+0.045, Solana 4.22→3.55, still rejected, so
   ladder advanced to rung 2. Interval default now 30 min (exhausted: 720 min).
5. **Acceptance test #5 (resume after interruption)** — DONE and proven: the
   rung-2 cycle was SIGKILLed at step 30 (checkpoint + latest.json written,
   in-progress record persisted in state.json), then restarted and resumed from
   step_000030 (history.jsonl continues 10→200 with no restart from 0). A
   `fcntl.flock` lock (`run/autonomy/cycle.lock`) makes concurrent runs skip
   ("cycle locked by another run, skipping"). Also fixed `idle_minutes()` to
   return None on unknown (Hyprland never sets IdleSinceHint), so the idle gate
   is skipped and the GPU-util/VRAM/temp/load guards take over (added a >30% GPU
   util defer guard).
6. **M2 acceptance tests 3, 4, 5 — ALL PROVEN.** See "M2 results" below.

Queued objective: `solana-docs` — continue from M1 checkpoint on Solana docs +
25% TinyStories replay; promote only if Solana val improves and TinyStories val
does not regress; report bits/char (not just loss/token) for both splits.

## Genesis
M4 devnet Genesis implementation is in the `genesis` worktree. A 24,768-byte
int8 model was independently trained on CPU from the existing TinyStories slice.
Pack/reconstruction, live RPC rent quotes, SPL Record publication, a devnet
generation registry, CLI, and tests are implemented. The model is published
on devnet at manifest `CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj`;
chain-only reconstruction, hash verification, and CPU inference succeeded.
See `docs/GENESIS-RUN.md` for addresses, transaction signatures, and costs.
The Genesis page now lists the on-chain generation, offers cached server-side
verification, and loads the sealed records directly from devnet for browser CPU
inference. Chromium produced the same first 20 greedy tokens as Python; see the
browser timing and output in `docs/GENESIS-RUN.md`.

## Handoff note (Claude, 2026-12-15 evening)
- Adopt-base job is DONE (commit 70bfa11): tokenizer-aware checkpoints/trainer/eval/inference,
  per-tokenizer chars/token, `slab adopt-base <ckpt> [--dry-run]` (bits/char, must beat the
  accepted model on every Solana book; resets objective convergence on adoption). 117 tests pass.
- Web pretraining is running as user unit `slab-pretrain` (apps/pretrain, checkpoints/web125m,
  ~23 h GPU). Do not use the GPU while it runs. When it finishes: `scripts/slab adopt-base
  checkpoints/web125m/step_<last> --dry-run`, then without --dry-run if it would adopt.
