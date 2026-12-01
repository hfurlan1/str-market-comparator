"""Stage 2: raw Inside Airbnb files -> filtered vacation-home listings and their calendars.

Column mapping is explicit (LISTING_COLUMNS / CALENDAR_COLUMNS) because Inside Airbnb
columns change between snapshots. Every filter step records rows in/out and its reason
for the run log.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Market

log = logging.getLogger(__name__)

# Raw listings column -> pipeline column. Checked against the 2026-09 snapshots (90 columns).
LISTING_COLUMNS = {
    "id": "listing_id",
    "room_type": "room_type",
    "property_type": "property_type",
    "bedrooms": "bedrooms",
    "price": "price_raw",
    "price_quote_raw": "price_quote_raw",
    "availability_365": "availability_365",
    "number_of_reviews_ltm": "number_of_reviews_ltm",
    "minimum_nights": "minimum_nights",
    "calculated_host_listings_count": "calculated_host_listings_count",
    "estimated_occupancy_l365d": "estimated_occupancy_l365d",
    "last_scraped": "last_scraped",
}
# Optional: missing columns become empty and are noted in the log instead of failing.
OPTIONAL_LISTING_COLUMNS = {"price_quote_raw", "estimated_occupancy_l365d", "last_scraped"}
CALENDAR_COLUMNS = {"listing_id": "listing_id", "date": "date", "available": "available"}
# Reviews also hold reviewer names and comment text; only these two columns are ever read.
REVIEW_COLUMNS = {"listing_id": "listing_id", "date": "date"}
CALENDAR_CHUNK_ROWS = 2_000_000

LISTINGS_OUT = [
    "listing_id", "property_type", "bedrooms", "bedroom_bin", "currency",
    "price_local", "price_usd", "availability_365", "number_of_reviews_ltm",
    "minimum_nights", "calculated_host_listings_count", "estimated_occupancy_l365d",
    "is_vacation_home_lens",
]


class CleanError(RuntimeError):
    """Raw data cannot be cleaned as configured."""


@dataclass
class StepLog:
    """Row counts for one market's cleaning, in filter order."""
    rows_in: int
    steps: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def apply(self, df: pd.DataFrame, keep: pd.Series, step: str, reason: str) -> pd.DataFrame:
        """Keep rows where `keep` is True and record how many were dropped and why."""
        out = df[keep.fillna(False).to_numpy(dtype=bool)]
        self.steps.append({"step": step, "reason": reason, "rows_in": len(df),
                           "rows_out": len(out), "dropped": len(df) - len(out)})
        return out

    def as_dict(self) -> dict:
        rows_out = self.steps[-1]["rows_out"] if self.steps else self.rows_in
        return {"rows_in": self.rows_in, "rows_out": rows_out,
                "steps": self.steps, "notes": self.notes}


# ---------- small, separately tested helpers ----------

def parse_price(values: pd.Series) -> pd.Series:
    """'$1,234.00' -> 1234.0. Blank, unparseable or non-positive prices -> NaN.

    Inside Airbnb writes '$' for every currency, so the symbol is ignored here and the
    currency is taken from markets.yaml (and checked against the price quote).
    """
    text = values.astype("string").str.replace(r"[^0-9.\-]", "", regex=True)
    prices = pd.to_numeric(text, errors="coerce")
    return prices.where(prices > 0)


def quote_currency(raw: pd.Series) -> pd.Series:
    """Currency code from the price_quote_raw JSON, or <NA> if absent or unparseable."""
    def one(value):
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            return (json.loads(value).get("quote") or {}).get("currency")
        except (ValueError, AttributeError):
            return None
    return raw.map(one).astype("string")


def local_per_usd(currency: str, fx: dict) -> float:
    """Units of local currency per 1 USD, derived from the configured ECB quotes."""
    rates = (fx or {}).get("rates") or {}
    if currency not in rates:
        raise CleanError(f"no FX rate configured for {currency} in settings.yaml")
    spec = rates[currency]
    if "local_per_usd" in spec:
        return float(spec["local_per_usd"])
    for key in ("currency_per_eur", "usd_per_eur", "as_of", "source_url"):
        if not spec.get(key):
            raise CleanError(f"FX rate for {currency} is missing '{key}'")
    return float(spec["currency_per_eur"]) / float(spec["usd_per_eur"])


def bedroom_bin(bedrooms: pd.Series, bins: list[dict]) -> pd.Series:
    """Label each listing with its bedroom group; <NA> when bedrooms is unknown."""
    labels = pd.Series(pd.NA, index=bedrooms.index, dtype="string")
    for b in bins:
        upper = np.inf if b.get("max") is None else b["max"]
        labels[(bedrooms >= b["min"]) & (bedrooms <= upper)] = b["label"]
    return labels


def percentile_bounds(prices: pd.Series, lower_pct: float, upper_pct: float) -> tuple[float, float]:
    """Linear-interpolated percentiles (numpy default) used for the per-market trim."""
    return (float(np.percentile(prices, lower_pct)), float(np.percentile(prices, upper_pct)))


# ---------- listings ----------

def read_listings(path: Path) -> tuple[pd.DataFrame, list[str]]:
    """Read only the mapped columns; return the frame and notes on missing optional columns."""
    header = pd.read_csv(path, nrows=0).columns
    missing_required = [c for c in LISTING_COLUMNS
                        if c not in header and c not in OPTIONAL_LISTING_COLUMNS]
    if missing_required:
        raise CleanError(f"{path}: missing columns {missing_required}")
    present = [c for c in LISTING_COLUMNS if c in header]
    df = pd.read_csv(path, usecols=present, dtype={"id": "string", "price": "string",
                                                    "price_quote_raw": "string"},
                     low_memory=False)
    notes = []
    for col in LISTING_COLUMNS:
        if col not in header:
            df[col] = pd.NA
            notes.append(f"column '{col}' not in this snapshot; treated as missing")
    return df.rename(columns=LISTING_COLUMNS), notes


def clean_listings(raw: pd.DataFrame, market: Market, settings: dict,
                   steps: StepLog) -> pd.DataFrame:
    """Apply the vacation-home filters, trim prices and convert to USD."""
    f, m = settings["filters"], settings["metrics"]
    df = raw.copy()
    df["listing_id"] = pd.to_numeric(df["listing_id"], errors="coerce").astype("Int64")
    for col in ("bedrooms", "availability_365", "number_of_reviews_ltm", "minimum_nights",
                "calculated_host_listings_count", "estimated_occupancy_l365d"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["price_local"] = parse_price(df["price_raw"])
    df["quote_currency"] = quote_currency(df["price_quote_raw"])

    df = steps.apply(df, df["listing_id"].notna(), "valid_id", "listing id missing or not numeric")
    df = steps.apply(df, df["room_type"] == f["room_type"], "room_type",
                     f"room_type is not '{f['room_type']}'")
    df = steps.apply(df, df["price_local"].notna(), "valid_price",
                     "price blank, unparseable or not positive (listing not bookable)")
    mismatch = df["quote_currency"].notna() & (df["quote_currency"] != market.currency)
    df = steps.apply(df, ~mismatch, "currency_check",
                     f"price quote currency is not {market.currency}")

    reviews_ok = df["number_of_reviews_ltm"].fillna(0) >= f["min_number_of_reviews_ltm"]
    open_ok = df["availability_365"].fillna(0) >= f["min_availability_365"]
    steps.notes.append(f"active rule diagnostic: the original OR rule would keep "
                       f"{int((reviews_ok | open_ok).sum())} of {len(df)} rows at this step; "
                       f"the AND rule keeps {int((reviews_ok & open_ok).sum())}")
    df = steps.apply(df, reviews_ok & open_ok, "active",
                     f"fewer than {f['min_number_of_reviews_ltm']} reviews in last 12 months "
                     f"or availability_365 below {f['min_availability_365']}")
    limit = f["max_minimum_nights_exclusive"]
    df = steps.apply(df, df["minimum_nights"].fillna(0) < limit, "short_stay",
                     f"minimum_nights is {limit} or more (monthly rental)")

    if df.empty:
        raise CleanError(f"{market.slug}: no listings left before the price trim")
    lo, hi = percentile_bounds(df["price_local"], f["price_trim_lower_pct"], f["price_trim_upper_pct"])
    df = steps.apply(df, df["price_local"].between(lo, hi), "price_trim",
                     f"price outside the market's p{f['price_trim_lower_pct']}–"
                     f"p{f['price_trim_upper_pct']} range [{lo:.2f}, {hi:.2f}] {market.currency}")

    rate = local_per_usd(market.currency, settings.get("fx"))
    df["currency"] = market.currency
    df["price_usd"] = df["price_local"] / rate
    df["bedroom_bin"] = bedroom_bin(df["bedrooms"], m["bedroom_bins"])
    lens = settings["vacation_home_lens"]
    df["is_vacation_home_lens"] = (df["property_type"].isin(lens["property_types"])
                                   & (df["bedrooms"] >= lens["min_bedrooms"]))
    steps.notes.append(f"FX: 1 USD = {rate:.6f} {market.currency}")
    if df["estimated_occupancy_l365d"].isna().all():
        steps.notes.append("estimated_occupancy_l365d unavailable: review-based occupancy will be skipped")
    return df[LISTINGS_OUT].reset_index(drop=True)


# ---------- calendar ----------

def clean_calendar(path: Path, keep_ids: pd.Series) -> tuple[pd.DataFrame, dict]:
    """Keep calendar rows for retained listings; available 't'/'f' -> blocked False/True.

    Read in chunks so the largest market (~18M rows) fits in modest memory.
    """
    header = pd.read_csv(path, nrows=0).columns
    missing = [c for c in CALENDAR_COLUMNS if c not in header]
    if missing:
        raise CleanError(f"{path}: missing columns {missing}")
    ids = set(int(i) for i in keep_ids)
    rows_in = bad_available = bad_date = 0
    parts = []
    for chunk in pd.read_csv(path, usecols=list(CALENDAR_COLUMNS), chunksize=CALENDAR_CHUNK_ROWS,
                             dtype={"listing_id": "int64", "available": "string", "date": "string"}):
        rows_in += len(chunk)
        chunk = chunk[chunk["listing_id"].isin(ids)]
        valid = chunk["available"].isin(["t", "f"])
        bad_available += int((~valid).sum())
        chunk = chunk[valid]
        dates = pd.to_datetime(chunk["date"], format="%Y-%m-%d", errors="coerce")
        bad_date += int(dates.isna().sum())
        parts.append(pd.DataFrame({"listing_id": chunk["listing_id"].to_numpy(),
                                   "date": dates.to_numpy(),
                                   "blocked": (chunk["available"] == "f").to_numpy()})
                     .dropna(subset=["date"]))
    cal = (pd.concat(parts, ignore_index=True) if parts
           else pd.DataFrame({"listing_id": pd.Series(dtype="int64"),
                              "date": pd.Series(dtype="datetime64[ns]"),
                              "blocked": pd.Series(dtype="bool")}))
    before = len(cal)
    cal = cal.drop_duplicates(["listing_id", "date"], keep="first").reset_index(drop=True)
    duplicates = before - len(cal)
    days = cal.groupby("listing_id").size()
    stats = {
        "rows_in": rows_in,
        "rows_out": len(cal),
        "dropped_not_retained_listing": rows_in - before - bad_available - bad_date,
        "dropped_duplicate_listing_date": duplicates,
        "dropped_bad_available_value": bad_available,
        "dropped_bad_date": bad_date,
        "listings_with_calendar": int(days.size),
        "listings_without_calendar": len(ids) - int(days.size),
        "days_per_listing_min": int(days.min()) if days.size else 0,
        "days_per_listing_max": int(days.max()) if days.size else 0,
        "date_min": str(cal["date"].min().date()) if len(cal) else None,
        "date_max": str(cal["date"].max().date()) if len(cal) else None,
        "note": "calendar has no price column in these snapshots; ADR comes from listings "
                "price (a quote for one short stay right after the scrape)",
    }
    return cal, stats


# ---------- reviews ----------

def clean_reviews(path: Path, keep_ids: pd.Series) -> tuple[pd.DataFrame, dict]:
    """Review dates for retained listings (one row per review). Used for seasonality.

    Reads only listing_id and date, so reviewer names and comments never enter the pipeline.
    """
    header = pd.read_csv(path, nrows=0).columns
    missing = [c for c in REVIEW_COLUMNS if c not in header]
    if missing:
        raise CleanError(f"{path}: missing columns {missing}")
    ids = set(int(i) for i in keep_ids)
    rows_in = bad_date = 0
    parts = []
    for chunk in pd.read_csv(path, usecols=list(REVIEW_COLUMNS), chunksize=CALENDAR_CHUNK_ROWS,
                             dtype={"listing_id": "int64", "date": "string"}):
        rows_in += len(chunk)
        chunk = chunk[chunk["listing_id"].isin(ids)]
        dates = pd.to_datetime(chunk["date"], format="%Y-%m-%d", errors="coerce")
        bad_date += int(dates.isna().sum())
        parts.append(pd.DataFrame({"listing_id": chunk["listing_id"].to_numpy(),
                                   "date": dates.to_numpy()}).dropna(subset=["date"]))
    reviews = (pd.concat(parts, ignore_index=True) if parts
               else pd.DataFrame({"listing_id": pd.Series(dtype="int64"),
                                  "date": pd.Series(dtype="datetime64[ns]")}))
    stats = {
        "rows_in": rows_in,
        "rows_out": len(reviews),
        "dropped_not_retained_listing": rows_in - len(reviews) - bad_date,
        "dropped_bad_date": bad_date,
        "listings_with_reviews": int(reviews["listing_id"].nunique()),
        "date_min": str(reviews["date"].min().date()) if len(reviews) else None,
        "date_max": str(reviews["date"].max().date()) if len(reviews) else None,
    }
    return reviews, stats


# ---------- stage ----------

def clean_market(market: Market, settings: dict) -> dict:
    """Clean one market and write its interim parquet files; return its run-log entry."""
    paths = settings["paths"]
    raw_dir = Path(paths["raw"]) / market.slug
    out_dir = Path(paths["interim"])
    out_dir.mkdir(parents=True, exist_ok=True)

    raw, notes = read_listings(raw_dir / "listings.csv.gz")
    steps = StepLog(rows_in=len(raw), notes=notes)
    listings = clean_listings(raw, market, settings, steps)
    calendar, cal_stats = clean_calendar(raw_dir / "calendar.csv.gz", listings["listing_id"])
    reviews, review_stats = clean_reviews(raw_dir / "reviews.csv.gz", listings["listing_id"])

    listings.to_parquet(out_dir / f"{market.slug}_listings.parquet", index=False)
    calendar.to_parquet(out_dir / f"{market.slug}_calendar.parquet", index=False)
    reviews.to_parquet(out_dir / f"{market.slug}_reviews.parquet", index=False)
    log.info("%s: listings %s -> %s, calendar %s -> %s", market.slug, f"{steps.rows_in:,}",
             f"{len(listings):,}", f"{cal_stats['rows_in']:,}", f"{cal_stats['rows_out']:,}")
    return {
        "currency": market.currency,
        "listings": steps.as_dict(),
        "vacation_home_lens_rows": int(listings["is_vacation_home_lens"].sum()),
        "bedroom_bins": listings["bedroom_bin"].value_counts(dropna=False)
                        .rename(index=lambda k: "unknown" if pd.isna(k) else k).to_dict(),
        "calendar": cal_stats,
        "reviews": review_stats,
    }


def run(markets: list[Market], settings: dict) -> dict:
    """Clean every market; return the run-log section keyed by slug."""
    return {m.slug: clean_market(m, settings) for m in markets}
