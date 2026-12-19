"""Write byte records through the deployed SPL Record program on devnet."""
import json
import struct
import copy
from pathlib import Path

from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, create_account

from packages.genesis.pack import canonical, digest
from packages.genesis.rpc import RPC

RECORD_PROGRAM = Pubkey.from_string("recr1L3PCGKLbckBqMNcJhuuyU1zgo8nBhfLVsJNwr5")
# SPL Memo v2: explorers show its text, so records carry a human-readable label.
MEMO_PROGRAM = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")


def memo(text: str) -> Instruction:
    data = text.encode()
    if len(data) > 300:
        raise ValueError("memo too long")
    return Instruction(MEMO_PROGRAM, data, [])
HEADER_SIZE = 33
WRITE_SIZE = 800
KEYPAIR_PATH = Path.home() / ".config/slab/devnet-keypair.json"


def load_payer(path=KEYPAIR_PATH):
    path = Path(path)
    if path.stat().st_mode & 0o077:
        raise PermissionError(f"keypair must have mode 600: {path}")
    return Keypair.from_bytes(bytes(json.loads(path.read_text())))


def record_data(rpc: RPC, address, authority=None):
    owner, raw = rpc.account(address)
    if owner != str(RECORD_PROGRAM) or len(raw) < HEADER_SIZE or raw[0] != 1:
        raise ValueError(f"invalid Record account {address}")
    if authority and raw[1:33] != bytes(authority):
        raise ValueError(f"unexpected Record authority {address}")
    return raw[HEADER_SIZE:]


def publish_record(rpc: RPC, payer: Keypair, payload: bytes, label: str | None = None):
    account = Keypair()
    size = HEADER_SIZE + len(payload)
    lamports = rpc.rent(size)
    create = create_account(CreateAccountParams(from_pubkey=payer.pubkey(), to_pubkey=account.pubkey(),
                                                lamports=lamports, space=size, owner=RECORD_PROGRAM))
    init = Instruction(RECORD_PROGRAM, b"\x00", [AccountMeta(account.pubkey(), False, True),
                                                   AccountMeta(payer.pubkey(), False, False)])
    note = [memo(label)] if label else []
    signatures = [rpc.send([create, init, *note], payer, [account])]
    for offset in range(0, len(payload), WRITE_SIZE):
        piece = payload[offset:offset + WRITE_SIZE]
        data = b"\x01" + struct.pack("<QI", offset, len(piece)) + piece
        write = Instruction(RECORD_PROGRAM, data, [AccountMeta(account.pubkey(), False, True),
                                                    AccountMeta(payer.pubkey(), True, False)])
        signatures.append(rpc.send([write], payer))
    if record_data(rpc, account.pubkey(), payer.pubkey()) != payload:
        raise ValueError("on-chain Record readback mismatch")
    # An all-zero pubkey has no usable authority key; this makes a published
    # record effectively immutable instead of merely relying on its hash.
    seal = Instruction(RECORD_PROGRAM, b"\x02", [AccountMeta(account.pubkey(), False, True),
                                                  AccountMeta(payer.pubkey(), True, False),
                                                  AccountMeta(Pubkey.default(), False, False)])
    signatures.append(rpc.send([seal, *note], payer))
    if record_data(rpc, account.pubkey()) != payload:
        raise ValueError("sealed Record readback mismatch")
    return str(account.pubkey()), lamports, signatures


def publish_model(rpc: RPC, payer: Keypair, blob: bytes, manifest: dict):
    chunks = [blob[i:i + manifest["chunk_size"]] for i in range(0, len(blob), manifest["chunk_size"])]
    if digest(blob) != manifest["blob_sha256"] or len(chunks) != len(manifest["chunks"]):
        raise ValueError("blob does not match manifest")
    addresses, signatures, rent = [], [], 0
    for piece, meta in zip(chunks, manifest["chunks"]):
        if digest(piece) != meta["sha256"] or len(piece) != meta["size"]:
            raise ValueError("chunk does not match manifest")
        address, paid, sigs = publish_record(rpc, payer, piece)
        addresses.append(address)
        signatures.extend(sigs)
        rent += paid
    onchain = copy.deepcopy(manifest)
    for item, address in zip(onchain["chunks"], addresses):
        item["address"] = address
    manifest_address, paid, sigs = publish_record(rpc, payer, canonical(onchain))
    signatures.extend(sigs)
    rent += paid
    return manifest_address, onchain, rent, signatures
