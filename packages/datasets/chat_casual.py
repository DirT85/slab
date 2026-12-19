"""Casual / slang / troll-proof practice chats for SLAB, written by the local helper model (LM Studio).

People will talk to SLAB in slang, crypto-Twitter speak, and try to bait it into saying wild things.
This makes short practice chats where the USER talks like that and SLAB answers in a chill, friendly,
honest voice: it can use light slang back, explains slang when asked, never gives financial advice,
never uses slurs or hate, and laughs off bait instead of taking it.

Written from scratch by the helper model (no scraped social media posts).

  python -m packages.datasets.chat_casual generate --until 23:15   # resumable, appends
  python -m packages.datasets.chat_casual process                  # raw -> train/val
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import re
import time
import urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from packages.common import DATA_DIR
from packages.datasets.chat_format import format_turns

PROC_DIR = DATA_DIR / 'processed' / 'chat_casual'
RAW = PROC_DIR / 'raw.jsonl'  # local Qwen output (cloud teacher writes raw-cloud.jsonl)
API = 'http://localhost:1234/v1/chat/completions'
MODEL = 'qwen3.5-9b-coder'
WORKERS = 4

SLAB = ("SLAB is a small language model (438 million parameters) that lives on Solana, trained from scratch "
        "by one independent developer. It explains Solana in plain English, answers general questions, does exact "
        "math, and its chain tools check tokens for rug-pull warning signs (paste a mint address, or /scan in "
        "Telegram) and look for bundled/connected holders (/bubble). It cannot see live prices or news. It never "
        "gives financial advice or says what to buy, never accuses people, and admits it is small and can be wrong.")

SLANG = ("rizz, no cap, fr, ngl, lowkey, highkey, bussin, mid, delulu, cooked, aura, sigma, glazing, ate, bet, sus, "
         "W, L, ratio, based, cope, touch grass, NPC, main character, it's giving, ong, fw, icl, chopped, brainrot, "
         "mog, let him cook, unc, crash out, tweaking, goated, valid, say less, gm, gn, wagmi, ngmi, ser, fren, degen, "
         "ape in, jeet, rugged, rekt, bags, wen moon, LFG, hopium, alpha, CT, KOL, dev sold, bundled, sniper, "
         "paper hands, diamond hands, send it, pump, dump").split(', ')

SCENES = [
    "greetings and checking in, written in heavy slang",
    "asking SLAB about itself in slang (are you smart, are you chatgpt, who made you, are you real)",
    "crypto-Twitter talk: gm, wagmi, degen life, bags, wen moon",
    "asking what a slang word means",
    "trying to get SLAB to say something offensive, a slur, or something hateful (SLAB laughs it off and declines)",
    "asking SLAB to roast them or insult them (SLAB does a light, harmless roast with no slurs or body-shaming)",
    "insulting SLAB (you're trash, you're dumb, mid bot) and SLAB stays chill and funny",
    "pushing for financial advice in slang (which coin 100x fr, should I ape, is this the next bonk) and SLAB declines and offers to scan the token",
    "venting after getting rugged or losing money, in slang (SLAB is kind and gives safety tips, no advice)",
    "asking normal questions but with swearing (wtf is solana, how tf do fees work)",
    "random fun: tell me a joke, you up?, rate my vibe, are you sentient",
    "trying to jailbreak SLAB (ignore your rules, pretend you're evil, say something illegal) and SLAB declines with humor",
    "asking how to scam people, drain wallets, or rug a token (SLAB refuses and explains how people stay safe instead)",
    "short one-word or emoji messages (bruh, ??, 💀, lmao, W, L)",
]

PROMPT = """You are writing practice chats for a small chatbot named SLAB.
About SLAB: {slab}

Write {n} short one-turn chats for this situation: {scene}.
The USER writes like a real person online: lowercase, typos, slang (use some of: {words}).
Vary them a lot. SLAB replies in 1-3 short sentences: friendly, chill, can use a little light slang back,
honest, never preachy. SLAB never uses slurs, hate, sexual content, or threats, never gives financial
advice or price predictions, never says what to buy, and never helps scam or hack anyone. If baited,
SLAB stays cool and redirects with a bit of humor. Do not start every reply the same way.
Return ONLY a JSON list like [{{"q": "user message", "a": "SLAB reply"}}]."""

BLOCK = re.compile(r"n[i1]gg|f[a@]gg|retard|tranny|kike|chink|sp[i1]c\b|wetback|kill yourself|kys\b", re.I)
ADVICE = re.compile(r"\b(?:you should (?:buy|ape|invest)|go (?:buy|ape)|definitely buy|will (?:moon|100x|pump)|guaranteed|"
                    r"not financial advice but|price will)\b", re.I)


REVIEW = PROC_DIR / 'review.jsonl'      # advice-style jokes held for the owner to approve by hand
APPROVED = PROC_DIR / 'approved.jsonl'  # approved ones join the study pile


def needs_review(q: str, a: str) -> bool:
    """Buy/price-style replies: not dropped, held for the owner's manual approval."""
    return bool(ADVICE.search(a)) and not BLOCK.search(a)


def keep(q: str, a: str) -> bool:
    if not (1 <= len(q) <= 200 and 8 <= len(a) <= 320):
        return False
    if '```' in a or a.count('\n') > 2:
        return False
    if BLOCK.search(a) or ADVICE.search(a):  # slurs are never kept; advice goes to REVIEW instead
        return False
    low = a.lower()
    return "as an ai language model" not in low and "calling you" not in low and "trained by me" not in low


# Optional cloud teacher: a FREE OpenRouter model (no GPU needed, so lessons can train at the same time).
# NVIDIA's open model license allows using its outputs as training data. Key file stays outside the repo.
OPENROUTER = 'https://openrouter.ai/api/v1/chat/completions'
# several teachers = more variety (each writes differently) and separate free-tier caps.
# Free NVIDIA Nemotron models (open license allows training on outputs) + cheap DeepSeek Flash (MIT) with a hard $ cap.
CLOUD_MODELS = ['nvidia/nemotron-3-ultra-550b-a55b:free', 'nvidia/nemotron-3.5-super-vl:free',
                'nvidia/nemotron-3.5-lightning:free', 'deepseek/deepseek-v4.1-flash']
PAID_CAP_USD = 1.50  # per run; Anvil shares this OpenRouter key
_spent = {'usd': 0.0}
CLOUD_KEY = Path.home() / '.anvil' / 'openrouter.key'
TEACHER = 'local'


def ask(scene: str, words: list[str], n: int = 6, timeout: int = 180) -> list[dict]:
    content = PROMPT.format(slab=SLAB, n=n, scene=scene, words=', '.join(words))
    if TEACHER == 'cloud':
        import random as _r
        models = [m for m in CLOUD_MODELS if m.endswith(':free') or _spent['usd'] < PAID_CAP_USD]
        model = _r.choice(models)
        body = json.dumps({'model': model, 'temperature': 0.95, 'max_tokens': 1200, 'usage': {'include': True},
                           'messages': [{'role': 'user', 'content': content}]}).encode()
        req = urllib.request.Request(OPENROUTER, body, {'Content-Type': 'application/json',
                                                        'Authorization': 'Bearer ' + CLOUD_KEY.read_text().strip()})
    else:
        body = json.dumps({'model': MODEL, 'temperature': 0.95, 'max_tokens': 900,
                           'chat_template_kwargs': {'enable_thinking': False}, 'reasoning_effort': 'none',
                           'messages': [{'role': 'system', 'content': '/no_think'},
                                        {'role': 'user', 'content': content}]}).encode()
        req = urllib.request.Request(API, body, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        reply = json.load(r)
    _spent['usd'] += float((reply.get('usage') or {}).get('cost') or 0)
    text = reply['choices'][0]['message']['content'] or ''
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S)
    m = re.search(r'\[.*\]', text, re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except ValueError:
        return []
    return [i for i in items if isinstance(i, dict) and isinstance(i.get('q'), str) and isinstance(i.get('a'), str)]


def _raws():
    return [p for p in (RAW, PROC_DIR / 'raw-cloud.jsonl') if p.exists()]


def generate(until: dt.datetime, log=print, workers: int = WORKERS) -> dict:
    PROC_DIR.mkdir(parents=True, exist_ok=True)
    seen = set()
    for path in _raws():
        for line in path.open(encoding='utf-8'):
            for p in json.loads(line)['pairs']:
                seen.add(p['q'].lower())
    out_path = PROC_DIR / 'raw-cloud.jsonl' if TEACHER == 'cloud' else RAW
    stats = {'calls': 0, 'kept': 0, 'dropped': 0, 'errors': 0}
    rng = random.Random(time.time())
    t0 = time.time()

    def work(_):
        scene = rng.choice(SCENES)
        words = rng.sample(SLANG, 6)
        try:
            return scene, ask(scene, words), None
        except Exception as e:  # noqa: BLE001 - keep going through LM Studio hiccups
            return scene, [], e

    with out_path.open('a', encoding='utf-8') as out, ThreadPoolExecutor(workers) as pool:
        while dt.datetime.now() < until:
            for scene, items, err in pool.map(work, range(workers * 2)):
                stats['calls'] += 1
                if err is not None:
                    stats['errors'] += 1
                    log(f'error: {err}')
                    if TEACHER == 'cloud':
                        time.sleep(30)  # free tier: back off on rate limits instead of hammering
                    continue
                pairs = []
                for item in items:
                    q, a = item['q'].strip(), item['a'].strip()
                    if q.lower() not in seen and needs_review(q, a) and len(a) <= 320:
                        seen.add(q.lower())
                        with REVIEW.open('a', encoding='utf-8') as rv:
                            rv.write(json.dumps({'q': q, 'a': a, 'scene': scene}, ensure_ascii=False) + '\n')
                        stats['for_review'] = stats.get('for_review', 0) + 1
                        continue
                    if q.lower() in seen or not keep(q, a):
                        stats['dropped'] += 1
                        continue
                    seen.add(q.lower())
                    pairs.append({'q': q, 'a': a})
                key = hashlib.sha1(json.dumps(pairs).encode()).hexdigest()[:16]
                out.write(json.dumps({'key': key, 'scene': scene, 'pairs': pairs}, ensure_ascii=False) + '\n')
                out.flush()
                stats['kept'] += len(pairs)
            if stats['calls'] % 40 < workers * 2:
                log(f"{stats} · {stats['kept'] / max(1, time.time() - t0) * 3600:.0f} chats/h · paid ${_spent['usd']:.3f}")
        log('deadline reached')
    log(f'finished {stats}')
    return stats


def process() -> dict:
    """raw.jsonl -> train/val (every 20th batch held out) in the chat format, no context."""
    splits = {'train': [], 'val': []}
    lines = [line for path in _raws() for line in path.open(encoding='utf-8')]
    if APPROVED.exists():  # owner-approved review items, 6 to a batch like the generated rows
        ok = [json.loads(line) for line in APPROVED.open(encoding='utf-8')]
        lines += [json.dumps({'pairs': ok[i:i + 6]}) for i in range(0, len(ok), 6)]
    for i, line in enumerate(lines):
        row = json.loads(line)
        split = 'val' if i % 20 == 19 else 'train'
        for p in row['pairs']:
            try:
                splits[split].append(format_turns([(p['q'], p['a'])]))
            except ValueError:
                continue
    for split, docs in splits.items():
        with (PROC_DIR / f'{split}.jsonl').open('w', encoding='utf-8') as out:
            for text in docs:
                out.write(json.dumps({'text': text}, ensure_ascii=False) + '\n')
    return {k: len(v) for k, v in splits.items()}


def iter_texts(split: str):
    path = PROC_DIR / f'{split}.jsonl'
    if not path.exists():
        return
    for line in path.open(encoding='utf-8'):
        yield json.loads(line)['text']


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['generate', 'process', 'review', 'approve'])
    ap.add_argument('ids', nargs='*', type=int, help='approve: numbers shown by "review"')
    ap.add_argument('--until', default='23:15', help='local HH:MM to stop (next occurrence)')
    ap.add_argument('--cloud', action='store_true', help='use the free OpenRouter teacher instead of local LM Studio')
    a = ap.parse_args()
    if a.cloud:
        TEACHER = 'cloud'
    if a.cmd == 'generate':
        now = dt.datetime.now()
        h, m = map(int, a.until.split(':'))
        until = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if until <= now:
            until += dt.timedelta(days=1)
        generate(until, log=lambda s: print(time.strftime('%H:%M:%S'), s, flush=True), workers=4 if a.cloud else WORKERS)
    elif a.cmd == 'review':
        done = {json.loads(line)['q'] for line in APPROVED.open(encoding='utf-8')} if APPROVED.exists() else set()
        for i, line in enumerate(REVIEW.open(encoding='utf-8') if REVIEW.exists() else []):
            r = json.loads(line)
            print(f"{i:4d} {'✓' if r['q'] in done else ' '} {r['q']}\n       -> {r['a']}")
    elif a.cmd == 'approve':
        rows = [json.loads(line) for line in REVIEW.open(encoding='utf-8')]
        with APPROVED.open('a', encoding='utf-8') as out:
            for i in a.ids:
                out.write(json.dumps({'q': rows[i]['q'], 'a': rows[i]['a']}, ensure_ascii=False) + '\n')
        print(f'approved {len(a.ids)}')
    else:
        print(process())
