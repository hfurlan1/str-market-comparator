"""Shared test helpers: build a tiny market with gzipped fixture files."""
import gzip
import shutil
from pathlib import Path

import pytest

from pipeline.config import Market

FIXTURES = Path(__file__).parent / "fixtures"


def gzip_fixture(name: str, dest: Path) -> Path:
    """Gzip tests/fixtures/tiny-market/<name>.csv into dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(FIXTURES / "tiny-market" / f"{name}.csv", "rb") as src, gzip.open(dest, "wb") as out:
        shutil.copyfileobj(src, out)
    return dest


@pytest.fixture
def market() -> Market:
    return Market(
        slug="tiny-market", display_name="Tiny Market", role="baseline", currency="USD",
        snapshot_url_listings="https://example.test/tiny/2026-09-22/data/listings.csv.gz",
        snapshot_url_calendar="https://example.test/tiny/2026-09-22/data/calendar.csv.gz",
        snapshot_url_reviews="https://example.test/tiny/2026-09-22/data/reviews.csv.gz",
        snapshot_date="2026-09-22",
    )


@pytest.fixture
def placed(tmp_path, market):
    """A raw dir where both files were placed by hand."""
    raw = tmp_path / "raw"
    for kind in ("listings", "calendar", "reviews"):
        gzip_fixture(kind, raw / market.slug / f"{kind}.csv.gz")
    return raw
