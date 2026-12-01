"""Load and validate config/markets.yaml and config/settings.yaml."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ROLES = {"baseline", "case_study", "us_comparison", "international"}
REQUIRED_MARKET_KEYS = (
    "slug", "display_name", "role", "currency",
    "snapshot_url_listings", "snapshot_url_calendar", "snapshot_url_reviews", "snapshot_date",
)


class ConfigError(ValueError):
    """Raised when a config file is missing keys or has inconsistent values."""


@dataclass(frozen=True)
class Market:
    slug: str
    display_name: str
    role: str
    currency: str
    snapshot_url_listings: str
    snapshot_url_calendar: str
    snapshot_url_reviews: str
    snapshot_date: str

    def url_for(self, kind: str) -> str:
        """Return the snapshot URL for 'listings', 'calendar' or 'reviews'."""
        return getattr(self, f"snapshot_url_{kind}")


def _market_from_dict(entry: dict, index: int) -> Market:
    missing = [k for k in REQUIRED_MARKET_KEYS if not entry.get(k)]
    if missing:
        raise ConfigError(f"market #{index + 1} is missing: {', '.join(missing)}")
    values = {k: str(entry[k]) for k in REQUIRED_MARKET_KEYS}
    if values["role"] not in ROLES:
        raise ConfigError(f"{values['slug']}: role must be one of {sorted(ROLES)}")
    for kind in ("listings", "calendar", "reviews"):
        if values["snapshot_date"] not in values[f"snapshot_url_{kind}"]:
            raise ConfigError(
                f"{values['slug']}: snapshot_date {values['snapshot_date']} "
                f"does not appear in snapshot_url_{kind}"
            )
    return Market(**values)


def load_markets(path: Path) -> list[Market]:
    """Read markets.yaml; require unique slugs and exactly one baseline."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    markets = [_market_from_dict(m, i) for i, m in enumerate(data.get("markets") or [])]
    if not markets:
        raise ConfigError(f"{path}: no markets defined")
    slugs = [m.slug for m in markets]
    if len(set(slugs)) != len(slugs):
        raise ConfigError(f"{path}: duplicate slugs in {slugs}")
    baselines = [m.slug for m in markets if m.role == "baseline"]
    if len(baselines) != 1:
        raise ConfigError(f"{path}: need exactly one baseline market, found {baselines}")
    return markets


def load_settings(path: Path) -> dict:
    """Read settings.yaml as a plain dict."""
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
