"""Read-only token identity from DAS, on-chain metadata, then an existing market cache."""
from __future__ import annotations

import base64
import ipaddress
import json
import struct
import time
from urllib.parse import urlsplit

import requests
from solders.pubkey import Pubkey

from . import cache, store
from .providers.helius_optional import opted_in
from .router import NoProvider, get_router

METADATA_PROGRAM = Pubkey.from_string("metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s")
WSOL = "So11111111111111111111111111111111111111112"
TTL = 86400
UNKNOWN_TTL = 300
JSON_MAX = 256 * 1024
PHOTO_MAX = 5 * 1024 * 1024
FIELDS = ("name", "symbol", "image", "decimals", "source")


def _empty() -> dict:
    return dict.fromkeys(FIELDS)


def _https(url: object) -> str | None:
    if not isinstance(url, str) or len(url) > 2048:
        return None
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    try:
        address = ipaddress.ip_address(parsed.hostname)
        if not address.is_global:
            return None
    except ValueError:
        if parsed.hostname.lower() in {"localhost", "localhost.localdomain"} or parsed.hostname.lower().endswith(".local"):
            return None
    return url.strip()


def _json_image(uri: object) -> str | None:
    url = _https(uri)
    if not url:
        return None
    try:
        with requests.get(url, timeout=2, stream=True, allow_redirects=False) as response:
            if response.status_code != 200 or "json" not in response.headers.get("Content-Type", "").lower():
                return None
            if int(response.headers.get("Content-Length", "0")) > JSON_MAX:
                return None
            body = response.raw.read(JSON_MAX + 1, decode_content=True)
            if len(body) > JSON_MAX:
                return None
            document = json.loads(body)
            return _https(document.get("image")) if isinstance(document, dict) else None
    except (requests.RequestException, ValueError, OSError, UnicodeError):
        return None


def image_bytes(url: object) -> bytes | None:
    """Small validated image for Telegram; never proxy arbitrary image bytes."""
    url = _https(url)
    if not url:
        return None
    try:
        with requests.get(url, timeout=2, stream=True, allow_redirects=False) as response:
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower().strip()
            if response.status_code != 200 or content_type not in {"image/png", "image/jpeg", "image/webp"}:
                return None
            if int(response.headers.get("Content-Length", "0")) > PHOTO_MAX:
                return None
            # a slow server can drip bytes forever under a per-read timeout: cap the whole download at 5 s
            import time as _t
            deadline, body = _t.monotonic() + 5, b""
            while chunk := response.raw.read(16384, decode_content=True):
                body += chunk
                if len(body) > PHOTO_MAX or _t.monotonic() > deadline:
                    return None
            if len(body) > PHOTO_MAX:
                return None
            if content_type == "image/png" and not body.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
            if content_type == "image/jpeg" and not body.startswith(b"\xff\xd8\xff"):
                return None
            if content_type == "image/webp" and not (body.startswith(b"RIFF") and body[8:12] == b"WEBP"):
                return None
            return body
    except (requests.RequestException, ValueError, OSError):
        return None


def _read_string(data: bytes, offset: int) -> tuple[str, int]:
    if offset + 4 > len(data):
        raise ValueError("metadata string length missing")
    length = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if length > 2048 or offset + length > len(data):
        raise ValueError("metadata string too long")
    return data[offset:offset + length].decode("utf-8").rstrip("\x00").strip(), offset + length


def parse_metaplex(data: bytes, mint: str) -> dict:
    if len(data) < 77 or data[33:65] != bytes(Pubkey.from_string(mint)):
        raise ValueError("metadata account does not match mint")
    offset = 65
    name, offset = _read_string(data, offset)
    symbol, offset = _read_string(data, offset)
    uri, _ = _read_string(data, offset)
    return {"name": name or None, "symbol": symbol or None, "uri": uri or None}


def _token_2022(info: dict) -> dict:
    for extension in info.get("extensions") or []:
        if not isinstance(extension, dict):
            continue
        kind = str(extension.get("extension") or extension.get("type") or "").lower().replace("_", "")
        if kind != "tokenmetadata":
            continue
        state = extension.get("state") or extension.get("tokenMetadata") or extension
        if not isinstance(state, dict):
            continue
        return {"name": state.get("name"), "symbol": state.get("symbol"), "uri": state.get("uri")}
    return {}


def _rpc_metadata(mint: str) -> dict:
    router = get_router()
    result = _empty()
    try:
        mint_account, _ = router.rpc_call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
        value = (mint_account or {}).get("value") or {}
        data = value.get("data")
        parsed = data.get("parsed") if isinstance(data, dict) else {}
        info = parsed.get("info") or {}
        result["decimals"] = info.get("decimals")
        if value.get("owner") == "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb":
            fields = _token_2022(info)
            if fields:
                result.update(name=fields.get("name") or None, symbol=fields.get("symbol") or None,
                              image=_json_image(fields.get("uri")), source="Token-2022 metadata extension")
                return result
    except (NoProvider, KeyError, TypeError, ValueError, AssertionError):
        pass
    try:
        mint_key = Pubkey.from_string(mint)
        pda, _ = Pubkey.find_program_address([b"metadata", bytes(METADATA_PROGRAM), bytes(mint_key)], METADATA_PROGRAM)
        account, _ = router.rpc_call("getAccountInfo", [str(pda), {"encoding": "base64"}])
        value = (account or {}).get("value") or {}
        encoded = (value.get("data") or [None])[0]
        if value.get("owner") != str(METADATA_PROGRAM) or not encoded:
            return result
        fields = parse_metaplex(base64.b64decode(encoded, validate=True), mint)
        result.update(name=fields["name"], symbol=fields["symbol"], image=_json_image(fields["uri"]),
                      source="Metaplex metadata PDA")
    except (NoProvider, KeyError, TypeError, ValueError, AssertionError):
        pass
    return result


def _asset_meta(asset: dict | None) -> dict:
    if not isinstance(asset, dict):
        return _empty()
    content = asset.get("content") or {}
    metadata = content.get("metadata") or {}
    links = content.get("links") or {}
    token_info = asset.get("token_info") or {}
    image = links.get("image") or next((x.get("uri") for x in content.get("files") or []
                                         if isinstance(x, dict) and str(x.get("mime", "")).startswith("image/")), None)
    result = {"name": metadata.get("name") or None, "symbol": metadata.get("symbol") or None,
              "image": _https(image), "decimals": token_info.get("decimals"), "source": None}
    if any(result.get(k) is not None for k in ("name", "symbol", "image")):
        result["source"] = "Helius DAS"
    return result


def _cached_market(mint: str) -> dict:
    row = store.conn().execute("SELECT value FROM cache WHERE key=?", (f"dex:{mint}",)).fetchone()
    if not row:
        return _empty()
    try:
        pairs = json.loads(row[0]) or []
        token = next((p.get("baseToken") or {} for p in pairs if (p.get("baseToken") or {}).get("address") == mint), {})
        info = next((p.get("info") or {} for p in pairs if (p.get("baseToken") or {}).get("address") == mint), {})
        return {"name": token.get("name"), "symbol": token.get("symbol"), "image": _https(info.get("imageUrl")),
                "decimals": None, "source": "DexScreener cached pair" if token else None}
    except (TypeError, ValueError):
        return _empty()


def _merge(primary: dict, fallback: dict) -> dict:
    result = {field: primary.get(field) if primary.get(field) is not None else fallback.get(field) for field in FIELDS}
    if not any(primary.get(k) is not None for k in ("name", "symbol", "image")):
        result["source"] = fallback.get("source") or primary.get("source")
    return result


def _cache_get(mint: str) -> dict | None:
    row = store.conn().execute("SELECT value,expires_at FROM cache WHERE key=?", (f"token-meta:v1:{mint}",)).fetchone()
    if row and row[1] > time.time():
        return json.loads(row[0])
    return None


def _cache_put(mint: str, value: dict) -> None:
    ttl = TTL if any(value.get(k) for k in ("name", "symbol", "image")) else UNKNOWN_TTL
    cache._write(f"token-meta:v1:{mint}", value, ttl, "token_meta")


def token_meta_batch(mints: list[str], *, rpc_fallback_limit: int = 2) -> dict[str, dict]:
    """One DAS batch for misses, then at most a few bounded RPC metadata fallbacks."""
    unique = list(dict.fromkeys(mints))[:100]
    output = {mint: ({"name": "Wrapped SOL", "symbol": "SOL", "image": None,
                     "decimals": 9, "source": "built-in wSOL"} if mint == WSOL else _cache_get(mint)) for mint in unique}
    missing = [mint for mint in unique if output[mint] is None]
    assets = {}
    if missing and opted_in():
        try:
            if len(missing) == 1:
                value, _ = get_router().rpc_call("getAsset", {"id": missing[0]})
                assets = {missing[0]: _asset_meta(value)}
            else:
                value, _ = get_router().rpc_call("getAssetBatch", {"ids": missing})
                assets = {asset.get("id"): _asset_meta(asset) for asset in value or [] if isinstance(asset, dict) and asset.get("id") in missing}
        except (NoProvider, TypeError, ValueError, AssertionError):
            pass
    for mint in missing:
        result = assets.get(mint, _empty())
        if rpc_fallback_limit and not all(result.get(k) is not None for k in ("name", "symbol", "image", "decimals")):
            result = _merge(result, _rpc_metadata(mint))
            rpc_fallback_limit -= 1
        result = _merge(result, _cached_market(mint))
        output[mint] = result
        _cache_put(mint, result)
    return output


def token_meta(mint: str) -> dict:
    return token_meta_batch([mint], rpc_fallback_limit=1).get(mint, _empty())


def label(mint: str, metadata: dict | None = None) -> str:
    metadata = metadata or {}
    symbol, name = metadata.get("symbol"), metadata.get("name")
    if symbol and name and symbol.lower() != name.lower():
        return f"{symbol} ({name})"
    return symbol or name or f"{mint[:4]}…{mint[-4:]}"


def identify(answer, mint: str, *, prefix: bool = True):
    metadata = token_meta(mint)
    answer.data = answer.data or {}
    answer.data["token_meta"] = metadata
    if prefix and (metadata.get("name") or metadata.get("symbol")):
        answer.summary = f"{label(mint, metadata)} · {answer.summary}"
    return answer
