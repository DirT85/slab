from packages.genesis.rent import quote


class FakeRPC:
    def rent(self, size):
        return 100 + 2 * size


def test_rent_chunk_math():
    result = quote(FakeRPC(), 11, chunk_size=4)
    assert [x["account_bytes"] for x in result["chunks"]] == [37, 37, 36]
    assert result["total_lamports"] == 3 * 100 + 2 * (37 + 37 + 36)
    assert result["total_sol"] == result["total_lamports"] / 1_000_000_000
