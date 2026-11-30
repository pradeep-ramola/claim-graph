import pytest


@pytest.fixture(autouse=True)
def no_external_side_effects(monkeypatch):
    """Tests never make real publish-date or archive lookups and never share a provider cache.

    Opt in per test by patching or by setting the variables again.
    """
    monkeypatch.setenv("CLAIMGRAPH_FETCH_DATES", "0")
    monkeypatch.setenv("CLAIMGRAPH_ARCHIVE_DATES", "0")
    monkeypatch.setenv("CLAIMGRAPH_CACHE", "0")
