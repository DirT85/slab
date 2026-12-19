"""Long-poll Telegram bridge for bounded chain scans and CPU-only SLAB chat.

No webhook or inbound port. Telegram credentials are never included in errors or logs.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from collections import defaultdict, deque
from pathlib import Path

from packages.chain import ask as chain_ask, cache, context, forensics, helius_credits, intelligence, metrics, readable, rugcheck, token_meta
from packages.chain.bubble_image import render_png
from packages.chain.router import get_router
from packages.common import CKPT_DIR

LOG = logging.getLogger("slab.telegram")
ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
COMMAND = re.compile(r"^/(scan|bubble|wallet|trace|holders|volume|activity|credits|brain|evolution|treasury|start|help)(?:@([A-Za-z0-9_]+))?(?:\s+|$)", re.I)
LIMITS = {"scans_per_hour": 20, "chats_per_hour": 30, "min_reply_gap_s": 2,
          "scan_cache_s": 300, "telegram_text_max": 4096, "poll_timeout_s": 25,
          "network_backoff_max_s": 60}
EMOJI = {"ok": "✅", "caution": "⚠️", "risk": "🔴", "unknown": "❔"}
HELP = ("SLAB is a Solana detective. Evidence shows observed relationships, not common ownership.\n"
        "/scan /bubble /holders <mint> · /wallet /trace <address> · /volume /activity\n"
        "/credits /brain /evolution /treasury · mention, reply, or DM to chat.")


class TelegramError(RuntimeError):
    pass


def load_token(path: Path | None = None) -> str:
    env = os.environ.get("SLAB_TELEGRAM_TOKEN", "").strip()
    if env:
        return env
    path = path or Path.home() / ".config/slab/telegram.key"
    try:
        if path.stat().st_mode & 0o077:
            raise TelegramError("Telegram token file must be private (chmod 600).")
        token = path.read_text().strip()
    except OSError:
        raise TelegramError("Telegram token file is missing or unreadable.") from None
    if not token:
        raise TelegramError("Telegram token file is empty.")
    return token


class TelegramAPI:
    def __init__(self, token: str, opener=None):
        self._base = f"https://api.telegram.org/bot{token}/"
        self._open = opener or urllib.request.urlopen

    def call(self, method: str, **payload):
        if method not in {"getMe", "getUpdates", "sendMessage"}:
            raise ValueError("unsupported Telegram method")
        payload = {key: value for key, value in payload.items() if value is not None}
        request = urllib.request.Request(self._base + method,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self._open(request, timeout=LIMITS["poll_timeout_s"] + 10) as response:
                body = json.load(response)
        except (urllib.error.URLError, OSError, ValueError):
            # urllib errors can contain the full token-bearing URL. Do not retain them.
            raise TelegramError("Telegram network request failed.") from None
        if not body.get("ok"):
            raise TelegramError("Telegram API request failed.")
        return body.get("result")

    def send_photo(self, chat_id: int, photo: bytes, caption: str, reply_to_message_id: int | None = None):
        """Multipart sendPhoto with an in-memory PNG; no temporary image files."""
        boundary = uuid.uuid4().hex
        from packages.chain.card import Html
        fields = {"chat_id": str(chat_id), "caption": caption if isinstance(caption, Html) else caption[:1024]}
        if isinstance(caption, Html):
            fields["parse_mode"] = "HTML"
        if reply_to_message_id is not None:
            fields["reply_to_message_id"] = str(reply_to_message_id)
        parts = []
        for key, value in fields.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
        webp = photo.startswith(b"RIFF") and photo[8:12] == b"WEBP"
        jpeg = photo.startswith(b"\xff\xd8\xff")
        extension, mime = ("webp", "webp") if webp else (("jpg", "jpeg") if jpeg else ("png", "png"))
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"slab-token.{extension}\"\r\nContent-Type: image/{mime}\r\n\r\n".encode() + photo + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        request = urllib.request.Request(self._base + "sendPhoto", data=b"".join(parts), method="POST",
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with self._open(request, timeout=35) as response:
                body = json.load(response)
        except (urllib.error.URLError, OSError, ValueError):
            raise TelegramError("Telegram photo request failed.") from None
        if not body.get("ok"):
            raise TelegramError("Telegram photo request failed.")
        return body.get("result")


class ChatLimits:
    def __init__(self):
        self._times = defaultdict(lambda: {"scan": deque(), "chat": deque()})
        self._last_reply = {}
        self._warned_until = {}

    def allow(self, chat_id: int, kind: str, now: float) -> tuple[bool, int, bool]:
        """Reserve one reply; return (allowed, wait minutes, send one warning)."""
        times = self._times[chat_id][kind]
        while times and times[0] <= now - 3600:
            times.popleft()
        cap = LIMITS["scans_per_hour"] if kind == "scan" else LIMITS["chats_per_hour"]
        hourly_wait = times[0] + 3600 - now if len(times) >= cap else 0
        gap_wait = self._last_reply.get(chat_id, float("-inf")) + LIMITS["min_reply_gap_s"] - now
        wait = max(hourly_wait, gap_wait, 0)
        if wait:
            warned = now >= self._warned_until.get(chat_id, 0)
            if warned:
                self._warned_until[chat_id] = now + (hourly_wait if hourly_wait else max(gap_wait, 1))
                self._last_reply[chat_id] = now
            return False, max(1, math.ceil(wait / 60)), warned
        times.append(now)
        self._last_reply[chat_id] = now
        return True, 0, False


def format_scan(mint: str, answer: dict) -> str:
    """Plain text stays below Telegram's 4096-character limit even with long source lines."""
    lines = [str(answer.get("summary") or "Signals unavailable.")[:250]]
    for signal in (answer.get("data") or {}).get("signals") or []:
        status = signal.get("status", "unknown")
        name = str(signal.get("name", "signal")).replace("_", " ")[:42]
        line = " ".join(str(signal.get("line") or "No details available.").split())[:280]
        lines.append(f"{EMOJI.get(status, EMOJI['unknown'])} {name}: {line}")
    link = f"https://solscan.io/token/{mint}"
    available = LIMITS["telegram_text_max"] - len(link) - 1
    body = "\n".join(lines)
    if len(body) > available:
        body = body[:available - 1] + "…"
    return body + "\n" + link


class Bot:
    def __init__(self, api: TelegramAPI, *, clock=time.time, sleep=time.sleep):
        self.api, self.clock, self.sleep = api, clock, sleep
        self.limits = ChatLimits()
        self.started_at = int(clock())
        self.bot_id = None
        self.username = ""
        self.offset = None
        self._generator = None

    def identify(self):
        me = self.api.call("getMe") or {}
        self.bot_id = me.get("id")
        self.username = str(me.get("username") or "").lower()

    def _send(self, chat_id: int, message_id: int, text: str):
        from packages.chain.card import Html
        html_mode = isinstance(text, Html)  # cards are built short; never cut through an HTML tag
        try:
            self.api.call("sendMessage", chat_id=chat_id, text=text if html_mode else text[:LIMITS["telegram_text_max"]],
                          reply_to_message_id=message_id, disable_web_page_preview=True,
                          parse_mode="HTML" if html_mode else None)
        except TelegramError:
            if not html_mode:
                raise
            import html as _h
            plain = _h.unescape(re.sub(r"<[^>]+>", "", text))  # Telegram refused the HTML: send the same card as text
            self.api.call("sendMessage", chat_id=chat_id, text=plain[:LIMITS["telegram_text_max"]],
                          reply_to_message_id=message_id, disable_web_page_preview=True)

    def _send_photo(self, chat_id: int, message_id: int, photo: bytes, caption: str):
        self.api.send_photo(chat_id, photo, caption, reply_to_message_id=message_id)

    def _model(self, question: str) -> str:
        from packages.model.checkpoint import serving_checkpoint
        want = serving_checkpoint(CKPT_DIR)
        if self._generator is not None and want is not None and Path(getattr(self._generator, "run", want)) != Path(want):
            self._generator = None  # a new brain was accepted/adopted: reload it
        if self._generator is None:
            from packages.inference.generate import SlabGenerator
            ck = want
            if ck is None:
                return "🧠 SLAB (learning) — No local checkpoint is available yet."
            self._generator = SlabGenerator(ck, device="auto-cpu")
        from packages.knowledge.retrieve import direct_answer, grounded_prompt, lookup, self_answer
        fact = self_answer(question)
        if fact is not None:  # questions about SLAB itself: the fact sheet, word for word
            return "🧠 SLAB " + fact.text.split("\n", 1)[-1].strip()
        fixed = direct_answer(question)
        if fixed:  # live prices/volume: never let the model invent numbers
            return "🧠 SLAB " + fixed
        passage = lookup(question)  # look it up first, then answer in its own words
        result = self._generator.sample(grounded_prompt(question, passage), max_new_tokens=96,
                                        temperature=0.5 if passage else 0.8, stop="\nUser:")
        from packages.inference.tidy import trim_repeats
        text = "🧠 SLAB (learning) " + trim_repeats(result.text.split("\nUser:", 1)[0].strip())
        return text + (f"\n📚 Looked up: {passage.title} ({passage.source})" if passage else "")

    def _chat(self, question: str, session: str | None = None) -> str:
        intent, _ = chain_ask.classify(question, session) if session else chain_ask.classify(question)
        if intent != "unknown":
            answer = chain_ask.ask(question, session) if session else chain_ask.ask(question)
            if answer.intent == "rug_check":
                self._chat_scan_photo = token_meta.image_bytes((answer.data.get("token_meta") or {}).get("image"))
                mint = (answer.data or {}).get("mint")
                if mint:
                    return self._card(mint, answer.to_dict())
            if answer.intent in {"holders", "holder_history"}:
                return readable.telegram_text(answer)[:LIMITS["telegram_text_max"]]
            return (answer.summary + ("\n" + "\n".join(answer.facts[:3]) if answer.facts else ""))[:LIMITS["telegram_text_max"]]
        return self._model(question)

    def _scan(self, mint: str) -> str:
        cached = cache.get_or_fetch(f"telegram:rug:{mint}", LIMITS["scan_cache_s"],
                                    lambda: rugcheck.rug_check(mint).to_dict(), "rugcheck")
        return self._card(mint, cached.value)

    def _card(self, mint: str, rug: dict) -> str:
        """Rich token card; falls back to the plain list if anything about it fails."""
        from packages.chain.card import scan_card
        from packages.chain.router import get_router
        try:
            try:
                pairs = cache.get_or_fetch(f"dex:{mint}", 60, lambda: get_router().market.token_pairs(mint),
                                           "dexscreener").value or []
            except Exception:
                pairs = []
            pair = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0) if pairs else None
            meta = (rug.get("data") or {}).get("token_meta") or token_meta.token_meta(mint)
            return scan_card(mint, rug, pair, meta)
        except Exception:
            return format_scan(mint, rug)

    def _scan_photo(self, mint: str) -> bytes | None:
        return token_meta.image_bytes(token_meta.token_meta(mint).get("image"))

    def _command_result(self, name: str, arg: str) -> tuple[str, bytes | None]:
        """All investigation commands use the shared chain backend."""
        if name == "scan":
            return (self._scan(arg), self._scan_photo(arg)) if ADDRESS.fullmatch(arg) else ("Use /scan <Solana mint address>.", None)
        if name == "bubble":
            if not ADDRESS.fullmatch(arg):
                return "Use /bubble <Solana mint address>.", None
            answer = intelligence.bubble_map(arg)
            context.remember(getattr(self, "_current_session", None), mint=arg, holders=(answer.data or {}).get("holders") or [])
            associations = len((answer.data or {}).get("creator_associations") or [])
            caption = (f"SLAB bubble map · {answer.summary}\n{answer.coverage}\n"
                       f"{associations} observed creation-fee-payer address link(s); ownership unverified.\n"
                       f"https://solscan.io/token/{arg}")
            if not (answer.data or {}).get("nodes"):
                return caption, None
            try:
                return caption, render_png(answer.to_dict())
            except RuntimeError:
                return caption + "\nImage renderer unavailable.", None
        if name == "holders":
            if not ADDRESS.fullmatch(arg):
                return "Use /holders <Solana mint address>.", None
            answer = chain_ask.ask(f"top 10 holders {arg}", getattr(self, "_current_session", None))
            return readable.telegram_text(answer), None
        if name == "wallet":
            if not ADDRESS.fullmatch(arg):
                return "Use /wallet <Solana wallet address>.", None
            answer = intelligence.wallet_relationships(arg)
            return f"{answer.summary}\n{answer.coverage}\nhttps://solscan.io/account/{arg}", None
        if name == "trace":
            if not ADDRESS.fullmatch(arg):
                return "Use /trace <Solana mint or wallet address>.", None
            try:
                kind = forensics.account_kind(arg).get("kind")
            except Exception:
                kind = None
            if kind == "mint":
                answer = intelligence.bubble_map(arg)
                return f"{answer.summary}\n{answer.coverage}\nhttps://solscan.io/token/{arg}", None
            answer = forensics.funding_source(arg, max_pages=1)
            return f"{answer.summary}\n{answer.coverage}\nhttps://solscan.io/account/{arg}", None
        if name == "volume":
            return metrics.dex_volume().summary, None
        if name == "activity":
            return metrics.network_activity().summary, None
        if name == "credits":
            s = helius_credits.status()
            account = s["account"]
            external = (f"Helius account included credits: {account['credits_remaining']:,} remaining (verified)."
                        if account.get("verified") else "Helius account-wide balance: unverified; other apps may use the same key.")
            warning = "\n" + "\n".join(s["warnings"][-2:]) if s["warnings"] else ""
            return (f"SLAB Helius: {s['remaining_daily']:,}/{s['allocated_daily']:,} daily and "
                    f"{s['remaining_monthly']:,}/{s['allocated_monthly']:,} monthly credits remaining.\n"
                    f"{external}{warning}"), None
        if name == "brain":
            from packages.model.checkpoint import serving_checkpoint
            ck = serving_checkpoint(CKPT_DIR)
            if ck is None:
                return "SLAB has no accepted local checkpoint yet.", None
            try:
                meta = json.loads((ck / "meta.json").read_text())
            except (OSError, ValueError):
                meta = {}
            return f"SLAB brain: {meta.get('run', ck.parent.name)} · step {meta.get('step', '?')} · serving checkpoint. CPU inference; training is separate.", None
        if name == "evolution":
            from packages.autonomy.state import LifecycleState
            s = LifecycleState().get()
            m = s.get("metrics") or {}
            accepted = s.get("accepted") or {}
            return (f"SLAB evolution: {m.get('cycles_completed', 0)} cycles, {m.get('candidates_promoted', 0)} promoted, "
                    f"{m.get('candidates_rejected', 0)} rejected. Accepted: {accepted.get('generation') or 'none'}. "
                    f"{'Paused' if s.get('paused') else 'Active' if s.get('enabled') else 'Disabled'}."), None
        if name == "treasury":
            address = os.environ.get("SLAB_TREASURY", "").strip()
            if not ADDRESS.fullmatch(address):
                return "SLAB treasury address is not configured.", None
            try:
                value, _ = get_router().rpc_call("getBalance", [address, {"commitment": "confirmed"}])
                sol = value["value"] / 1_000_000_000
                return f"SLAB treasury: {sol:.6f} SOL at {address}. Read-only balance snapshot.\nhttps://solscan.io/account/{address}", None
            except Exception:
                return f"SLAB treasury: {address}. Balance unavailable from current RPC.\nhttps://solscan.io/account/{address}", None
        return HELP, None

    def handle(self, update: dict):
        msg = update.get("message") or {}
        sender = msg.get("from") or {}
        chat = msg.get("chat") or {}
        if sender.get("is_bot") or not isinstance(msg.get("text"), str):
            return
        if int(msg.get("date") or 0) < self.started_at:
            return
        text = msg["text"].strip()
        if not text:
            return
        chat_id, message_id = chat.get("id"), msg.get("message_id")
        if chat_id is None or message_id is None:
            return
        command = COMMAND.match(text)
        if command and command.group(2) and command.group(2).lower() != self.username:
            return
        kind, question = None, ""
        command_name = command.group(1).lower() if command else None
        if command:
            question = text[command.end():].strip()
            kind = "scan" if command_name in {"scan", "bubble", "wallet", "trace", "holders"} else "chat"
        elif ADDRESS.fullmatch(text):
            kind, question, command_name = "scan", text, "scan"
        else:
            private = chat.get("type") == "private"
            mentioned = bool(self.username and re.search(rf"@{re.escape(self.username)}\b", text, re.I))
            replied = (msg.get("reply_to_message") or {}).get("from", {}).get("id") == self.bot_id and self.bot_id is not None
            if not (private or mentioned or replied):
                return
            kind = "chat"
            question = re.sub(rf"@{re.escape(self.username)}\b", "", text, flags=re.I).strip() if self.username else text
        allowed, minutes, warn = self.limits.allow(chat_id, kind, self.clock())
        if not allowed:
            if warn:
                self._send(chat_id, message_id, f"Slow down, try in {minutes} min.")
            return
        photo = None
        self._chat_scan_photo = None
        self._current_session = str(chat_id)
        if command_name:
            response, photo = self._command_result(command_name, question)
            if command_name in {"scan", "bubble", "holders"} and ADDRESS.fullmatch(question):
                context.remember(str(chat_id), mint=question)
            elif command_name in {"wallet", "trace"} and ADDRESS.fullmatch(question):
                context.remember(str(chat_id), wallet=question)
        elif question:
            response = self._chat(question, str(chat_id))
            photo = self._chat_scan_photo
            from packages.telemetry.chatlog import record
            record("telegram", str(chat_id), question, str(response))
        else:
            response = "Send a question after mentioning me."
        if photo:
            try:
                self._send_photo(chat_id, message_id, photo, response)
            except TelegramError:
                self._send(chat_id, message_id, response)
        else:
            self._send(chat_id, message_id, response)

    def _owner_warnings(self):
        raw = os.environ.get("SLAB_TELEGRAM_OWNER_CHAT_ID", "")
        if not re.fullmatch(r"-?\d+", raw):
            return
        for period, budget, threshold, message in helius_credits.pending_warnings():
            self.api.call("sendMessage", chat_id=int(raw), text="⚠️ " + message,
                          disable_web_page_preview=True)
            helius_credits.mark_warning_sent(period, budget, threshold)

    def run(self):
        delay = 1
        while True:
            try:
                if self.bot_id is None:
                    self.identify()
                updates = self.api.call("getUpdates", offset=self.offset, timeout=LIMITS["poll_timeout_s"],
                                        allowed_updates=["message"]) or []
                for update in updates:
                    self.offset = max(self.offset or 0, int(update["update_id"]) + 1)
                    try:
                        self.handle(update)
                    except TelegramError:
                        raise  # a failed send uses the same network backoff as a failed poll
                    except Exception:
                        LOG.warning("Telegram update could not be handled; continuing")
                self._owner_warnings()
                delay = 1
            except KeyboardInterrupt:
                return
            except Exception:
                LOG.warning("Telegram polling failed; retrying")
                self.sleep(delay)
                delay = min(delay * 2, LIMITS["network_backoff_max_s"])


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        token = load_token()
    except TelegramError as exc:
        raise SystemExit(str(exc)) from None
    Bot(TelegramAPI(token)).run()
