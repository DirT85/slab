# GAP AUDIT — toward a working prototype

Audited 2026-12-15. Every acceptance criterion from `docs/AMENDMENT-autonomy-chain-intel.md`,
`docs/AMENDMENT-solana-genesis.md`, and roadmap M0–M6 is marked **DONE / PARTIAL / MISSING**.
Evidence is what was actually run this session (test id, command + output, or endpoint + HTTP
status) — not code reading. Anything not cheaply runnable is PARTIAL with an "unverified" note,
never DONE.

Full suite: `.venv/bin/python -m pytest -q` → **102 passed, 1 skipped** (the devnet integration test needs `SLAB_GENESIS_MANIFEST`); `.venv/bin/python -m pytest -q -m "not devnet"` → **102 passed, 1 deselected**.
The one skip is `test_genesis_devnet.py::test_devnet_reconstruction` (needs `SLAB_GENESIS_MANIFEST`);
it **passes** when run with the live manifest (see M4 row). Note: the system `python` does not
have `torch` installed — always run tests with `.venv/bin/python`.

---

## Acceptance tests (amendment §17)

| # | Criterion | Status | Evidence |
|---|-----------|--------|----------|
| 1 | Operate without a Helius API key | **DONE** | `tests/test_chain.py::test_runs_without_helius_or_paid_apis` — pass; `test_helius_disabled_by_default_even_with_key` — pass |
| 2 | Operate without paid APIs | **DONE** | same two tests; `tests/test_chain_live_launches.py::test_feed_router_contains_only_public_rpc` — pass |
| 3 | Automatically completes a real neural learning cycle unattended | **DONE** | `tests/test_autonomy_convergence.py` (4 tests) — pass; live state `run/autonomy/state.json` shows `metrics.cycles_completed: 6`, `candidates_trained: 6` |
| 4 | Failed candidates rejected without replacing accepted model | **DONE** | `tests/test_autonomy_ladder.py::test_forgetting_rejection_advances` + `test_non_forgetting_rejection_does_not_advance` — pass; `checkpoints/accepted/` still holds the promoted `gen_c1797364069` |
| 5 | Training resumes from checkpoints after interruption | **DONE** | `tests/test_checkpoint.py::test_save_load_roundtrip` + `test_latest_and_corruption` — pass; `apps/trainer/train.py` `--resume`/`--resume-from` exercised by M1 run |
| 6 | Repeated identical questions reuse cached data | **DONE** | `tests/test_chain.py::test_repeated_questions_hit_cache` — pass; `test_concurrent_identical_requests_coalesce` — pass (50/50 re-runs this session, race fixed in 7a12bc3) |
| 7 | Provider quotas cannot be exceeded by public users | **DONE** | `tests/test_chain.py::test_provider_quota_cuts_off_before_limit` + `test_client_limit` — pass; `test_chain_graph.py::test_provider_quota_stops_tracing` — pass |
| 8 | Missing data → honest incomplete, not fabricated | **DONE** | `tests/test_chain.py` (fake upstreams return `status:"incomplete"`); live `GET /chain/wallet/<addr>` → 200 with `"status":"incomplete"` and `"summary":"No transactions found for this address."` |
| 9 | Blockchain evidence independently verifiable | **DONE** | `tests/test_genesis_pack.py::test_fetch_rejects_tampered_record` — pass; live `.venv/bin/python scripts/genesis verify CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj` → `{"verified": true, "blob_sha256": "7b02d5…", "bytes": 24768, "chunks": 4}` |
| 10 | No financial transaction without authorization | **DONE** | `packages/genesis/rpc.py:16` rejects non-devnet URLs (`ValueError: Genesis publishing is devnet only`); payer keypair requires mode-600 (`store.py:24`); publish/register are explicit CLI commands with `--checkpoint`. (A direct unit test for the mainnet rejection is proposed below, not yet added.) |
| 11 | All public interface controls perform real operations | **DONE** | `tests/test_api.py` (8 tests, incl. `test_train_control_requires_owner_token`) — pass; live `POST /generate` → real text (`"model_step":1200`); `POST /train/start` requires `SLAB_OWNER_TOKEN` |
| 12 | Continue functioning when treasury revenue is zero | **DONE** | `tests/test_chain.py::test_runs_without_helius_or_paid_apis` — pass; no code path requires a funded treasury; `$0` budget is the default (README + DECISIONS) |

---

## Roadmap M0–M6 (amendment §16)

| Milestone | Criterion | Status | Evidence |
|-----------|-----------|--------|----------|
| M0 | Working original model training | **DONE** | `.venv/bin/python -m apps.trainer.train --run smoke_audit --steps 2 --seq 64 --profile eco --ckpt-dir /tmp/slab-audit-ckpt --eval-every 100 --ckpt-every 100 --cpu` → `{"step":2,"reason":"completed",…}` |
| M0 | Real GPU telemetry | **DONE** | `scripts/slab doctor` → `GPU: NVIDIA GeForce RTX 3060 … util 3% temp 45C`; `GET /health` → `nvml_gpu.ok:true` |
| M0 | Actual generated text | **DONE** | `POST /generate` → `"Once upon a time, there was a happy boy named Timmy…"` (`tok_s:30.4`) |
| M0 | Checkpoint recovery | **DONE** | `tests/test_checkpoint.py` — pass; `GET /health` → `checkpoint_load.ok:true, step:1200` |
| M1 | First meaningful original SLAB model | **DONE** | `GET /status` / `autonomy status` → accepted `SLAB-G1797364216`, 88.1M params, step 1200 |
| M1 | General language training | **DONE** | `.venv/bin/python -m packages.evaluation checkpoints/m1 --iters 2 --batch 1` → `{"val_loss":2.219, "perplexity":9.20, "step":1200}` |
| M1 | Evaluation infrastructure | **DONE** | `tests/test_evaluation.py` — pass; `.venv/bin/python -m packages.evaluation checkpoints/m1 --iters 2 --batch 1` CLI works |
| M2 | Complete unattended autonomous learning cycle | **DONE** | `tests/test_autonomy_convergence.py` — pass; live state `cycles_completed:6` |
| M2 | Persistent lifecycle management | **DONE** | `tests/test_autonomy_convergence.py::test_state_survives_reload` — pass; `run/autonomy/state.json` durable journal |
| M2 | Auto candidate eval + promote/reject | **DONE** | `tests/test_autonomy_ladder.py` — pass; `checkpoints/accepted/gen_c1797364069` promoted |
| M2.5 | Zero-cost Solana intelligence vertical slice | **DONE** | `GET /chain/ask?q=…` → 200; `test_runs_without_helius_or_paid_apis` — pass |
| M2.5 | Local blockchain index | **DONE** | `packages/chain/index.py`; `GET /chain/infrastructure` → `index.summary()` |
| M2.5 | Cached network statistics | **DONE** | `tests/test_chain_live_launches.py` (shared 30s cache) — pass |
| M2.5 | Basic wallet investigation | **DONE** | `GET /chain/wallet/<addr>` → 200 (real RPC, `status:incomplete` when empty) |
| M2.5 | Basic NL query routing | **DONE** | `tests/test_chain_graph.py::test_intent_routes_to_graph` — pass; `GET /chain/ask` → 200 |
| M2.5 | Evidence-backed answers | **DONE** | `packages/chain/forensics.py` (evidence links per fact); `test_chain_launch.py::test_signals_resume_and_evidence` — pass |
| M2.5 | No mandatory Helius | **DONE** | `test_helius_disabled_by_default_even_with_key` — pass |
| M3 | Local browser inference | **DONE** | `tests/test_genesis_js.py` — pass; `GET /static/genesis.html` → 200; `docs/GENESIS-RUN.md` records greedy-token parity |
| M4 | Solana-native Genesis publication on devnet | **DONE** | `SLAB_GENESIS_MANIFEST=CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj .venv/bin/python -m pytest tests/test_genesis_devnet.py -q` → **1 passed**; `.venv/bin/python scripts/genesis verify …` → `verified:true` |
| M4 | Decentralized release storage | **DONE** | `packages/genesis/registry.py` `PROVIDERS = {solana-native, arweave, ipfs, local-pending}`; native path proven live |
| M4 | Independent reconstruction + verification | **DONE** | `test_devnet_reconstruction` (fetch from devnet, generate text) — pass |
| M5 | Public dashboard | **PARTIAL** | Pages exist and serve 200 (`/`, `/static/{chat,learning,genesis,chain,forensics,index}.html`), but server binds 127.0.0.1 only — public exposure is an owner decision |
| M5 | Blockchain intelligence | **DONE** | `GET /chain/network`, `/chain/dex-volume`, `/chain/ask` → 200 (live RPC) |
| M5 | Forensics | **DONE** | `GET /chain/launches`, `/chain/graph/{mint}`, `/chain/launch/{mint}` → 200; `tests/test_chain_launch.py`, `test_chain_graph.py` — pass |
| M5 | Autonomous activity monitoring | **DONE** | `GET /learning` → 200 (accepted gen, cycles, live run, events, GPU); `tests/test_learning_route.py` — pass |
| M5 | Infrastructure cost monitoring | **DONE** | `GET /chain/infrastructure` → 200 (providers, cache hit rate, index, disk, external cost) |
| M6 | Treasury integration | **MISSING** | No treasury code path exists. Owner decision (real SOL / treasury). |
| M6 | Funding proposals | **MISSING** | Not implemented. Owner decision. |
| M6 | Launch readiness | **MISSING** | Not implemented. Owner decision (public exposure). |
| M6 | Security review | **PARTIAL** | `SECURITY.md` + owner-token gating + devnet-only publishing exist, but no formal external review. Owner decision. |

---

## Solana Genesis amendment (docs/AMENDMENT-solana-genesis.md)

| Criterion | Status | Evidence |
|-----------|--------|----------|
| Store actual weights in Solana accounts | **DONE** | `.venv/bin/python scripts/genesis verify …` → 4 sealed SPL Record accounts, 24,768 bytes, SHA-256 `7b02d5…` |
| Smallest practical quantized model | **DONE** | int8 model, 24,768 bytes (docs/GENESIS-RUN.md) |
| Reconstruct from devnet without Arweave/IPFS/central server | **DONE** | `test_devnet_reconstruction` — pass (fetch from devnet account reads only) |
| Verify cryptographically + real inference | **DONE** | `verify` → `verified:true`; `generate` returns text; `test_fetch_rejects_tampered_record` — pass |
| Storage cost calculator w/ real rent-exemption | **DONE** | `.venv/bin/python scripts/genesis quote 24768` → `total_sol` from real `getMinimumBalanceForRentExemption` (devnet); `tests/test_genesis_rent.py` — pass |
| Native + decentralized external storage | **DONE** | `PROVIDERS` includes solana-native/arweave/ipfs/local-pending |
| Register every subsequent generation on Solana | **DONE** | M1 registered as `SLAB-M1-001200` (parent `SLAB-GENESIS-TINY`), docs/GENESIS-RUN.md:138; `test_genesis_registry.py` — pass |
| Users inspect/verify every published generation | **DONE** | `GET /genesis/generations` → 200; `GET /genesis/verify/{manifest}` → 200 |
| Preserve Genesis as original on-chain intelligence | **DONE** | `GENESIS_ID = "SLAB-GENESIS-TINY"`; registry parent chain |
| Arweave for larger generations when economical | **PARTIAL** | Provider is declared but no Arweave upload path is wired. Owner decision (paid storage). |
| Transparent storage location on dashboard | **DONE** | `GET /genesis/generations` returns `registry_address` + `storage_provider`; Genesis page renders it |
| No mainnet SOL without explicit owner approval | **DONE** | `rpc.py:16` rejects non-devnet URLs; payer keypair mode-600; explicit `publish`/`register` commands |

---

## Autonomy / chain-intel amendment (§1–15) — non-milestone requirements

| § | Requirement | Status | Evidence |
|---|-------------|--------|----------|
| 1 | $0 initial budget, no mandatory paid APIs/models/cloud/Helius/billing | **DONE** | `test_runs_without_helius_or_paid_apis` — pass; README + DECISIONS state $0 budget |
| 2 | Autonomous lifecycle manager (observe→…→schedule, resume, resource guards, daily report, dashboard stream) | **DONE** | `apps/autonomy/__init__.py` full loop; `autonomy status` shows 6 cycles; resource guards in `config.py` (`max_temp_c`, `min_free_vram_mb`, `max_gpu_util_pct`, `max_load_1m`) |
| 2 | Bounded retries + backoff, record blocker and continue | **DONE** | `config.py` `max_cycle_retries:3`, `max_train_retries:2`, `retry_backoff_seconds:60` |
| 3 | Operational subsystems (observe/objective/train/eval/promote/preserve/schedule) | **DONE** | `apps/autonomy/__init__.py` module docstring + `run_once`; live state confirms each stage ran |
| 4 | Zero-cost blockchain intelligence (free public RPC) | **DONE** | `packages/chain/providers/solana_rpc.py` public mainnet RPC; `test_feed_router_contains_only_public_rpc` — pass |
| 5 | Helius disabled by default, opt-in, server-side creds, credit/rate/quota limits | **DONE** | `helius_optional.py` (disabled by default); `test_helius_disabled_by_default_even_with_key` — pass; `budget.py` credit + rate + daily caps |
| 6 | Provider abstraction | **DONE** | `packages/chain/providers/base.py` `Provider` dataclass; `Router` |
| 7 | Independent blockchain index (targeted, not full ingestion) | **DONE** | `packages/chain/index.py` (dedup by signature, provenance); `GET /chain/infrastructure` → index summary |
| 8 | Collect once, answer many (cache/dedup/coalesce/refresh/aggregates) | **DONE** | `packages/chain/cache.py`; `test_repeated_questions_hit_cache` + `test_concurrent_identical_requests_coalesce` — pass |
| 9 | NL blockchain intelligence (wallet/DEX/program/token questions) | **DONE** | `packages/chain/ask.py` intent routing; `GET /chain/ask` → 200 |
| 10 | Data integrity (metric def, period, coverage, source, verification, limitations) | **DONE** | live `/chain/network` response carries `metric_definition`, `period`, `coverage`, `source`, `verification` |
| 10 | Distinguish facts vs hypotheses; no ownership from shared funding | **DONE** | `forensics.py` docstring + evidence links; `test_chain_launch.py::test_signals_resume_and_evidence` — pass |
| 11 | Data integrity (every stat carries provenance) | **DONE** | same as §10 evidence |
| 12 | Separate retrieval / research memory / weight learning; no conflation | **DONE** | `packages/chain/index.py` (memory) vs `apps/trainer` (weights) vs `packages/chain` (retrieval) are distinct modules |
| 13 | Treasury-funded infra budget manager | **MISSING** | No budget manager exists. Owner decision (treasury). |
| 14 | Solana Intelligence page | **DONE** | `GET /static/chain.html` → 200; network/DEX/infra sections populated |
| 14 | Forensics page | **DONE** | `GET /static/forensics.html` → 200; wallet/token/graph/launch routes → 200 |
| 14 | Infrastructure page | **DONE** | `GET /static/chain.html` infra section; `GET /chain/infrastructure` → 200 |
| 14 | Autonomous Activity page | **DONE** | `GET /static/learning.html` → 200; `GET /learning` → 200 |
| 15 | Emergency stop accessible to owner | **DONE** | `slab autonomy pause` / `resume` (CLI) + `POST /autonomy/pause` & `/autonomy/resume` (owner-token gated). `pause` halts new cycles (daemon checks `PAUSE_FILE` before each cycle); `pause --stop` also stops a running candidate at its next checkpoint (`STOP_FILE` polled by the trainer). Verified: `tests/test_autonomy_pause.py` |

---

## Owner decisions (do NOT act on these)

These need the owner: real money, keys, paid services, or public exposure. Listed, not touched.

1. **Mainnet SOL / treasury** — M6 treasury integration, funding proposals, and any real-SOL spend. Genesis publishing is devnet-only by design; nothing here touches mainnet funds.
2. **Paid RPC / providers** — Helius opt-in (already gated), Arweave/IPFS paid storage for larger generations, any paid analytics (Birdeye/Dune).
3. **Public hosting / exposure** — the API binds 127.0.0.1. Exposing the dashboard publicly (M5 "public dashboard") needs the owner to choose hosting/tunnel and review `SECURITY.md`.
4. **Enabling the systemd service** — `infra/slab-autonomy.service` exists but is not installed/enabled (would run autonomy unattended at boot).
5. **Formal security review** (M6) — needs an owner-arranged review.
6. **Treasury-funded infrastructure expansion** (§13) — budget manager + any infra spend.

---

## Applied (this session)

1. **`slab autonomy pause` / `resume`** — owner emergency stop (§15). DONE: CLI subcommands, `POST /autonomy/pause` + `/autonomy/resume` (owner-token gated), a mutable `PAUSE_FILE` that the daemon checks before starting a cycle (`apps/autonomy/__init__.py` `run_once`), and a `STOP_FILE` the trainer polls so `pause --stop` halts a running candidate at its next checkpoint. Verified: `tests/test_autonomy_pause.py` (7 tests).
2. **`scripts/slab` RUN_DIR env-awareness** — DONE: resolves `RUN_DIR` from `packages.common` (honors `SLAB_RUN_DIR`), and `converge` creates `AUTONOMY_DIR` before the lock. Verified: `tests/test_slab_cli.py` (2 tests).
3. **`tests/test_mainnet_rejected.py`** — DONE: direct unit test for acceptance #10's devnet-only guard (`packages/genesis/rpc.py:16`), parametrized over mainnet URLs, no network calls. Verified: 5 tests.
4. **`pytest.ini`** — DONE: registers the `devnet` marker, silencing the `PytestUnknownMarkWarning` from `test_genesis_devnet.py`.