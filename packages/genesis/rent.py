"""Live RPC storage deposit quotes."""
from packages.genesis.pack import CHUNK_SIZE
from packages.genesis.store import HEADER_SIZE


def quote(rpc, size: int, chunk_size=CHUNK_SIZE):
    if size < 0 or chunk_size <= 0:
        raise ValueError("invalid size")
    sizes = [min(chunk_size, size - i) for i in range(0, size, chunk_size)]
    chunks = [{"payload_bytes": n, "account_bytes": n + HEADER_SIZE,
               "lamports": rpc.rent(n + HEADER_SIZE)} for n in sizes]
    total = sum(c["lamports"] for c in chunks)
    return {"payload_bytes": size, "chunks": chunks, "total_lamports": total,
            "total_sol": total / 1_000_000_000}
