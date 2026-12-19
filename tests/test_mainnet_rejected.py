import pytest

from packages.genesis.rpc import RPC


@pytest.mark.parametrize(
    "url",
    [
        "https://api.mainnet-beta.solana.com",
        "https://api.mainnet-beta.solana.com/",
        "https://api.mainnet.solana.com",
        "https://api.solana.com",
        "https://example.com",
    ],
)
def test_rpc_rejects_mainnet_url(url):
    with pytest.raises(ValueError, match="devnet only"):
        RPC(url)