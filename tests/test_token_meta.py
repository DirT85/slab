"""Offline token identity and remote-content fixtures."""
import base64
import io
import json
import struct
from types import SimpleNamespace

import pytest
from solders.pubkey import Pubkey

from packages.chain import token_meta
from packages.chain.router import NoProvider, set_router

MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


class Response:
    def __init__(self, body=b"", content_type="application/json", length=None):
        self.status_code = 200
        self.headers = {"Content-Type": content_type, "Content-Length": str(len(body) if length is None else length)}
        _buf = __import__("io").BytesIO(body)
        self.raw = SimpleNamespace(read=lambda size, **kwargs: _buf.read(size))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SLAB_CHAIN_DB", str(tmp_path / "chain.db"))
    monkeypatch.setattr(token_meta, "opted_in", lambda: True)
    yield
    set_router(None)


def test_das_single_batch_and_cache(isolated, monkeypatch):
    calls = []
    class Router:
        def rpc_call(self, method, params):
            calls.append((method, params))
            if method == "getAsset":
                mint = params["id"]
                return {"id": mint, "content": {"metadata": {"name": "Bonk" if mint == MINT else "USD Coin", "symbol": "BONK" if mint == MINT else "USDC"},
                        "links": {"image": "https://example.org/bonk.png" if mint == MINT else "https://example.org/usdc.png"}}, "token_info": {"decimals": 5 if mint == MINT else 6}}, "helius_optional"
            if method == "getAssetBatch":
                return [{"id": USDC, "content": {"metadata": {"name": "USD Coin", "symbol": "USDC"},
                        "links": {"image": "https://example.org/usdc.png"}}, "token_info": {"decimals": 6}},
                        {"id": MINT, "content": {"metadata": {"name": "Bonk", "symbol": "BONK"},
                        "links": {"image": "https://example.org/bonk.png"}}, "token_info": {"decimals": 5}}], "helius_optional"
            raise AssertionError(method)
    set_router(Router())
    assert token_meta.token_meta(MINT)["symbol"] == "BONK"
    assert token_meta.token_meta(MINT)["symbol"] == "BONK"
    assert [c[0] for c in calls] == ["getAsset"]
    assert token_meta.token_meta_batch([MINT, USDC])[USDC]["decimals"] == 6
    assert [c[0] for c in calls] == ["getAsset", "getAsset"]


def test_das_batch_order(isolated):
    class Router:
        def rpc_call(self, method, params):
            assert method == "getAssetBatch" and params == {"ids": [MINT, USDC]}
            return [{"id": USDC, "content": {"metadata": {"symbol": "USDC"}}},
                    {"id": MINT, "content": {"metadata": {"symbol": "BONK"}}}], "helius_optional"
    set_router(Router())
    assert token_meta.token_meta_batch([MINT, USDC], rpc_fallback_limit=0)[MINT]["symbol"] == "BONK"


def test_metaplex_pda_and_token_2022(isolated, monkeypatch):
    monkeypatch.setattr(token_meta, "opted_in", lambda: False)
    uri = "https://example.org/token.json"
    packed = (bytes([4]) + bytes(Pubkey.default()) + bytes(Pubkey.from_string(MINT)) +
              b"".join(struct.pack("<I", len(v)) + v for v in (b"Bonk", b"BONK", uri.encode())))
    monkeypatch.setattr(token_meta.requests, "get", lambda *a, **k: Response(json.dumps({"image": "https://example.org/bonk.png"}).encode()))
    class Router:
        def rpc_call(self, method, params):
            assert method == "getAccountInfo"
            if params[0] == MINT:
                return {"value": {"owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "data": {"parsed": {"info": {"decimals": 5}}}}}, "rpc"
            pda, _ = Pubkey.find_program_address([b"metadata", bytes(token_meta.METADATA_PROGRAM), bytes(Pubkey.from_string(MINT))], token_meta.METADATA_PROGRAM)
            assert params[0] == str(pda)
            return {"value": {"owner": str(token_meta.METADATA_PROGRAM), "data": [base64.b64encode(packed).decode(), "base64"]}}, "rpc"
    set_router(Router())
    result = token_meta.token_meta(MINT)
    assert result == {"name": "Bonk", "symbol": "BONK", "image": "https://example.org/bonk.png", "decimals": 5, "source": "Metaplex metadata PDA"}
    with pytest.raises(ValueError):
        token_meta.parse_metaplex(packed, USDC)
    assert token_meta._token_2022({"extensions": [{"extension": "tokenMetadata", "state": {"name": "New", "symbol": "NEW", "uri": uri}}]})["symbol"] == "NEW"


def test_token_2022_extension_read(isolated, monkeypatch):
    monkeypatch.setattr(token_meta, "opted_in", lambda: False)
    monkeypatch.setattr(token_meta.requests, "get", lambda *a, **k: Response(b'{"image":"https://example.org/new.png"}'))
    class Router:
        def rpc_call(self, method, params):
            assert method == "getAccountInfo" and params[0] == USDC
            return {"value": {"owner": "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb", "data": {"parsed": {"info": {
                "decimals": 6, "extensions": [{"extension": "tokenMetadata", "state": {"name": "New Token", "symbol": "NEW", "uri": "https://example.org/new.json"}}]}}}}}, "rpc"
    set_router(Router())
    meta = token_meta.token_meta(USDC)
    assert (meta["name"], meta["symbol"], meta["decimals"], meta["source"]) == ("New Token", "NEW", 6, "Token-2022 metadata extension")
    assert meta["image"] == "https://example.org/new.png"


def test_uri_guards_and_photo_validation(isolated, monkeypatch):
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        if url.endswith("huge"):
            return Response(b"{}", length=token_meta.JSON_MAX + 1)
        if url.endswith("html"):
            return Response(b"<html>", "text/html")
        if url.endswith("photo"):
            return Response(b"not an image", "image/png")
        if url.endswith("largephoto"):
            return Response(b"\x89PNG\r\n\x1a\n", "image/png", token_meta.PHOTO_MAX + 1)
        if url.endswith("webp"):
            return Response(b"RIFF\x04\x00\x00\x00WEBP", "image/webp")
        if url.endswith("fakeimage"):
            return Response(b"\x89PNG\r\n\x1a\n", "text/html")
        return Response(json.dumps({"image": "https://example.org/image.png"}).encode())
    monkeypatch.setattr(token_meta.requests, "get", get)
    assert token_meta._json_image("http://example.org/a") is None
    assert token_meta._json_image("https://127.0.0.1/a") is None
    assert token_meta._json_image("https://example.org/huge") is None
    assert token_meta._json_image("https://example.org/html") is None
    assert token_meta._json_image("https://example.org/good") == "https://example.org/image.png"
    assert token_meta.image_bytes("https://example.org/photo") is None
    assert token_meta.image_bytes("https://example.org/largephoto") is None
    assert token_meta.image_bytes("https://example.org/webp") == b"RIFF\x04\x00\x00\x00WEBP"
    assert token_meta.image_bytes("https://example.org/fakeimage") is None
    assert len(calls) == 7
