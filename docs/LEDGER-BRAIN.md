# SLAB ledger brain — devnet trial

**Status (2026-12-16): tiny trial complete. The 235,963,392-parameter brain was not uploaded.** All writes in this trial used Solana devnet, whose genesis hash was checked as `EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG`. The SPL Noop program was executable there. The publisher refuses other cluster hashes and has a `--max-sol` cap; the trial used `--max-sol 0.1`.

## Method

`slab ledger-publish` packs a checkpoint with the existing int8 quantizer. The packed model manifest, quantized weights and tokenizer JSON (for BPE models) form one hashed bundle. It splits that bundle into pieces. Each legacy transaction carries one `SLB1` header (8-byte upload ID, u32 index, u32 total), one piece, and a read-only upload anchor key in an SPL Noop instruction. Binary search over a signed transaction measured **1,009 payload bytes per transaction**, giving a 1,232-byte serialized transaction. The anchor makes transactions discoverable with `getSignaturesForAddress`.

A sealed SPL Record account stores the small canonical ledger manifest: bundle SHA-256, piece size and count, anchor, SHA-256 over ordered piece digests, and first/last slot. The registry uses `solana-ledger` and points to that manifest. `ledger-fetch` checks the piece headers and count, piece digest root, whole bundle SHA-256, tokenizer, and model tensor hashes before saving a normal checkpoint. Its transaction cache and the publisher's progress file are under ignored `run/ledger/`.

The publisher now keeps up to 100 sends in flight, confirms them through batched `getSignatureStatuses` calls, backs off on rate limits, and retries unconfirmed pieces after their blockhash expires. Each send is journaled locally for crash recovery; the JSON progress file exposes generation, upload ID, anchor, counts, byte sizes, timestamps, spend, status, error, confirmed pieces and pending pieces. The pipeline was added after this trial and has only been exercised with a fake RPC; its live throughput remains unmeasured.

## Live evidence

- The public devnet RPC returned `getTransaction` for the Genesis faucet signature `3QeZeriM5qZZ4VTW6zNXL3nXXvQimqMEmZFUixursaqRsd2g6WWv6c8iK5674pC3cMZcvTqLcihBJZtsFbJaFZmh`, recorded on 2026-12-15. This demonstrates roughly one day of retained history, **not a long-term retention guarantee**. This remains the main risk for a large upload.
- Trial source: `/tmp/slab-genesis-tiny/step_001000`. Bundle: **26,670 bytes**, 27 pieces, SHA-256 `e9ad48c4c9970814649843f33bf30ac8266f4e751f1891f25d08646ce1d8211c`. Its dry-run estimate was 2,840,125 lamports, and the payer balance was 5,424,968,350 lamports before publication.
- Anchor: `2mCe8p9bCfaepTYyfsAP1wrjmWrgiV9BxYXiXeSLVSh3`. First piece signature: `2NBsaTGMCTkUE5eVRMs8F9KKoL1AMHafk8x2XXfyhVcbDEB7DSzBufAvA6Qs4egaVer7hsAmjSkHDy4P7ZKzJ6bc` (slot 533734364). Last: `4pMXGpETSGmXvBB1dGfXYBePiXmCi6FVnGAPM67oRPW1UVideTZ8TRySNCXFppiyzB2onF2X6Jj3oeX3BZy8qHkZ` (slot 533734608). Block times were 59 seconds apart, or **0.46 pieces/second** for the sequential trial publisher.
- Sealed manifest address: `7JJG5SaPRx3JZB6pwag9fWw4mfg6ESen4kz9hwZmY2d6`; first manifest transaction `4JxX9t491KxGzTXaXimiQEQbxkKkCcAXTGA4wWtwT261jxqRWeNF51PvFmG6gPamCPEQ1SacKs8upHYmWxKdPJLi`. Registry address: `DC4HcRydKD4Q6mugje67i12UhUy3Ge991iACA8FygdzX`; first registry transaction `3pcy4SpS7XM6RTs5ikyvLheD765y7TjoYJC4Fq9r8TnYyRXQ6C1KfQQxfbtzv4bA67NTzQDq16jXJMw5vpVfnZ2e`.
- Payer spend measured from balance difference: **2,729,400 lamports (0.0027294 devnet SOL)**, including fees and the manifest/registry rent deposits; below the 0.1 SOL trial ceiling.
- `ledger-fetch` discovered and verified all 27 transactions, then saved `/tmp/slab-ledger-trial/rebuilt`. First uncached fetch took **38.98 seconds**, about **684 bundle bytes/second**. The bundle SHA-256 matched the local packed source. The rebuilt `model.safetensors` SHA-256 was `c7ab7585ec6aaa00c10916c903dd4598fd3ed29f4dade02b22a394dc56ca57eb`, identical to a separately saved local int8 reconstruction.
- `ledger-chat ... 'Once upon a time' --tokens 40` returned: `Once upon a time, "I a big ther to the said, "I a big th`.

## Projection and limits

The accepted brain has 235,963,392 parameters; int8 weights alone need that many bytes. Adding its 2,323,786-byte tokenizer and the packed tensor/chunk manifest yields roughly **239–241 MB**, or **237,000–239,000 transactions** at 1,009 payload bytes each. Base fees are about **1.19 devnet SOL**, plus a small manifest/registry deposit and retries. At the trial's sequential 0.46 pieces/second, sending would take about **six days**. The new in-flight pipeline should improve this, but its live rate is unknown. At the trial's uncached fetch rate, a full reconstruction would take multiple days, subject to RPC rate limits and history retention. No full-brain publication was started.

The full offline suite passed after the final code changes: **164 passed, 1 skipped**. It required running outside the local filesystem sandbox because even a one-route FastAPI `TestClient` request hung inside that sandbox; the identical request succeeded outside it. Ledger tests use a fake RPC and cover piece framing, reassembly, resume, fee cap, and rejection of missing or altered data and a wrong manifest.

## 2 MB speed trial (2026-12-16)

A second, randomly initialized byte-tokenizer checkpoint with **1,951,936 parameters** was packed into a **1,976,652-byte bundle** (`SLAB-LEDGER-SPEED-2MB`). It was published on **devnet only** with `SLAB_RUN_DIR=run` and `--max-sol 0.05`. This is a speed probe, not a trained model or any part of the 235,963,392-parameter brain. Its website progress file is `run/ledger/b15ba9b2fa274f19.json` and ended with `status: done`.

- Upload ID: `b15ba9b2fa274f19`; anchor: `DazUx8aNXL8hvdSovPkL7yzsVKP18mjzYGnbhHZn3jEB`.
- **1,960 pieces** at 1,009 payload bytes/transaction. Bundle SHA-256: `b15ba9b2fa274f19c4f82634b27016c7a971c026c084c10905b7cf9886140e1f`.
- First piece signature: `54NexhrsTitaDbbwB7TK2XfPuLPyXJDTJBT9LQkK2XxXRQLCepMWi8CP1ySeipqdX7E9NppoF62VGXAnXr1EbjSV`; last: `3rrQiEv6TFF2V9Pk3NFQ4oyPQTVb9tJAjbBu4tRnQAuaTdyotg3eAtTA432SYxZnEXACaB1hFnbbwCDug6z18oK2`.
- Sealed manifest: `ETV79MbeYdaztQjLJE5MsYdCBh6JXnTckB2U8WENkmdi`; first manifest signature: `35tGpq3QiJ8KfPzvpYrfUpLQASnChEA1r92xeAaNJY3E6mEE9JNR5rxGA9CWAzTKvXj78bj3BXxUeCiKwmn8krpo`. Registry: `G3KSSxZrs9D1A6tV3xAVq1i66abQXFS3twNTQ19F9oZu`; first registry signature: `62WfQgRnxPe4bmx2LR3u5gZNRQV91sWNSSYh4uaAJPefbk2ZuwUHJEY7fTVW6o39YHz6zQWvhBApH8aDWaet5HEd`.
- Measured payer balance difference, including piece fees, retries, and the Record deposits: **12,425,300 lamports (0.0124253 devnet SOL)**, below the 0.05 SOL cap. Dry-run estimate was 12,525,725 lamports.
- Publication was resumed while tuning its send pace for public RPC rate limits. The final uninterrupted segment confirmed 1,294 pieces in 1,102.06 seconds: **1.174 pieces/second**. The whole trial took 2,270.92 seconds from first progress-file creation to completion, including two controlled resumes: **0.863 pieces/second**. At the final segment rate, **236,000 pieces would take about 55.8 hours** to publish; at this trial's whole-wall rate, about **76.0 hours**. These are public-devnet observations, not a promise of capacity.

`ledger-fetch` now uses a bounded pool of 20–50 parallel `getTransaction` calls (32 by default), a shared request pace and 429 backoff. It saves each successful transaction atomically in the ignored cache, so a later run resumes without refetching it. The default public devnet endpoint starts conservatively near 1.4 calls/second; a custom devnet RPC starts faster and adapts on 429. The first 32-worker and 20-worker cold-fetch attempts on public devnet cached **20 of 1,960** transactions before being stopped due to repeated rate limits. All 20 cached piece payloads matched the local bundle. A separate read-only check retrieved the sealed on-chain manifest, found **1,960 indexed signatures** at the anchor, and matched its bundle SHA-256 to the local packed source. **The 2 MB bundle was not fully fetched or rebuilt from the public RPC, so a full fetched-blob SHA match is not claimed.**

A paced single-call probe measured the public endpoint's `getTransaction` limit:

| Requested rate | Successful | HTTP/RPC 429 | Measured successful rate |
| --- | ---: | ---: | ---: |
| 1 call/s | 12/12 | 0 | 1.077/s |
| 2 calls/s | 9/12 | 3 | **1.595/s** |
| 4 calls/s | 4/12 | 8 | 1.387/s |

Even the best observed **1.595 fetched pieces/second** projects to **41.1 hours** for 236,000 pieces; a no-429 pace near 1 call/second projects to roughly **65.6 hours**. JSON-RPC batching did not bypass the limit: individual calls within a 20-call batch returned code 429. A free Helius **devnet** RPC is the next read-throughput option via `--rpc URL` or `SLAB_DEVNET_RPC`; the client still verifies the devnet genesis hash. The owner can choose that endpoint before any full-brain upload. No full-brain upload was started.

After the concurrent-fetch and pacing changes, the full offline suite passed: **165 passed, 1 skipped** (run outside the local sandbox because FastAPI `TestClient` hangs inside it). The fetch tests verify overlapping requests, cache reuse, and rejection of missing or altered pieces.
