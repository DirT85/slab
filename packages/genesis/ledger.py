"""Devnet-only transaction instruction storage for a quantized SLAB brain."""
from __future__ import annotations

import base64
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import hashlib
import json
import math
import os
import re
import struct
import threading
import time
from pathlib import Path

from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from packages.genesis.pack import canonical, digest, pack_checkpoint, unpack_model
from packages.genesis.registry import publish_generation
from packages.genesis.rpc import DEVNET, RPC
from packages.genesis.store import HEADER_SIZE, WRITE_SIZE, load_payer, publish_record, record_data
from packages.model.checkpoint import save

NOOP = Pubkey.from_string('noopb9bkMVfRPU8AsbpTUg8AQkHtKwMYZiFUjNRtMmV')
HEADER = struct.Struct('<4s8sII')
LIMIT = 1232
FEE = 5000
RUN = Path(os.environ.get('SLAB_RUN_DIR', 'run')) / 'ledger'


def encode_piece(uid: bytes, index: int, total: int, body: bytes) -> bytes:
    if len(uid) != 8 or not 0 <= index < total < 2**32:
        raise ValueError('invalid piece coordinates')
    return HEADER.pack(b'SLB1', uid, index, total) + body


def decode_piece(data: bytes):
    if len(data) < HEADER.size:
        raise ValueError('short piece')
    magic, uid, index, total = HEADER.unpack_from(data)
    if magic != b'SLB1' or not 0 <= index < total:
        raise ValueError('invalid piece header')
    return uid, index, total, data[HEADER.size:]


def split(blob: bytes, size: int):
    if size < 1:
        raise ValueError('invalid piece size')
    return [blob[i:i + size] for i in range(0, len(blob), size)]


def reassemble(pieces: dict[int, bytes], total: int):
    if set(pieces) != set(range(total)):
        raise ValueError('missing or extra piece')
    return b''.join(pieces[i] for i in range(total))


def digest_root(pieces):
    h = hashlib.sha256()
    for piece in pieces:
        h.update(hashlib.sha256(piece).digest())
    return h.hexdigest()


def bundle(checkpoint):
    weights, packed = pack_checkpoint(checkpoint)
    meta = canonical(packed)
    return struct.pack('<I', len(meta)) + meta + weights, packed


def unbundle(data):
    if len(data) < 4:
        raise ValueError('short bundle')
    length = struct.unpack_from('<I', data)[0]
    if length > len(data) - 4:
        raise ValueError('invalid bundle length')
    packed = json.loads(data[4:4 + length])
    model = unpack_model(data[4 + length:], packed)
    return model, packed


def instruction(anchor, data):
    return Instruction(NOOP, data, [AccountMeta(anchor, False, False)])


def max_payload(payer, anchor):
    lo, hi = 0, LIMIT
    while lo < hi:
        mid = (lo + hi + 1) // 2
        tx = Transaction.new_signed_with_payer([instruction(anchor, bytes(HEADER.size + mid))], payer.pubkey(), [payer], Hash.default())
        if len(bytes(tx)) <= LIMIT:
            lo = mid
        else:
            hi = mid - 1
    return lo


def helius_devnet_url():
    raw = (Path.home() / '.config/slab/helius.key').read_text().strip()
    m = re.search(r'api-key=([\w-]+)', raw)
    return f'https://devnet.helius-rpc.com/?api-key={m.group(1) if m else raw}'


def rpc_for(url=None):
    if url == 'helius':
        url = helius_devnet_url()
    rpc = RPC(url or os.environ.get('SLAB_DEVNET_RPC') or DEVNET)
    rpc.check()
    return rpc


def verify_noop(rpc):
    value = rpc.call('getAccountInfo', str(NOOP), {'encoding': 'base64'})['value']
    if not value or not value['executable']:
        raise RuntimeError('SPL Noop is not executable on devnet')


def _state_path(uid):
    return RUN / (uid.hex() + '.json')


def _write(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    state['updated_at'] = time.time()
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(canonical(state))
    tmp.replace(path)


def _journal(path, index, signature, expiry):
    """Small durable send log; avoids rewriting a large progress JSON per send."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix('.events').open('ab') as stream:
        stream.write(canonical({'index': index, 'signature': signature, 'expiry': expiry}) + b'\n')
        stream.flush()
        os.fsync(stream.fileno())


def _replay(path, state):
    events = path.with_suffix('.events')
    if not events.exists():
        return
    for line in events.read_bytes().splitlines():
        event = json.loads(line)
        index = event['index']
        if index not in state['confirmed']:
            state['pending'][index] = event['signature']
            state.setdefault('pending_expiry', {})[index] = event['expiry']


def _estimate(rpc, count, manifest_size):
    # Two record accounts: create/init, ceil(payload/800) writes, seal.
    reg_size = 270
    rent = rpc.rent(HEADER_SIZE + manifest_size) + rpc.rent(HEADER_SIZE + reg_size)
    txs = count + 6 + math.ceil(manifest_size / WRITE_SIZE) + math.ceil(reg_size / WRITE_SIZE)
    return rent + txs * FEE


def _statuses(rpc, signatures):
    found = {}
    for start in range(0, len(signatures), 256):
        batch = signatures[start:start + 256]
        values = _rpc_backoff(rpc, 'getSignatureStatuses', batch, {'searchTransactionHistory': True})['value']
        for sig, status in zip(batch, values):
            if status and status['err'] is None and status['confirmationStatus'] in ('confirmed', 'finalized'):
                found[sig] = status['slot']
    return found


def _rpc_backoff(rpc, method, *args):
    for attempt in range(8):
        try:
            return rpc.call(method, *args)
        except Exception as exc:
            # public devnet often stalls: retry timeouts and dropped connections like 429s
            if not isinstance(exc, OSError) and '429' not in str(exc) and 'rate' not in str(exc).lower():
                raise
            if attempt == 7:
                raise
            time.sleep(min(2 ** attempt, 16))


def _send_piece_transaction(rpc, raw, signature, throttle):
    throttle.wait()
    returned = rpc.call('sendTransaction', base64.b64encode(raw).decode(),
                        {'encoding': 'base64', 'preflightCommitment': 'confirmed'})
    if returned != signature:
        raise ValueError('RPC returned a different transaction signature')
    throttle.success()
    return signature


def _publish_pieces(rpc, payer, anchor, uid, pieces, state, path, cap, record_reserve, window=100):
    """Send a paced set of RPCs while settling a 100-signature window."""
    if not 50 <= window <= 200:
        raise ValueError('window must be between 50 and 200')
    count = len(pieces)
    pending = state['pending']
    expiry = state.setdefault('pending_expiry', {})
    confirmed = state['confirmed']
    starting_confirmed = len(confirmed)
    started = time.monotonic()
    last_report = last_status = last_height = started - 10
    last_balance_check = len(confirmed)
    cursor = 0
    retry = []
    send_throttle = _FetchThrottle(interval=float(os.environ.get('SLAB_SEND_INTERVAL', '0.33')))
    latest = None
    hash_uses = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        active = {}
        while len(confirmed) < count:
            now = time.monotonic()
            if pending and now - last_status >= 1:
                found = _statuses(rpc, list(pending.values()))
                for index, sig in list(pending.items()):
                    if sig in found:
                        confirmed[index] = {'signature': sig, 'slot': found[sig]}
                        del pending[index]
                        expiry.pop(index, None)
                if found:
                    state['spent_lamports'] = max(state['spent_lamports'], len(confirmed) * FEE)
                    _write(path, state)
                last_status = time.monotonic()
            if pending and now - last_height >= 5:
                height = _rpc_backoff(rpc, 'getBlockHeight', {'commitment': 'confirmed'})
                active_keys = set(active.values())
                expired = []
                for index in list(pending):
                    if index not in active_keys and height > expiry.get(index, height + 1):
                        del pending[index]
                        expiry.pop(index, None)
                        expired.append(int(index))
                retry.extend(expired)
                if expired:
                    _write(path, state)
                last_height = time.monotonic()
            added = 0
            while len(pending) < window and len(active) < 3:
                if retry:
                    index = retry.pop(0)
                else:
                    while cursor < count and (str(cursor) in confirmed or str(cursor) in pending):
                        cursor += 1
                    if cursor == count:
                        break
                    index = cursor
                    cursor += 1
                key = str(index)
                if key in confirmed or key in pending:
                    continue
                projected = state['spent_lamports'] + (len(pending) + 1) * FEE + record_reserve
                if projected > cap:
                    raise RuntimeError('upload budget cap reached')
                if latest is None or hash_uses >= 25:
                    latest = _rpc_backoff(rpc, 'getLatestBlockhash', {'commitment': 'confirmed'})['value']
                    hash_uses = 0
                tx = Transaction.new_signed_with_payer(
                    [instruction(anchor, encode_piece(uid, index, count, pieces[index]))],
                    payer.pubkey(), [payer], Hash.from_string(latest['blockhash']))
                if len(bytes(tx)) > LIMIT:
                    raise ValueError('piece exceeds transaction limit')
                sig = str(tx.signatures[0])
                pending[key] = sig
                expiry[key] = latest['lastValidBlockHeight']
                _journal(path, key, sig, expiry[key])
                future = pool.submit(_send_piece_transaction, rpc, bytes(tx), sig, send_throttle)
                active[future] = key
                hash_uses += 1
                added += 1
            if added:
                _write(path, state)
            if active:
                done, _ = wait(active, timeout=0.5, return_when=FIRST_COMPLETED)
                for future in done:
                    key = active.pop(future)
                    try:
                        future.result()
                    except Exception as exc:
                        if '429' in str(exc) or 'rate' in str(exc).lower():
                            send_throttle.rate_limited()
                        elif 'Blockhash not found' in str(exc):
                            pending.pop(key, None)
                            expiry.pop(key, None)
                            retry.append(int(key))
                        else:
                            raise
            else:
                time.sleep(0.5)
            if len(confirmed) - last_balance_check >= 500:
                actual = state['baseline_lamports'] - rpc.call('getBalance', str(payer.pubkey()))['value']
                state['spent_lamports'] = max(state['spent_lamports'], actual)
                last_balance_check = len(confirmed)
                _write(path, state)
            now = time.monotonic()
            if now - last_report >= 5 or len(confirmed) == count:
                _write(path, state)
                elapsed = max(now - started, 0.001)
                rate = (len(confirmed) - starting_confirmed) / elapsed
                eta = (count - len(confirmed)) / rate if rate else None
                print(f'{len(confirmed)}/{count} pieces, {rate:.2f}/s, '
                      f'{state["spent_lamports"] / 1e9:.9f} SOL, ETA {eta:.0f}s' if eta is not None
                      else f'{len(confirmed)}/{count} pieces, waiting for confirmations', flush=True)
                last_report = now
    state['piece_seconds'] = time.monotonic() - started
    state['segment_start_confirmed'] = starting_confirmed
    _write(path, state)


def publish(checkpoint, *, rpc=None, payer=None, dry_run=False, max_sol=2.0):
    rpc = rpc or rpc_for()
    rpc.check()
    verify_noop(rpc)
    payer = payer or load_payer()
    data, packed = bundle(checkpoint)
    uid = bytes.fromhex(digest(data)[:16])
    anchor = Keypair.from_seed(hashlib.sha256(b'SLAB anchor' + uid).digest()).pubkey()
    size = max_payload(payer, anchor)
    pieces = split(data, size)
    manifest = {'format': 'slab-ledger-v1', 'generation': packed['generation'],
                'upload_id': uid.hex(), 'blob_sha256': digest(data), 'blob_size': len(data),
                'piece_size': size, 'piece_count': len(pieces), 'anchor': str(anchor),
                'piece_digest_root': digest_root(pieces), 'first_slot': None, 'last_slot': None}
    estimate = _estimate(rpc, len(pieces), len(canonical(manifest)) + 40)
    balance = rpc.call('getBalance', str(payer.pubkey()))['value']
    preview = {'blob_bytes': len(data), 'payload_per_tx': size, 'piece_count': len(pieces),
               'fee_estimate_lamports': estimate, 'balance_lamports': balance,
               'payer': str(payer.pubkey()), 'anchor': str(anchor), 'upload_id': uid.hex()}
    if balance < math.ceil(estimate * 1.2):
        raise RuntimeError(f'insufficient balance for 120% of estimate: {preview}')
    cap = int(max_sol * 1e9)
    if estimate > cap:
        raise RuntimeError(f'estimate exceeds --max-sol: {preview}')
    if dry_run:
        return preview
    path = _state_path(uid)
    state = json.loads(path.read_text()) if path.exists() else {'blob_sha256': digest(data), 'confirmed': {}, 'pending': {}}
    if state['blob_sha256'] != digest(data):
        raise ValueError('progress file blob mismatch')
    _replay(path, state)
    for field, value in {'generation': packed['generation'], 'upload_id': uid.hex(),
                         'anchor': str(anchor), 'piece_count': len(pieces), 'piece_size': size,
                         'blob_size': len(data)}.items():
        if field in state and state[field] != value:
            raise ValueError(f'progress file {field} mismatch')
        state[field] = value
    state.setdefault('started_at', time.time())
    state.setdefault('spent_lamports', 0)
    state.setdefault('last_error', None)
    if state.get('registry_address'):
        state['status'] = 'done'
        _write(path, state)
        return {**preview, **state}
    state['status'] = 'publishing'
    state['last_error'] = None
    baseline = state.setdefault('baseline_lamports', balance)
    found = _statuses(rpc, list(state['pending'].values())) if state['pending'] else {}
    for index, sig in list(state['pending'].items()):
        if sig in found:
            state['confirmed'][index] = {'signature': sig, 'slot': found[sig]}
            del state['pending'][index]
    _write(path, state)
    record_reserve = _estimate(rpc, 0, len(canonical(manifest)) + 40)
    try:
        _publish_pieces(rpc, payer, anchor, uid, pieces, state, path, cap, record_reserve)
    except Exception as exc:
        state['status'], state['last_error'] = 'error', str(exc)
        _write(path, state)
        raise
    try:
        slots = [v['slot'] for v in state['confirmed'].values()]
        manifest['first_slot'], manifest['last_slot'] = min(slots), max(slots)
        spent = baseline - rpc.call('getBalance', str(payer.pubkey()))['value']
        if spent + _estimate(rpc, 0, len(canonical(manifest))) > cap:
            raise RuntimeError('budget cap reached before manifest')
        if not state.get('manifest_address'):
            label = (f"SLAB AI brain {packed['generation']} | manifest: {len(pieces)} weight pieces stored "
                     f"on Solana, anchor {anchor} | sha256 {digest(data)[:16]}")
            address, _, sigs = publish_record(rpc, payer, canonical(manifest), label)
            state['manifest_address'], state['manifest_signatures'] = address, sigs
            _write(path, state)
        if not state.get('registry_address'):
            reg, _, _, sigs = publish_generation(rpc, payer, packed['generation'], 'solana-ledger', state['manifest_address'], digest(data), packed.get('parent'),
                                                 label=f"SLAB AI brain {packed['generation']} | registry record | manifest {state['manifest_address']}")
            state['registry_address'], state['registry_signatures'] = reg, sigs
        state['spent_lamports'] = baseline - rpc.call('getBalance', str(payer.pubkey()))['value']
        state['status'] = 'done'
        state['last_error'] = None
        _write(path, state)
        if state['spent_lamports'] > cap:
            raise RuntimeError('upload budget cap exceeded')
    except Exception as exc:
        state["status"], state["last_error"] = "error", str(exc)
        _write(path, state)
        raise
    return {**preview, **state}


def _b58decode(value):
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    n = 0
    for char in value:
        n = n * 58 + alphabet.index(char)
    return b'\0' * (len(value) - len(value.lstrip('1'))) + (n.to_bytes((n.bit_length() + 7) // 8, 'big') if n else b'')


class _FetchThrottle:
    """Share a request pace across workers and slow it when devnet reports 429."""
    def __init__(self, interval=0.05):
        self.lock = threading.Lock()
        self.interval = interval
        self.floor = interval
        self.next_at = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next_at)
            self.next_at = start + self.interval
        if start > now:
            time.sleep(start - now)

    def rate_limited(self):
        with self.lock:
            self.interval = min(self.interval * 1.5, 1.0)

    def success(self):
        with self.lock:
            self.interval = max(self.floor, self.interval * 0.995)


def _fetch_transaction(rpc, sig, cache, throttle):
    path = cache / (sig + '.json')
    if path.exists():
        return sig, json.loads(path.read_text()), True
    for attempt in range(10):
        throttle.wait()
        try:
            tx = rpc.call('getTransaction', sig, {'encoding': 'json', 'commitment': 'confirmed',
                                                   'maxSupportedTransactionVersion': 0})
            if tx is None:
                if attempt == 9:
                    return sig, None, False
                throttle.rate_limited()
                time.sleep(min(2 ** attempt, 16))
                continue
            throttle.success()
            tmp = path.with_suffix('.tmp')
            tmp.write_bytes(canonical(tx))
            tmp.replace(path)
            return sig, tx, False
        except Exception as exc:
            # public devnet often stalls: retry timeouts and dropped connections like 429s
            if not isinstance(exc, OSError) and '429' not in str(exc) and 'rate' not in str(exc).lower():
                raise
            throttle.rate_limited()
            if attempt == 9:
                raise
            time.sleep(min(2 ** attempt, 16))
    raise AssertionError('unreachable')


def fetch(address, *, rpc=None, out=None, workers=32, progress=None):
    """Fetch from devnet. progress(manifest, unique_pieces, computed_sha256) never receives RPC credentials."""
    rpc = rpc or rpc_for()
    rpc.check()
    manifest = json.loads(record_data(rpc, address))
    if manifest.get('format') != 'slab-ledger-v1' or manifest.get('piece_count', 0) <= 0:
        raise ValueError('wrong manifest')
    if progress:
        progress(manifest, 0, None)
    anchor = manifest['anchor']
    cache = RUN / 'cache' / manifest['upload_id']
    cache.mkdir(parents=True, exist_ok=True)
    pieces = {}
    started = time.monotonic()
    def accept(tx):
        if tx is None:
            return
        message = tx['transaction']['message']
        keys = [k['pubkey'] if isinstance(k, dict) else k for k in message['accountKeys']]
        if anchor not in keys or str(NOOP) not in keys:
            return
        for ix in message['instructions']:
            if keys[ix['programIdIndex']] != str(NOOP):
                continue
            try:
                uid, index, total, body = decode_piece(_b58decode(ix['data']))
            except ValueError:
                continue
            if uid.hex() != manifest['upload_id'] or total != manifest['piece_count']:
                continue
            if index in pieces:
                if pieces[index] != body:
                    raise ValueError('conflicting duplicate piece')
                continue
            pieces[index] = body
            if progress and (len(pieces) % 500 == 0 or len(pieces) == total):
                progress(manifest, len(pieces), None)
    if 'helius-rpc.com' in (getattr(rpc, 'url', '') or ''):
        # Helius returns 100 full transactions per call (~10 credits): the whole brain in minutes.
        _helius_pages(rpc, anchor, accept, manifest['piece_count'], started)
        return _finish(address, manifest, pieces, cache, out, started, progress)
    signatures = []
    before = None
    while True:
        opts = {'limit': 1000, 'commitment': 'confirmed'}
        if before:
            opts['before'] = before
        page = rpc.call('getSignaturesForAddress', anchor, opts)
        signatures.extend(item['signature'] for item in page if item['err'] is None)
        if len(page) < 1000:
            break
        before = page[-1]['signature']
    if not 1 <= workers <= 50:
        raise ValueError('workers must be between 1 and 50')
    if getattr(rpc, 'url', None) == DEVNET:
        workers = min(workers, 2)  # public devnet allows ~1.4 getTransaction/s; more workers only pile up 429s
    # Public devnet has a per-method getTransaction cap near 1-2 calls/s.
    # Custom devnet RPCs can use the higher initial rate, then adapt on 429.
    throttle = _FetchThrottle(interval=0.7 if getattr(rpc, 'url', None) == DEVNET else 0.05)
    cached = 0
    processed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        source = iter(signatures)
        active = set()
        def fill():
            while len(active) < workers * 4:
                try:
                    sig = next(source)
                except StopIteration:
                    break
                active.add(pool.submit(_fetch_transaction, rpc, sig, cache, throttle))
        fill()
        while active:
            done, active = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                _, tx, hit = future.result()
                cached += int(hit)
                processed += 1
                accept(tx)
            if processed % 100 < len(done) or not active:
                elapsed = max(time.monotonic() - started, 0.001)
                print(f'fetch {processed}/{len(signatures)} transactions, '
                      f'{processed / elapsed:.2f}/s, {cached} cached', flush=True)
            fill()
    return _finish(address, manifest, pieces, cache, out, started, progress)


def _helius_pages(rpc, anchor, accept, total, started):
    token = None
    seen = 0
    while True:
        opts = {'transactionDetails': 'full', 'sortOrder': 'asc', 'limit': 100, 'encoding': 'json',
                'maxSupportedTransactionVersion': 0, 'filters': {'status': 'succeeded'}}
        if token:
            opts['paginationToken'] = token
        res = _rpc_backoff(rpc, 'getTransactionsForAddress', anchor, opts)
        for tx in res.get('data', []):
            accept(tx)
        seen += len(res.get('data', []))
        if seen % 5000 < 100:
            elapsed = max(time.monotonic() - started, 0.001)
            print(f'fetch {seen}/{total} transactions, {seen / elapsed:.0f}/s (helius)', flush=True)
        token = res.get('paginationToken')
        if not token:
            break


def _finish(address, manifest, pieces, cache, out, started, progress=None):
    data = reassemble(pieces, manifest['piece_count'])
    actual = digest(data)
    if progress:
        progress(manifest, len(pieces), actual)
    if len(data) != manifest['blob_size'] or actual != manifest['blob_sha256']:
        raise ValueError('blob hash mismatch')
    if digest_root([pieces[i] for i in range(manifest['piece_count'])]) != manifest['piece_digest_root']:
        raise ValueError('piece digest root mismatch')
    model, packed = unbundle(data)
    if packed['generation'] != manifest['generation']:
        raise ValueError('generation mismatch')
    if packed['tokenizer']['kind'] == 'tokenizers-json-v1':
        raw = data[4 + struct.unpack_from('<I', data)[0] + packed['weights_size']:]
        (cache / 'tokenizer.json').write_bytes(raw)
    if out:
        extra = {'generation': packed['generation'], 'ledger_manifest': address, 'ledger_blob_sha256': actual,
                 'tokenizer_kind': packed['tokenizer']['kind'], 'tokenizer_sha256': packed['tokenizer_sha256']}
        if packed['tokenizer']['kind'] == 'tokenizers-json-v1':
            extra['tokenizer_file'] = 'tokenizer.json'
        save(Path(out), model, extra=extra)
        if packed['tokenizer']['kind'] == 'tokenizers-json-v1':
            (Path(out) / 'tokenizer.json').write_bytes(raw)
    return model, manifest, packed, time.monotonic() - started


def chat(address, prompt, *, rpc=None, out=None, tokens=40):
    import torch
    model, manifest, packed, _ = fetch(address, rpc=rpc, out=out)
    if packed['tokenizer']['kind'] == 'utf8-bytes-v1':
        from packages.genesis.pack import encode, decode
        ids = encode(prompt)
        decoder = decode
    else:
        from tokenizers import Tokenizer
        raw = (RUN / 'cache' / manifest['upload_id'] / 'tokenizer.json').read_bytes()
        tokenizer = Tokenizer.from_str(raw.decode())
        ids = [1] + tokenizer.encode(prompt).ids
        decoder = tokenizer.decode
    torch.set_num_threads(2)
    output = []
    with torch.no_grad():
        for _ in range(tokens):
            logits, _ = model(torch.tensor([ids[-model.cfg.max_seq_len:]]))
            next_id = int(logits[0, -1].argmax())
            ids.append(next_id)
            if next_id == 2:
                break
            output.append(next_id)
    return prompt + decoder(output)
