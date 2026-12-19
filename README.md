# SLAB — Self-Learning AI Bot

**Born blank. Built to learn.**

SLAB is an experimental, independently trained, continuously evolving artificial
intelligence. It starts from randomly initialized neural weights, learns from
legally usable public data, evaluates its own improvements objectively, and
publishes verifiable model generations. It is not a wrapper around any
commercial AI API.

## Status

Milestone: **M2 / M2.5 / M3 done; M4 Genesis on devnet + M1 registration merged.**
See [PROJECT_STATE.md](PROJECT_STATE.md) for live status and
[GAP-AUDIT.md](docs/GAP-AUDIT.md) for a criterion-by-criterion audit.

## Install

Needs Linux or macOS and Python 3.12. An NVIDIA GPU is only needed for training.

```bash
git clone <this repo> slab && cd slab
python3.12 -m venv .venv && source .venv/bin/activate
pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu  # skip on a CUDA machine
pip install -r requirements.txt
python -m pytest -q                                                    # should pass
```

## Rebuild SLAB's brain from Solana

Anyone can pull the brain off Solana devnet and run it. Reading the chain is
free and no wallet is needed.

```bash
# download every piece, check the sha256, save a normal checkpoint
./scripts/slab ledger-fetch <manifest address> --out rebuilt/
# or download and ask it something in one step
./scripts/slab ledger-chat <manifest address> "What is Solana?"
```

Use a free [Helius](https://helius.dev) key: put its devnet URL in
`~/.config/slab/helius.key` and add `--rpc helius`. The full brain then takes about
12 minutes. Without a key it uses the public devnet RPC, which allows only about
1 piece a second (days for the full brain).
Try it first on `ETV79MbeYdaztQjLJE5MsYdCBh6JXnTckB2U8WENkmdi`, a 2 MB speed test with
random weights (rebuilds in seconds and outputs gibberish by design).

## Keys (all optional)

Keys live outside the repo in `~/.config/slab/` (`chmod 600`), never in the code:
`helius.key` (faster chain reads), `telegram.key` (Telegram bot),
`devnet-keypair.json` (only for publishing to devnet). Nothing here spends mainnet SOL.

## Quick start

```bash
./scripts/slab doctor      # hardware + dependency check
./scripts/slab start       # API + dashboard on 127.0.0.1:8000
./scripts/slab train       # short real training run (BALANCED profile)
./scripts/slab status      # training/telemetry status
```

Dashboard: http://127.0.0.1:8000 (loopback only by design; see SECURITY.md).

## Telegram bot

Create a bot with [@BotFather](https://t.me/BotFather), save its token in `~/.config/slab/telegram.key`, and run `chmod 600 ~/.config/slab/telegram.key`. Start it with `python -m apps.telegram` from this project using its existing virtual environment. In BotFather, `/setprivacy` can stay **ON**: the bot receives commands, mentions, and replies in groups. Use `/scan <mint>` for an evidence-linked token signal scorecard; mention or reply to the bot for chat. A bare mint address also triggers a scan in DMs, or in groups with privacy mode OFF (Telegram does not deliver ordinary group messages to privacy-mode bots). The optional user service template is [infra/slab-telegram.service](infra/slab-telegram.service); it is not installed or enabled automatically.

Token investigations: `/scan <mint>` shows the scorecard, `/bubble <mint>` sends a PNG bubble map, and `/holders <mint>` lists the visible holder shares. Wallet and funding investigations use `/wallet <address>` and `/trace <address>`. `/volume`, `/activity`, `/credits`, `/brain`, `/evolution`, and `/treasury` report the corresponding live or local status. The same bubble graph is interactive at `/static/bubble.html`; click a node for account or transaction evidence. Telegram PNG rendering uses the system `rsvg-convert` program on CPU. If it is unavailable, the bot sends the map summary as text.

## Helius credit controls

SLAB reads native Solana RPC and its local cache/index first, then uses the existing private Helius key for additional holder coverage or RPC fallback. All requests are read-only. Its credit ledger is shared by the website and Telegram through the chain SQLite database. Defaults are **300,000 SLAB credits per UTC calendar month**, **10,000 per UTC day**, **3 requests/second** across processes, and a **1,000-credit account reserve** when provider-wide usage is available. Configure these with `SLAB_HELIUS_MONTHLY_CREDITS`, `SLAB_HELIUS_DAILY_CREDITS`, `SLAB_HELIUS_RPS`, and `SLAB_HELIUS_ACCOUNT_BUFFER`. The ledger reserves credits before each Helius attempt and stops at the configured limit; failures remain counted conservatively. It records the method and investigation, including 10-credit holder API calls, and imports older Helius usage from the chain database.

To verify account-wide included credits used by other applications, set `SLAB_HELIUS_PROJECT_ID` to the Helius project ID if its [Admin usage API](https://docs.rs/helius/latest/src/helius/admin.rs.html) is enabled for that project. SLAB refreshes the account balance every five minutes and stops using Helius if that configured check is unavailable or the included balance reaches the reserve. Without a project ID, `/credits` and the Chain tools page mark account-wide usage **unverified**; the local SLAB allocation still has a hard cutoff. Helius does not expose a credit balance in the ordinary RPC response used here. The owner dashboard shows per-method and per-investigation ledger rows when the owner token is present. SLAB records 50%, 75%, and 90% budget warnings; set `SLAB_TELEGRAM_OWNER_CHAT_ID` to send them to the owner chat. No subscription upgrade or external payment is performed.

## Layout

- `apps/` — runnable services: `api` (FastAPI), `trainer`, `web` (dashboard)
- `packages/` — libraries: `model`, `tokenizer`, `inference`, `datasets`,
  `evaluation`, `telemetry`, ...
- `scripts/slab` — project control CLI
- `tests/` — pytest suite
- `configs/` — training/model configuration (YAML/JSON)
- `docs/` — extended documentation

## Ground rules

- No fabricated metrics or faked functionality, ever. Real numbers only.
- Training runs locally or on short rented GPU sessions; reading the chain is free.
- Model weights are trained from random initialization; pretrained weights are
  never relabeled as SLAB.
- See [DECISIONS.md](DECISIONS.md) and [SECURITY.md](SECURITY.md).
