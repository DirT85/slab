import pytest
import base64
from solders.hash import Hash
from solders.keypair import Keypair
from solders.transaction import Transaction

from packages.genesis import ledger
from packages.genesis.pack import canonical, pack_model
from packages.genesis.rpc import RPC
from packages.model.slab_model import SlabConfig, SlabModel


def test_piece_roundtrip_and_reassembly():
    uid = b'12345678'
    for length in (1, 1009, 1010, 2061):
        raw = bytes(i % 251 for i in range(length))
        parts = ledger.split(raw, 1009)
        restored = {}
        for i, part in enumerate(parts):
            got_uid, index, count, body = ledger.decode_piece(ledger.encode_piece(uid, i, len(parts), part))
            assert (got_uid, index, count, body) == (uid, i, len(parts), part)
            restored[index] = body
        assert ledger.reassemble(restored, len(parts)) == raw
        with pytest.raises(ValueError):
            ledger.reassemble({k: v for k, v in restored.items() if k != 0}, len(parts))
        assert ledger.digest_root(parts) != ledger.digest_root([b'bad', *parts[1:]])
    with pytest.raises(ValueError):
        ledger.decode_piece(b'BAD')
    with pytest.raises(ValueError):
        ledger.decode_piece(ledger.encode_piece(uid, 0, 1, b'x').replace(b'SLB1', b'BAD!', 1))


def test_manifest_and_bundle_tamper(tmp_path):
    model = SlabModel(SlabConfig(vocab_size=259, dim=32, n_layers=1, n_heads=2))
    blob, packed = pack_model(model)
    meta = canonical(packed)
    data = len(meta).to_bytes(4, 'little') + meta + blob
    model, restored = ledger.unbundle(data)
    assert restored['blob_sha256'] == packed['blob_sha256']
    assert model.num_params() > 0
    changed = bytearray(data)
    changed[-1] ^= 1
    with pytest.raises(ValueError):
        ledger.unbundle(changed)
    with pytest.raises(ValueError):
        ledger.unbundle(b'\xff\xff\xff\xff')


def test_non_devnet_url_refused():
    with pytest.raises(ValueError):
        RPC('https://api.mainnet-beta.solana.com')


def test_fee_estimate_and_cap(monkeypatch):
    class Fake:
        def rent(self, size):
            return size * 10
    rpc = Fake()
    expected = ((33 + 500) + (33 + 270)) * 10 + (10 + 6 + 1 + 1) * 5000
    assert ledger._estimate(rpc, 10, 500) == expected


def test_pipeline_batches_and_resumes(tmp_path):
    class Fake:
        def __init__(self):
            self.sent = 0
            self.status_calls = 0
        def call(self, method, *args):
            if method == 'getLatestBlockhash':
                return {'value': {'blockhash': str(Hash.default()), 'lastValidBlockHeight': 100}}
            if method == 'sendTransaction':
                self.sent += 1
                return str(Transaction.from_bytes(base64.b64decode(args[0])).signatures[0])
            if method == 'getSignatureStatuses':
                self.status_calls += 1
                return {'value': [{'confirmationStatus': 'confirmed', 'err': None, 'slot': 1} for _ in args[0]]}
            if method == 'getBlockHeight':
                return 1
            if method == 'getBalance':
                return {'value': 1_000_000}
            raise AssertionError(method)
    fake = Fake()
    payer = Keypair()
    pieces = [bytes([i]) for i in range(60)]
    state = {'confirmed': {'0': {'signature': 'old', 'slot': 1}}, 'pending': {},
             'spent_lamports': 5000, 'baseline_lamports': 1_000_000}
    ledger._publish_pieces(fake, payer, Keypair().pubkey(), b'12345678', pieces, state,
                           tmp_path / 'progress.json', 1_000_000, 100_000, window=50)
    assert fake.sent == 59
    assert fake.status_calls < fake.sent
    assert len(state['confirmed']) == 60
    assert state['spent_lamports'] == 300_000
    with pytest.raises(RuntimeError, match='budget'):
        ledger._publish_pieces(Fake(), payer, Keypair().pubkey(), b'12345678', pieces,
                               {'confirmed': {}, 'pending': {}, 'spent_lamports': 0,
                                'baseline_lamports': 1_000_000}, tmp_path / 'cap.json',
                               100_000, 100_000, window=50)


def test_fetch_rejects_missing_tampered_and_wrong_manifest(tmp_path, monkeypatch):
    model = SlabModel(SlabConfig(vocab_size=259, dim=32, n_layers=1, n_heads=2))
    blob, packed = pack_model(model)
    meta = canonical(packed)
    data = len(meta).to_bytes(4, 'little') + meta + blob
    uid = bytes.fromhex(ledger.digest(data)[:16])
    parts = ledger.split(data, 1009)
    manifest = {'format': 'slab-ledger-v1', 'generation': packed['generation'],
                'upload_id': uid.hex(), 'blob_sha256': ledger.digest(data),
                'blob_size': len(data), 'piece_size': 1009, 'piece_count': len(parts),
                'anchor': 'anchor', 'piece_digest_root': ledger.digest_root(parts)}
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    def b58(raw):
        n = int.from_bytes(raw, 'big')
        out = ''
        while n:
            n, digit = divmod(n, 58)
            out = alphabet[digit] + out
        return '1' * (len(raw) - len(raw.lstrip(b'\0'))) + out
    class Fake:
        def __init__(self, missing=False, tampered=False):
            self.missing, self.tampered = missing, tampered
        def check(self):
            pass
        def call(self, method, *args):
            if method == 'getSignaturesForAddress':
                count = len(parts) - int(self.missing)
                return [{'signature': str(i), 'err': None} for i in range(count)]
            if method == 'getTransaction':
                i = int(args[0])
                piece = bytearray(parts[i])
                if self.tampered and i == 0:
                    piece[0] ^= 1
                raw = ledger.encode_piece(uid, i, len(parts), piece)
                return {'transaction': {'message': {'accountKeys': ['anchor', str(ledger.NOOP)],
                    'instructions': [{'programIdIndex': 1, 'data': b58(raw)}]}}}
            raise AssertionError(method)
    monkeypatch.setattr(ledger, 'RUN', tmp_path / 'missing')
    monkeypatch.setattr(ledger, 'record_data', lambda rpc, addr: canonical(manifest))
    with pytest.raises(ValueError, match='missing'):
        ledger.fetch('record', rpc=Fake(missing=True))
    monkeypatch.setattr(ledger, 'RUN', tmp_path / 'tampered')
    with pytest.raises(ValueError, match='blob hash'):
        ledger.fetch('record', rpc=Fake(tampered=True))
    monkeypatch.setattr(ledger, 'record_data', lambda rpc, addr: canonical({**manifest, 'format': 'wrong'}))
    with pytest.raises(ValueError, match='manifest'):
        ledger.fetch('record', rpc=Fake())


def test_fetch_workers_overlap_and_reuse_cache(tmp_path):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    class Fake:
        def __init__(self):
            self.lock = threading.Lock()
            self.active = self.peak = self.calls = 0
        def call(self, method, *args):
            with self.lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
                self.calls += 1
            time.sleep(0.02)
            with self.lock:
                self.active -= 1
            return {'signature': args[0]}
    fake = Fake()
    throttle = ledger._FetchThrottle(interval=0.001)
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(lambda i: ledger._fetch_transaction(fake, str(i), tmp_path, throttle), range(40)))
    assert fake.peak > 1
    assert len(results) == 40
    assert fake.calls == 40
    assert ledger._fetch_transaction(fake, '0', tmp_path, throttle)[2] is True
    assert fake.calls == 40


def test_fetch_helius_pages_rebuild_and_detect_tamper(tmp_path, monkeypatch):
    model = SlabModel(SlabConfig(vocab_size=259, dim=32, n_layers=1, n_heads=2))
    blob, packed = pack_model(model)
    meta = canonical(packed)
    data = len(meta).to_bytes(4, 'little') + meta + blob
    uid = bytes.fromhex(ledger.digest(data)[:16])
    parts = ledger.split(data, 1009)
    manifest = {'format': 'slab-ledger-v1', 'generation': packed['generation'],
                'upload_id': uid.hex(), 'blob_sha256': ledger.digest(data),
                'blob_size': len(data), 'piece_size': 1009, 'piece_count': len(parts),
                'anchor': 'anchor', 'piece_digest_root': ledger.digest_root(parts)}
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    def b58(raw):
        n = int.from_bytes(raw, 'big')
        out = ''
        while n:
            n, digit = divmod(n, 58)
            out = alphabet[digit] + out
        return '1' * (len(raw) - len(raw.lstrip(b'\0'))) + out
    class Fake:
        url = 'https://devnet.helius-rpc.com/?api-key=x'
        def __init__(self, tampered=False):
            self.tampered, self.calls = tampered, 0
        def check(self):
            pass
        def call(self, method, *args):
            assert method == 'getTransactionsForAddress' and args[0] == 'anchor'
            self.calls += 1
            start = int(args[1].get('paginationToken') or 0)
            txs = []
            for i in range(start, min(start + 3, len(parts))):
                piece = bytearray(parts[i])
                if self.tampered and i == 0:
                    piece[0] ^= 1
                raw = ledger.encode_piece(uid, i, len(parts), piece)
                txs.append({'transaction': {'message': {'accountKeys': ['anchor', str(ledger.NOOP)],
                    'instructions': [{'programIdIndex': 1, 'data': b58(raw)}]}}})
            nxt = start + 3
            return {'data': txs, 'paginationToken': str(nxt) if nxt < len(parts) else None}
    monkeypatch.setattr(ledger, 'RUN', tmp_path)
    monkeypatch.setattr(ledger, 'record_data', lambda rpc, addr: canonical(manifest))
    fake = Fake()
    progress = []
    def observe(manifest, count, actual):
        progress.append((count, actual))

    rebuilt, got, restored, _ = ledger.fetch('record', rpc=fake, progress=observe, out=tmp_path / 'copy')
    assert got['blob_sha256'] == manifest['blob_sha256'] and fake.calls == -(-len(parts) // 3)
    assert progress[-2:] == [(len(parts), None), (len(parts), ledger.digest(data))]
    from packages.inference.generate import SlabGenerator
    gen = SlabGenerator(tmp_path / 'copy', device='cpu')
    assert gen.tok.decode(gen.tok.encode("hello", bos=True)) == "hello"
    assert gen.meta['ledger_blob_sha256'] == ledger.digest(data)
    with pytest.raises(ValueError, match='blob hash'):
        ledger.fetch('record', rpc=Fake(tampered=True), progress=observe)
    assert progress[-1][1] and progress[-1][1] != ledger.digest(data)
