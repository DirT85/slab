# Genesis run

**Status (2026-12-15): Published and independently reconstructed on devnet.**
The int8 model is stored in four SPL Record accounts, with an on-chain manifest
and generation registry. The records are sealed to the all-zero authority.
Solana's public devnet RPC returned HTTP 410 to `requestAirdrop`, so the owner
funded the devnet payer through a faucet. No mainnet SOL was used.

## Local preparation

- Source: first 128 examples from existing local TinyStories processed training
  slice at `data/processed/tinystories/train.jsonl`.
- Training: random-init `SlabModel`, one layer, dimension 32, two heads, byte
  vocabulary 259, CPU, 1,000 AdamW steps. Final training batch loss: 1.6427.
- Local checkpoint: `/tmp/slab-genesis-tiny/step_001000` (outside git).
- Int8 model blob: 24,768 bytes, 4 chunks (8,192, 8,192, 8,192, 192).
- Blob SHA-256: `7b02d5cac7855cbf3e6b77ae0bcf0ad156abfbb6ddde3b5e39005b6998398974`.
- Live devnet rent quote for weight records: 21,508,975 lamports each for
  three 8,225-byte accounts and 908,975 lamports for one 225-byte account;
  total 65,435,900 lamports (0.0654359 devnet SOL). Manifest and registry
  deposits and transaction fees are additional. The CLI preflight estimated
  72,463,075 lamports total account deposits before transaction fees.
- Local quantized reconstruction generated from `Once upon a time`:
  `, "I a big ther to the said, "I a big the said, "I a big a b`
  (tiny demonstration model; this is measured output, not a quality claim).
- Tests: `4 passed, 1 skipped` for pack round-trip, tamper detection, rent
  math, and default-skipped devnet integration.

## Live publication and verification

- Cluster: Solana devnet, genesis hash
  `EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG`.
- Payer: `5DgtT3KNu1i3JiqpSmnHUK7PmmtJeDBQd8Zu9UTPKG9u`.
- Faucet transfer: 500,000,000 devnet lamports, signature
  `3QeZeriM5qZZ4VTW6zNXL3nXXvQimqMEmZFUixursaqRsd2g6WWv6c8iK5674pC3cMZcvTqLcihBJZtsFbJaFZmh`.
- Manifest: `CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj`.
- Registry: `9j4Jq5HTpg81kyes2CRbpG81t1xkFEbdudztmA216U3q`.
- Weight records, in order:
  1. `2h7kswzVBMuXc2PiLt42ft9oPFg1KP2SQ14JSjjWq6Hc` (8,192 bytes)
  2. `DXdwYXLaro5Ri1P1UGBmfswfW1eNmJQqtXyGcKAytfNw` (8,192 bytes)
  3. `8cJvPHkVQ2bxNLbLqahicJX8a9GCaHkdUgoq3uNxZeBT` (8,192 bytes)
  4. `CVBmpcjekQBtmxUa14BzH6ppo2tRSrcQZa96tbz2ogmC` (192 bytes)
- Record balances sum to **72,347,200 lamports (0.0723472 devnet SOL)**:
  65,435,900 weight rent, 5,834,950 manifest rent, 1,076,350 registry rent.
  The payer went from 500,000,000 to 427,372,800 lamports, a difference of
  72,627,200; the other 280,000 lamports were transaction fees.
- All six accounts have the SPL Record owner and all-zero authority. On-chain
  registry states `SLAB-GENESIS-TINY`, `solana-native`, the manifest locator,
  null parent, and the blob SHA-256 shown above.
- `scripts/genesis verify CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj`:
  `{"verified": true, "generation": "SLAB-GENESIS-TINY", "blob_sha256": "7b02d5cac7855cbf3e6b77ae0bcf0ad156abfbb6ddde3b5e39005b6998398974", "bytes": 24768, "chunks": 4}`
- `scripts/genesis generate CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj "Once upon a time"`
  generated: `, "I a big ther to the said, "I a big th`
- Full Genesis test suite with live `@pytest.mark.devnet` enabled: 5 passed.
  It fetched the weights using RPC account reads, verified hashes, and ran
  CPU inference.

### Publication transaction signatures

All 50 successful publication signatures, in chain order (the faucet transfer is excluded):

1. `qzCqvv8epKhBdyaRAqcVcwCsocDxchmoi8gtmeX8zULNzCELyhKgDoCNCY5z4m8yNcfVHfhnNEhYn3D3bg225dq`
2. `2u81oz7x77j8khgqNvAoPdpx4o8DxkSZ5htTPqsDt8cQ7p8PJhe79wngykxFUayq5XjGYcGs1Pi6wtXWgSny2hDk`
3. `2bRrJRgGKSuRazXpRKQzz81WjGt8vZXzTZjoJX8tmEoGcGmnknQYvuvknSYqMowuAEEdxUZ6uUW472JWBcTPNggG`
4. `31Zb9HzEdrnNnV99Poq6NwTzTmDQFBSMas8uR6zW4CK97PWHgynBoGALkcVkQLWugfe2HL4mwcgciXWYAhkhRLtj`
5. `2D4vQnrobResTURkHAp156QLKgDyohPDb9Qk3164SrYj2tiYN5aAniZtfKwKyFg4zZiExmtc2fGyRQavp5QrUTQ2`
6. `5xrdrHphLYuemQzRRymhs13ZYcWMqzsP1rhVRzkG21iUQzoUaud47V7eXfm1PU8JVN2Kqz7Ju7ySB3PfvdKBTrpH`
7. `4kDSx5LjfduyLA4u8zux6fzJYKvYiWK3VoPUsPqupuqxgRRWXrysM4ij7jWkt17hqceE6RQdyc87CdXt15RENtWx`
8. `4aa2UVf4Zu65aM4TB1535Edo1w2THw9W7ttQShPBSuq6NHLA4vCWVWbpLxHPTsaRi6gSdAzJuAD8EjLqytWh1EyY`
9. `3j5rnUQWmEHQMXUh6ESmqXdx2BD9m9np8MyQX27b5JjrwCcAUbqSkNk3kJzyrfSAw2TFjhX4jTzfdydghCMKdeDM`
10. `2aajcJt6XbZrwr7sg4KtecFUSJLKvfAgWs9Q6gWiZWy3MBwGBXd5FXuZCJ7zKukNb9wkS8tuLwwwSeFBD4SURgtv`
11. `5cU72Q8ebywDLo3TizUc4KKkKaqqZAghQQL7m1KLoRMMYF34gAuhRCJRJXpGqognsKixfqN1aW1AMD6STj8xDg2T`
12. `2rdMDQnFCKQKd6aSAAHNgfXzWCGxpZbKd9wmwNTtK29Hdsb7t3zkbSA2buqXKPY1x147pETMWFNpcHLme2wVaiSx`
13. `u6Ec1m4kL9Jw4LXUcbQcTXoEdmrWMokXEbGvCi18t6Hcq3Rji6iPCEvg5RPERAhSY7HCchQfSFoq8uSdpNMr1B2`
14. `2uRyVQ3Xo3E41bAvr17RTEKLsort1Ag5CkEATwyK9D8tWKKs5VKhxN9f8BnMndRZ8n7T5oEkuzVwBL7Sm4FJtEar`
15. `3vhxiM8bdRPZdc2d4i5V9o1djZcmcfmtche4RVNMC2GmjyUjbgjNV3SD3TNEFNGXD2nBz8LUCMJ5Ggch6pVGrKU5`
16. `2esL5LwoWfDwFJMyNs6u1Mo8V1F6fJFwSkBdbmQSSta2EFyKxx1DhVGDGWJR5d3dRKjpVYPKyZDUm7p5CE9QPPiA`
17. `3gXNYZy4oVw15SbNtyg6g9kJSpjGDA61r2tgAoRWYfU7x46bL2ak8s2y8fddLxjKHbtB1C5y1EL8QuMmwfyLwmMi`
18. `2VZKULWs8rnT14d93oDV6PPirvrcruT3Ac42VCAhvB7JZNTCy8oQRLR5RWjGjG5UqDLpS5tCW1MSpkFzbPV1kaWT`
19. `3QKy3NsVU7PRoUdNPUsggPv96fT1kMBJCYFZbwaQGSAkMHdY3YzN1M9TupJMbcLapS6HT66CuZ9oELRUKXdDUm9P`
20. `38dGic68n76asGXrW7rpFXeqyayUTN1GBtGLViVLxktpZwjwewgjkoGgSjaeq1EQKydGTYffdChngiSEyrP2MQH3`
21. `5RFtp8bP3Ruqdy8HT7HeApRMvxA6aKPRfruXY5XzjW2JBoupa9mdfUyJB3suY21rXwr7o1MVAfQA6HhwhUpE2Ezs`
22. `45pAq5nzvP2YUxCp6RRMri4pvR8dAmNroBm72MpoxFJEZTwz1XZXoZZCX3PZXgnxyAnqpLct3PuHNPM7pmbfrmqm`
23. `3kGKN3BS265d8RhR7wUrWtPS9tDZWCwFS6jcdyhQRL7mMzwVHC9mm2ARBQKQPQeNhETDoevG3n3KqTUDdjHKFBNJ`
24. `4UjwDLRQdt2H6pzuP2on6iCWCYeVZcm6wbhVfwLyNPmxLRd5U4cb9Ko1FMPXfHcmmG38iY8FM8P5vbQB58Ac3fNG`
25. `5Pw4ebCAdj3Yqw9vDrDgquxrFVFNj1mZYnofytPjMUuta4VUsFYP7TE1jA6Crm46AgMtR1SAz3NJY53aaGubzUeJ`
26. `29hfyk6Fc3hUGY5CKZgYhk7Z24WC6G5Cw7qXmHx6X2VoCExXcnBhcRPTzNWEiFghYcWYPXHUEk1xDzWyfRdNH285`
27. `3w5gERAQGUh1daDXZcWDrWMjw5XZGuj5PKKp6o1YTDutAxgN2vA3wJxJcD7nrKWh8Kc5mxuCBZp3PTdQkWvaY2r3`
28. `5gqHFNhtZau2RePEhDfFbCH4aRrp2W5d2G1WBMyRqenufN8rWM4KDckj9KhrorL35Nf5tgKDJDV8T1pW7P7En1Xj`
29. `4qZv2rbXrsqake4ciZGoRfvHXi8nxFyJi4hGZC8FpEfc6dgnUR6ihivDGkZXRria75PeBGvpT4TwEMp8ibLikCdp`
30. `FBtjEntDLBB4janQHjxGMSHkKmfJomkEZ1Xeecxz4VHDd6H5bgW1KEr6UcDt6aGnLgiLBDmgj5Jo4BEGjMwywfw`
31. `p4xs1QUSLF1fRyw4KL9D9HXyDfVcGWwXFUxoy5KbefWxZHsvbox5KTctp6GwFycSSoN5w7JcBaCE6BH4ovftXiB`
32. `44zjRyncHEJTLUt5FNWMgM6Tz6bZqYCXQFXv49f6qbjcDEJih4GCe9HYKpACZQXczyMfvp9e3MEHbuJ8DGNyZHVG`
33. `2MPt4qgi4sQyDU9gGDbpSto2MnBzgdJfFphzfVjsfe6ciTHQj8ysjED8FZJjmcHxv2dhhffsJG3Wb9EBXHYF9zCA`
34. `63wRjZsKd8mysM8DpS1bsEQXHGYbbtWJBB9kATE6cWHqo3e6MoH74NfxZeynrwNv8oxSsfd3hSxYoXanCLRYivm8`
35. `ivGEcoLQJqyhwCZ4uvCiaMEupYjhgWqUSGZcHi4m6MjGS8LaT99xkvJh9Bv8ptm6mQUM9fUGEs1HZ8RqTiBCR6M`
36. `3KN4SeYAc6ghsyCdebAKRuRACdHuKe4oAqyHZNhgs6j5zRZ5J1nmdzg5GtiCKMHR5HSvn6Xpdxudvm78WMQU4npE`
37. `47KUF9tscxAuviWR52vUgEAFwezoUjGaMRmypG631eowQdQbsN7GZRtYuZrW1ZBL5WNcqwe1ydNx9KJqLsNoKePF`
38. `3Jnv5Bu67smYT6GCqU1jU9KHFg2LfdNLAdE1EWwE77VYyVt92iwv6tAJnhM5ptMp3uToaXG46gsJkQXohCePSCQT`
39. `2pBV2JWE3ZNR3cxMztvwJNKd1ugiYZRdnXX5ri6meDFJDVaSZtubyFs1AAiEo657LH4ozYodekzyurJzumBD41oc`
40. `5PobfbBK2Kmy3EJy83VMDkFLx4Uau7BSPuA1v7XYktDygwnEb3KbKoR77ve7qco1sCzXf6Gis8dRmamkMacXWbMq`
41. `2XqNNjbTCnMuegsnSXEuSKM8MEYbaw5pPsZr9RGkQ5BFNWk8AyGoKmWWwAXScKgg1TC9zgDvyNftmFsvP6EURTjD`
42. `4fH154C2sShXA87dpA3vK3mhba66CnGvZhuWE5oPm4p6LZ2Kj5sUv28Y793HHFgfdXmYwdu47uosNCksb41n3Ytx`
43. `5RiG9bcdiezw1uPjqfwEcwGsH964aDXF3YHfF5E2WUhVJm7FEDAQssv4SYkhsuWnxaWDMdjwinZQt4GT7QPJq1um`
44. `4mEgBZxrqViB74yBrtZhxnec3S2ic4mCT8L97SNuaLsrvBKvnWHrQb5RhPNdhbYjRe12ayFt4CoLLvFeyNj9nmHj`
45. `5XUUi5cxAMdSv3RhZwEzLFtqH1MijQBbB5PxhBBHeNAiwTD3ExgamAvnBnvnaJo5qx42TaZb39JNiCLVz5u7FjxR`
46. `5Gkc9ydHcWVUcJnSe6DmB5grrs3ZxosxV6WhMc6mAFwUaLv24jAtTzLhHhHPxmFJttATEXTwdtcMvJXvUwbxuGTu`
47. `57tSu24Ye8u6pekJzen4TT3dZRWAnaFYawMHVdNVDvqe1Kg8sJ1CCJR9hAC3wcuUBd5JHgLHgVvY64xJtjdCSRRW`
48. `AZ6E2NwLGTa2BSPEuNuMqfqCYqd493SD7WeqxLg8FqENBXrTMyEBTqrQZUhMxgEDctZc41FD5NK6TFmzBebft3v`
49. `4CE2DemJDENk1sQFU23jroAjHNFH9nm6E4ccyNsnmxLbzyiWJMDuoaHbtGSEKt5BmCRF2eRb4ZRdkcUt58GuEW3T`
50. `4kiTVh5KaULLQfo9toXpfczGWcRKTrKvd9xmvVYqaihrnxfpq7PBH8M9auwQ8RVLe61DrGdeSR3sURxyZARnAcWB`

## Browser inference

Measured on 2026-12-15 using the Genesis page in headless Chromium against
`http://127.0.0.1:8765/static/genesis.html`. The page read the registry,
manifest, and four weight accounts directly through Solana devnet
`getMultipleAccounts`; WebCrypto verified the tokenizer, every chunk, and the
whole blob. The page did not request inference from SLAB's API.

- Browser load and verification: **402.9 ms** wall time from clicking
  “Run in my browser” until “Hashes verified. Weights loaded into this browser.”
- Browser CPU inference: **40 tokens in 69.9 ms** (greedy, prompt
  `Once upon a time`). The displayed output was:
  `Once upon a time, "I a big ther to the said, "I a big th`
- The first 20 browser greedy token IDs were
  `[47, 35, 37, 76, 35, 100, 35, 101, 108, 106, 35, 119, 107, 104, 117, 35, 119, 114, 35, 119]`,
  identical to Python's quantized `SlabModel` for the same prompt.
- The live `/genesis/verify` API returned 24,768 verified bytes, four chunks,
  the recorded SHA-256, and **72,347,200 lamports** across the weight,
  manifest, and registry accounts. The page rendered all four weight account
  explorer links. The API caches verification for five minutes.
- `SLAB_GENESIS_MANIFEST=CuZKBGuykU7v4UVKHvPuWxSCCrT66cm6e3QsrEYuxxPj
  .venv/bin/python -m pytest -q tests/test_genesis_*.py` → **8 passed**.

## M1 devnet generation registry (2026-12-15)

The latest M1 checkpoint at `checkpoints/m1/step_001200` was registered as **SLAB-M1-001200**, with parent `SLAB-GENESIS-TINY`. Its exact `model.safetensors` file is 352,406,776 bytes, has 88,099,584 parameters, and SHA-256 `c6b39496e8585afa7534555b39404b930189926189434223a85d424d1daa173e`. The checkpoint metadata reports validation loss 2.1234284341335297 and 9,848,832 tokens seen. The hash was recomputed from the file before publication and matched metadata.

- Storage provider: `local-pending`, locator `local-pending://m1/step_001200/model.safetensors`. This means the weights are not yet publicly retrievable. The Genesis page can compare a user-selected local file with the on-chain hash.
- Devnet native-storage comparison: live rent calls quoted 21,508,975 lamports for an 8,192-byte payload record and 8,963,575 lamports for the 3,320-byte tail. For 43,018 full records plus the tail, the extrapolated deposit is **925,282,050,125 lamports (925.282050125 devnet SOL)**, excluding manifest, registry, and transaction fees. The quote and its inputs are in the record notes; no weight records were created for M1.
- Immutable registry account: `C7NUsfYtPak2WztrEW1UYdctf5rUkniX7xtrHZBKuSM4`; deposit 2,384,450 lamports. It was read back after sealing.
- Devnet transaction signatures: `3MQrNhxUhm74P675xPemv3QvnXRimuzLWUZzZdGkMQGNF32Lx8WgUFPyr69B7JCjaqG2vAALMFHBj2hVoUtPkbaK`, `63UNBwPcNMSgS427W8tLonPiLjuDthh4DnRSYKCx6xD62HJoA2qeZ2csfzCst73VKiwQ7YuipNM1bP9bSPugsmTr`, `8cG1SJRmqto41oXJbyyMb4gnCiZbJMi6rJutUUPSLewCfz7zrdyPPZeCESy632yBCXQq8PVtct883zPosqGLCYF`.
- Live `GET /genesis/generations` returned both Genesis and M1, including M1's provider, hash, evaluation, parameter count, and devnet registry link.

## Chat check (2026-12-15)

The new root chat page was rendered in headless Chromium at a 390 × 844 phone viewport. Its navigation, message area, composer, and Send button fit without horizontal overflow. The browser screenshot was saved temporarily at `/tmp/slab-chat-phone.png`. Chain intent and model routing tests passed, along with registry and existing Genesis route/browser tests: **8 passed** in the focused run. The model endpoint is non-streaming, so chat uses the existing `/generate` response.

A live local `/chat` request with `SLAB_CKPT_DIR=checkpoints`, prompt `Once upon a time`, one greedy token, returned `,` from the M1 model. Its response identified `SLAB-M1-001200`, 88,099,584 parameters, and the devnet registry link. This verifies the chat route can load the real checkpoint without using the GPU.

## Datasets — Solana developer book (2026-12-15)

Both corpora were built into `data/processed/` and registered in `data/dataset_registry.json`. The raw repositories are pinned to exact commits, and train/validation examples are separated by source page. Source files and fenced or indented code are excluded.

| Dataset | Pinned commit | License | Source pages / usable pages | Train examples | Validation examples | Validation chars/token |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| [Anchor documentation](https://github.com/solana-foundation/anchor) (`docs-v2/src/content/docs/`) | `bcc23b3d53cddae86db1a5aebe1d4ff758199cfc` | Apache-2.0 | 118 / 107 | 169 | 20 | 2.45410860163383 |
| [Program Examples](https://github.com/solana-developers/program-examples) (README.md only) | `4d799a794f270a11d265665ea91750578a37d74d` | MIT | 55 / 49 | 50 | 7 | 2.570075757575758 |

The Anchor archive was 76,343,747 bytes with SHA-256 `84eaca0d1ed5f8777076ccb2fa2e64f36efdd3bb08576ac720457f3b9fdd6d7a`. Its processed train/val files contain 328,633/45,963 characters. The Program Examples archive was 1,426,740 bytes with SHA-256 `a49aed6e3c1fbb364b2721395dd2ef368a1a0c552ecf32ecf293e561be436b54`. Its processed train/val files contain 77,183/10,856 characters. The registry records output hashes and rejection counts. Neither corpus includes `solana-foundation/solana-com`.

`solana-dev` now declares both new datasets in its training mix, validation on both, and replay/forgetting checks for Solana docs and TinyStories. The shared data files are present and `objective_ready` reports ready. The autonomy loop still selects `solana-docs` directly; its required transition is recorded in `DECISIONS.md` for Anvil.

## Datasets — chat and more Solana books (2026-12-15)

Built on CPU into `data`; all three datasets appear in that directory's `dataset_registry.json`. No model training was started. The Solana archives contain prose only after the shared Markdown cleaner removes code, tables, and URLs. Validation is held out by conversation tree for chat and by source page for the two books.

| Dataset | Pinned revision | License | Raw / usable units | Train | Validation |
| --- | --- | --- | ---: | ---: | ---: |
| [OpenAssistant OASST2](https://huggingface.co/datasets/OpenAssistant/oasst2/tree/179dd21fc55192153d94adb0e0ce8f69e222bf75) | `179dd21fc55192153d94adb0e0ce8f69e222bf75` | Apache-2.0 | 13,854 trees / 5,062 reviewed English conversations | 4,563 | 499 |
| [SPL Token README pages](https://github.com/solana-program/token/tree/a33cf713bb4372a7fdfd530deb43d72db6c5b939) | `a33cf713bb4372a7fdfd530deb43d72db6c5b939` | Apache-2.0 | 7 pages / 6 usable | 5 | 1 |
| [Solana Dev Skill reference guides](https://github.com/solana-foundation/solana-dev-skill/tree/a21c280e4e4175a496169fd8c63660da1ccf724d) | `a21c280e4e4175a496169fd8c63660da1ccf724d` | MIT | 36 pages / 36 usable | 95 | 6 |

The raw archive hashes are OASST2 `7a886a16ccfc1173c4f00a6897523e3c95b2785a86ee44a18a98f4f2807ee29b` (54,370,156 bytes), SPL Token `61e4747a19a78583e31bfd98936b18b2bf26717b4364ffa40ec6fb10330344be` (3,045,637 bytes), and Solana Dev Skill `d1dc7042126f459cbd7335bd18d3c9e779c5774d9be874570decbdd00930049f` (1,259,182 bytes). The registry has processed train/val hashes and rejection counts. OASST2 filtering kept 5,062 trees; 8,792 had no acceptable reviewed conversation under the quality, toxicity, language, and deletion rules.

`solana-dev` now mixes in the two books and evaluates both. The subsequent `chat` objective trains on OASST2 and replays TinyStories, Solana docs, Anchor docs, and Program Examples, with forgetting checks on all four. `objective_ready` reported both objectives ready. The model chat route now formats `User: ...\nSLAB:` and stops before the next `\nUser:`; chain tool routing remains intact. The full offline test suite passed: 122 passed, 1 skipped.

## One-shot token signals (2026-12-15)

The Chain tools page now has a read-only Rug check scorecard, and the same `rug_check` intent routes through chat. Each check caps routed RPC attempts at 16 and DexScreener requests at one; cache hits use no upstream call. It reports mint/freeze authority, top visible holder share, creation fee payer and current holdings when verified, bounded shared funding among early recipients, liquidity and pair age, and material Token-2022 extensions. Thresholds are 40/70% for top-ten share, 10/25% for creator holdings, two/three shared-funder wallets for caution/risk, $50k/$10k liquidity, and 24/2 hours pair age. Missing data stays `unknown`, and the scorecard gives signal counts without a token verdict. A CPU-only headless layout check found 390px content width within a 390px viewport. In a read-only public-RPC check of the mainnet [USDC mint](https://solscan.io/token/EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v) with Helius disabled, the snapshot reported 2 risk signals (active mint and freeze authorities), 0 caution, and 3 unknown (largest accounts, creation fee payer/current holdings, and early funding); DexScreener reported roughly $511k liquidity for the most liquid pair. It used 7 RPC attempts and one market call. This is a snapshot of account controls and data availability, not a safety verdict. Full offline suite: 132 passed, 1 skipped.

## Shared chain intelligence (2026-12-16)

The website, Telegram and chain question router now share a bounded bubble map and wallet relationship backend. A map uses a maximum of one 250-account Helius holder page, 24 routed RPC reads, and four new funding traces among eight selected wallets. Funding edges carry verified transaction links; shared funding and creation fee payment are labeled as address relationships, never proof of ownership. The website has a pan, zoom and evidence view; Telegram renders the same data to a PNG without GPU use. Parsed Helius transactions are stored in the existing local chain index. The owner credits page and `/credits` show the shared SLAB ledger, while the owner page also shows method and investigation totals.

Read-only mainnet check of the Solana-native [BONK mint](https://phantom.com/tokens/solana/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263): **30 holder bubbles, 270 visible token accounts, and 1 of 8 selected funding histories traced**. The largest-ten token-account share was 40.7% from the available largest-account data. The Helius account page was full, so the map reports an incomplete holder census. No shared first-SOL funding group was verified in that bounded sample. The bubble page now provides direct map actions for mints found by SLAB's existing viewer-triggered Solana launch feed; the Forensics launch rows also link to the map. At the end of the check the SLAB ledger showed **46 credits today and 49 this month**, including previously recorded usage. The configured default allocation left 9,954 daily and 299,951 monthly SLAB credits. Helius account-wide remaining credits could not be verified: no `SLAB_HELIUS_PROJECT_ID` is configured, and the RPC response supplied no usage headers. When a project ID is configured, Admin usage is checked and the router fails closed if it cannot be read; until then the account balance remains visibly unverified. No subscription change or payment was made.

The new page and the cached live map were visually checked in CPU-only headless Chromium at 390 × 844. The full offline suite passed: **158 passed, 1 skipped**. Worktree coordination check found `main` at `4821fc6`, `chain` at `ebd9bd9`, and this `genesis` branch based on `4821fc6`. No training process, model checkpoint, or other worktree was modified.
