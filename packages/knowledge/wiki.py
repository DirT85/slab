"""General knowledge lookup: Simple English Wikipedia (CC BY-SA 3.0) in a local SQLite full-text index.

SLAB "looks it up first" for Solana questions using its facts; for everything else (history,
science, people, places) it looks up the Wikipedia article and answers from that text, exactly
like the grounded Q&A it practised on. Built once from the pinned parquet:

  python -m packages.knowledge.wiki build
  python -m packages.knowledge.wiki search "who wrote romeo and juliet"
"""
from __future__ import annotations

import re
import sqlite3
import sys
import threading
from functools import lru_cache

from packages.common import DATA_DIR

PARQUET = DATA_DIR / 'raw' / 'simplewiki' / 'simple-20231101-b04c8d1c.parquet'
DB = DATA_DIR / 'processed' / 'simplewiki.sqlite'
SOURCE = 'Simple English Wikipedia (CC BY-SA)'
CHUNK = 900
SKIP_TITLE = re.compile(r'^(Lists? of|Timeline of|Glossary of|Index of|Deaths in|Meanings of|\d+( BC)?$|\d{4} in )')
QWORDS = set("""a an the is are was were be been of to in on for and or with what who whom how why when where which
do does did can could would should will tell me about explain describe please you your i my it its this that
there their they them was get give show much many some any from by at as into than then so if not no yes
mean means meaning define definition
form forms formed write wrote written invent invented inventor cause caused causes work works make made happen
happened start started call called use used find found create created build built discover discovered become
became born die died live lived name named""".split())
_local = threading.local()


def _chunks(title: str, text: str):
    """The lead plus each later section, cut on paragraph lines into <= CHUNK chars."""
    buf, n = '', 0
    for para in text.split('\n'):
        para = para.strip()
        if not para:
            continue
        if buf and len(buf) + len(para) > CHUNK:
            yield n, buf
            n, buf = n + 1, ''
        buf = f'{buf}\n{para}' if buf else para[:CHUNK]
    if buf:
        yield n, buf


def build(db=DB, parquet=PARQUET, log=print) -> int:
    import pyarrow.parquet as pq
    tmp = db.with_suffix('.tmp')
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.execute("CREATE VIRTUAL TABLE wiki USING fts5(title, body, part UNINDEXED, tokenize='porter unicode61')")
    table = pq.read_table(parquet, columns=['title', 'text'])
    rows = 0
    for batch in table.to_batches(5000):
        out = []
        for title, text in zip(batch.column('title').to_pylist(), batch.column('text').to_pylist()):
            if SKIP_TITLE.match(title) or len(text) < 200:
                continue
            for n, chunk in _chunks(title, text):
                if n > 12:  # long articles: lead + first sections are plenty
                    break
                out.append((title, chunk, n))
        con.executemany('INSERT INTO wiki(title, body, part) VALUES (?,?,?)', out)
        rows += len(out)
        log(f'{rows:,} passages')
    # exact-title shortcut ("heart" -> Heart): BM25 alone prefers "Kingdom Hearts"
    con.execute('CREATE TABLE leads(key TEXT PRIMARY KEY, title TEXT, body TEXT)')
    con.execute("INSERT OR IGNORE INTO leads SELECT lower(title), title, body FROM wiki WHERE part = 0")
    con.execute("INSERT INTO wiki(wiki) VALUES('optimize')")
    con.commit()
    con.close()
    tmp.replace(db)
    return rows


def _con():
    if not DB.exists():
        return None
    con = getattr(_local, 'con', None)
    if con is None:
        con = _local.con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True, check_same_thread=False)
    return con


SMALL_TALK = re.compile(r"^\W*(?:hi|hello|hey|yo|sup|gm|gn|thanks|thank you|ok|okay|cool|lol|good (?:morning|night|evening))\b"
                        r"|\bhow are you\b|\bwhat'?s up\b|\bwho are you\b|\bwhat are you\b", re.I)
CREATIVE = re.compile(r"\b(?:write|compose|make up|invent) (?:me )?(?:a|an|some)\b|\b(?:poem|story|joke|song|haiku|rap)\b", re.I)
ROMAN = {'1': 'i', '2': 'ii', '3': 'iii'}


def terms(question: str) -> list[str]:
    q = re.sub(r'\b(world war|ww) ?([123])\b', lambda m: f'world war {ROMAN[m.group(2)]}', question.lower())
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", q)
    return [w.strip("'-") for w in words if w not in QWORDS and len(w) > 1][:8]


@lru_cache(maxsize=512)
def search(question: str):
    """Best (title, passage text, score) or None. Title hits weigh 8x body hits; lead passages win ties."""
    con, words = _con(), terms(question)
    if con is None or not words or SMALL_TALK.search(question) or CREATIVE.search(question):
        return None
    q = 'SELECT title, body, part, bm25(wiki, 8.0, 1.0) AS s FROM wiki WHERE wiki MATCH ? ORDER BY s LIMIT 25'
    any_title = 'title : (' + ' OR '.join(f'"{w}"' for w in words) + ')'
    rows = con.execute(q, (' AND '.join(f'"{w}"' for w in words),)).fetchall()
    # article leads whose TITLE names the subject ("Romeo and Juliet", "World War II") even when
    # the question's other words ("wrote", "caused") aren't in the lead
    rows += con.execute(q.replace('ORDER BY', 'AND part = 0 ORDER BY').replace('LIMIT 25', 'LIMIT 80'), (any_title,)).fetchall()
    grams = {' '.join(g) for n in (3, 2, 1) for g in zip(*(words[i:] for i in range(n)))}
    grams |= {g[:-1] for g in grams if g.endswith('s') and len(g) > 3}
    for g in grams:
        hit = con.execute('SELECT title, body FROM leads WHERE key = ?', (g,)).fetchone()
        if hit:
            rows.append((hit[0], hit[1], 0, -15.0))
    if not rows and len(words) > 2:  # be forgiving: any of the words
        rows = con.execute(q, (' OR '.join(f'"{w}"' for w in words),)).fetchall()
    if not rows:
        return None
    stem = lambda w: w[:-1] if w.endswith('s') and len(w) > 3 else w  # noqa: E731
    qset = {stem(w) for w in words}
    rows = [r for r in rows if not r[1].lstrip().startswith('{{')]
    if not rows:
        return None

    def rank(r):
        title_words = {stem(w) for w in re.findall(r"[a-z0-9]+", r[0].lower())} - QWORDS
        overlap = len(qset & title_words) / max(1, len(title_words))
        exact = 8.0 if title_words and title_words <= qset else 0.0
        media = r'(?:film|movie|song|album|band|TV series|television series|novel|video game|single)'
        movie = 4.0 if (re.search(rf'\({media}', r[0]) or re.search(rf'^[^.]{{0,80}}\bis (?:an?|the) [^.]{{0,40}}\b{media}\b', r[1])) \
            and not re.search(media, question, re.I) else 0.0
        symbols = 3.0 if re.search(r'[+&!:/]', r[0]) else 0.0
        first = re.findall(r"[a-z0-9]+", r[0].lower())
        symbols -= 2.5 if first and stem(first[0]) in qset else 0.0
        return r[3] - 6.0 * overlap - exact + movie + symbols + 2.5 * r[2]  # lower is better (bm25 is negative)

    title, body, part, score = min(rows, key=rank)
    covered = sum(1 for w in words if w in (title + ' ' + body).lower())
    if covered < max(1, (len(words) + 1) // 2):
        return None
    return title, body, score


if __name__ == '__main__':
    if sys.argv[1:2] == ['build']:
        print(build(), 'passages')
    else:
        print(search(' '.join(sys.argv[2:])))
