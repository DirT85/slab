import os

import pytest

from packages.genesis.fetch import fetch, generate
from packages.genesis.rpc import RPC


@pytest.mark.devnet
@pytest.mark.skipif(not os.environ.get("SLAB_GENESIS_MANIFEST"), reason="set SLAB_GENESIS_MANIFEST for devnet integration")
def test_devnet_reconstruction():
    model, manifest = fetch(RPC(), os.environ["SLAB_GENESIS_MANIFEST"])
    assert manifest["blob_size"] > 0
    assert isinstance(generate(model, "Once upon a time", 8), str)
