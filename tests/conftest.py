import pytest


@pytest.fixture(autouse=True)
def no_page_date_requests(monkeypatch):
    """Tests never make real publish-date lookups; opt in per test by patching."""
    monkeypatch.setenv("CLAIMGRAPH_FETCH_DATES", "0")
