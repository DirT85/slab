# Holder Forensics run

**Status (2026-12-15): Feature built and live mainnet check completed; holder graph incomplete on the default public RPC.** The provider returned HTTP 429 for `getTokenLargestAccounts`. No holder or relationship claim was invented.

## Live check

I selected mint `2s9ycNwMgVCB4SWtXmTu14w1ospd88MVYZdHLVEHLdVC` from [SolHeat's new Solana memecoins list](https://solheatmap.com/new-solana-memecoins), where it was listed on 2026-12-15. This is a mainnet, read-only investigation; the external listing is discovery context, not proof of a launch date. A bounded local-index walk scanned 3,000 mint signatures without reaching the first transaction, so the exact launch time remains unverified.

Using SLAB's default `solana_rpc` router provider and a local SQLite index, `holder_graph(mint, max_holders=3)` returned:

- Status: `incomplete`.
- Summary: `Largest holders unavailable; no holder relationships can be evaluated.`
- Coverage: 0 holder accounts available; 0 traced; 0 edges and 0 clusters.
- Reason: `getTokenLargestAccounts` returned HTTP 429 from the official public mainnet RPC. [Solana's RPC documentation](https://solana.com/developers/docs/rpc/http/gettokenlargestaccounts) says the public endpoints disable this method. The graph does not fall back to an unverified holder list.

The same router could verify these mint facts through `getAccountInfo` and `getTokenSupply`: Token-2022 program, 6 decimals, supply `999,822,329.761103`, mint authority revoked, freeze authority revoked. These were observed at `2026-12-15T17:10:10Z`. They do not establish holder relationships.

The Forensics page rendered the incomplete result and its limitations in headless Chromium. A separate local UI check with synthetic graph data verified canvas nodes, the phone table, and node selection with per-edge Solscan links; synthetic data is excluded from the live findings above.

## Verification

`pytest -q tests/test_chain.py tests/test_chain_graph.py` → **22 passed**. Tests cover direct and two-hop clusters, evidence on every edge, resumed index tracing, incomplete results under RPC limits, provider budgets, intent routing, and per-client route limits.

The broader run including `tests/test_api.py` had 28 passes and 2 failures: both API health assertions expected NVML GPU telemetry, which was unavailable in this worktree's test environment. The chain and graph tests passed in that run.

The real holder graph will require a permitted RPC provider that serves `getTokenLargestAccounts`, supplied through the existing provider router. No paid service or credential was activated.

## Launch forensics

**Live read-only check (2026-12-15): incomplete on three listed-today mints.** I selected the mints from [Heriux's new Solana tokens list](https://heriux.com/new/solana), which marked each “Since Dec 15.” That listing describes first pool activity; it does not prove mint creation time. SLAB's `account_kind` independently returned `kind=mint` and Token-2022 program for each mint. All chain requests used the existing quota-managed router and a small local SQLite index. No key, paid provider, or trading transaction was used.

| Listed token | Mint | Furthest saved launch walk | Result for first 20 transactions |
| --- | --- | ---: | --- |
| ElonMuskCoin | `22dUDDD6nXsSKBPifdjbE1uDA8ErmA6UVLi5CuXaL4Ev` | 25,000 mint signatures | `incomplete`; creation not reached, 0 transactions decoded, 0 recipients or signals reported |
| Obee | `Ap6rbs1rtGeLnanY5412u42JCjcvGQEH1zeugUMsLpdG` | 2,000 mint signatures | `incomplete`; creation not reached, 0 transactions decoded, 0 recipients or signals reported |
| NFA computer | `ir7oJ3fKfBSpiV9QQa7WTaa52NpcTBk3ffq444Xpump` | 2,000 mint signatures | `incomplete`; creation not reached, 0 transactions decoded, 0 recipients or signals reported |

The default `api.mainnet-beta.solana.com` endpoint timed out on `getSignaturesForAddress` for the first two mints (20-second read timeout) and then entered router backoff for the third. A bounded retry through the official `api.mainnet.solana.com` endpoint, still under the same router budget, returned the signature pages above. Even the low-volume listed mint had more than 25,000 mint-address signatures, so the premise that every listed-today mint is cheap to walk to creation did not hold for these samples. The saved walk can resume on later requests. Until creation and the early transaction window are reached, the endpoint correctly makes no buyer or bundle claim.

The Launch page and API were exercised against a fake RPC dataset with explicit creation, same-slot receipts, shared and creator funding, and a later balance decrease. Those are test fixtures, not live findings. `node --check apps/web/static/forensics.js` passed. `.venv/bin/python -m pytest -q tests/test_chain.py tests/test_chain_graph.py tests/test_chain_launch.py` → **27 passed**.

## Viewer-triggered live sample (2026-12-15)

The optional Forensics panel samples the [Pump program ID published by Pump](https://github.com/pump-fun/pump-public-docs/blob/main/docs/PUMP_PROGRAM_README.md), `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P`. An on-chain `getAccountInfo` read through the public RPC returned `executable: true` and owner `BPFLoaderUpgradeab1e11111111111111111111111`; `getSignaturesForAddress` also returned recent mainnet transactions for that address. The panel calls the API only while visible. Each viewer-triggered poll samples at most two of the latest 30 Pump transactions, so it is deliberately **not a complete launch feed**.

One live read using the default public RPC returned no recent signatures, so the panel showed zero sampled transactions and zero launches. A second read using the official `https://api.mainnet.solana.com` public endpoint sampled one parsed transaction and found zero mint creations. No launch or flag was invented. The isolated feed has a 5% daily public-RPC slice, one request per second, and a five-minute pause after HTTP 429; its router has no Helius provider. No daemon or background poll was installed.

The full local suite reached **67 passed, 1 skipped, 2 failed**. Both failures are existing `/health` assertions that require NVML GPU telemetry; NVML was unavailable in this worktree environment. Excluding that environment-specific API test file, **61 passed, 1 skipped**. The new feed, registry, and chat tests passed.
