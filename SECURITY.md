# Security

- No keys, seed phrases or wallet files are ever stored in this repo. Keys live in
  `~/.config/slab/` with `chmod 600` and are read at runtime.
- The API binds to `127.0.0.1` by default. The public proxy (`apps/public/proxy.py`)
  only forwards a fixed allow-list of read-only routes, with per-visitor rate limits.
- Owner-only pages need an owner token.
- Publishing to Solana runs on **devnet only**. Nothing in this repo spends mainnet SOL.
- SLAB gives no financial advice.

Found a problem? Open a private GitHub security advisory on this repo.
