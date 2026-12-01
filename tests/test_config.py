"""Config loading and validation."""
from pathlib import Path

import pytest
import yaml

from pipeline.config import ConfigError, load_markets, load_settings

ROOT = Path(__file__).resolve().parents[1]


def write_markets(tmp_path, markets):
    path = tmp_path / "markets.yaml"
    path.write_text(yaml.safe_dump({"markets": markets}))
    return path


def entry(**overrides):
    base = {
        "slug": "a", "display_name": "A", "role": "baseline", "currency": "USD",
        "snapshot_date": "2026-09-22",
        "snapshot_url_listings": "https://x.test/2026-09-22/data/listings.csv.gz",
        "snapshot_url_calendar": "https://x.test/2026-09-22/data/calendar.csv.gz",
        "snapshot_url_reviews": "https://x.test/2026-09-22/data/reviews.csv.gz",
    }
    return {**base, **overrides}


def test_real_config_loads():
    markets = load_markets(ROOT / "config" / "markets.yaml")
    assert [m.role for m in markets].count("baseline") == 1
    assert all(m.snapshot_date in m.snapshot_url_calendar for m in markets)
    assert "filters" in load_settings(ROOT / "config" / "settings.yaml")


def test_snapshot_date_written_as_yaml_date_is_kept_as_string(tmp_path):
    # Unquoted 2026-09-22 parses as a date object; it must still compare to the URL.
    path = tmp_path / "markets.yaml"
    path.write_text(yaml.safe_dump({"markets": [entry()]}).replace("'2026-09-22'", "2026-09-22"))
    assert load_markets(path)[0].snapshot_date == "2026-09-22"


@pytest.mark.parametrize("markets, message", [
    ([entry(role="mystery")], "role"),
    ([entry(currency="")], "missing: currency"),
    ([entry(snapshot_date="2026-01-01")], "does not appear"),
    ([entry(), entry()], "duplicate"),
    ([entry(role="us_comparison")], "exactly one baseline"),
])
def test_bad_config_rejected(tmp_path, markets, message):
    with pytest.raises(ConfigError, match=message):
        load_markets(write_markets(tmp_path, markets))
