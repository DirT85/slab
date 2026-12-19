"""Small devnet-only JSON-RPC client. No mainnet URL accepted."""
import base64
import json
import time
import urllib.request

from solders.hash import Hash
from solders.transaction import Transaction

DEVNET = "https://api.devnet.solana.com"
GENESIS_HASH = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"


class RPC:
    def __init__(self, url=DEVNET):
        if "devnet" not in url.lower():
            raise ValueError("Genesis publishing is devnet only")
        self.url = url
        self._checked = False

    def call(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)}).encode()
        for attempt in range(5):
            try:
                req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    result = json.load(resp)
                if "error" in result:
                    raise RuntimeError(f"RPC {method}: {result['error']}")
                return result["result"]
            except (OSError, TimeoutError) as exc:
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    def check(self):
        if not self._checked:
            if self.call("getGenesisHash") != GENESIS_HASH:
                raise RuntimeError("RPC endpoint is not Solana devnet")
            self._checked = True

    def account(self, address):
        self.check()
        value = self.call("getAccountInfo", str(address), {"encoding": "base64", "commitment": "confirmed"})["value"]
        if value is None:
            raise ValueError(f"missing account {address}")
        return value["owner"], base64.b64decode(value["data"][0])

    def rent(self, size):
        self.check()
        return self.call("getMinimumBalanceForRentExemption", size)

    def send(self, instructions, payer, signers=()):
        self.check()
        blockhash = Hash.from_string(self.call("getLatestBlockhash", {"commitment": "confirmed"})["value"]["blockhash"])
        tx = Transaction.new_signed_with_payer(instructions, payer.pubkey(), [payer, *signers], blockhash)
        sig = self.call("sendTransaction", base64.b64encode(bytes(tx)).decode(), {"encoding": "base64", "preflightCommitment": "confirmed"})
        for _ in range(40):
            status = self.call("getSignatureStatuses", [sig])["value"][0]
            if status and status["confirmationStatus"] in ("confirmed", "finalized"):
                if status["err"]:
                    raise RuntimeError(f"transaction {sig} failed: {status['err']}")
                return sig
            time.sleep(1)
        raise TimeoutError(f"transaction confirmation timed out: {sig}")
