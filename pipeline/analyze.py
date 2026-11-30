"""Stage 3: cleaned listings + calendars -> market metrics, monthly shares, ADR by size, similarity.

Definitions (see PROJECT_PROMPT.md §6, §11, §12):
- occupancy_proxy: per listing, share of blocked nights in the 90 nights starting at that
  listing's first calendar date; then the mean across listings. An upper bound: owner
  blocks count as occupied.
- occupancy_review_based: mean of estimated_occupancy_l365d / 365 (Inside Airbnb's
  review-based model, capped by them at 255 nights = 70%). A conservative estimate.
- adr_usd: median nightly price in USD (a late-September quote, see §11).
- revenue_per_listing_usd[_review]: adr_usd x occupancy x 365, once per occupancy measure.
- seasonality_index: coefficient of variation (population std / mean) of the 12
  month-of-year blocked shares; each month's share is the mean of per-listing shares.
- pro_host_share: share of listings whose host has >= pro_host_min_listings listings.
- similarity_score: weighted Euclidean distance to the baseline on z-scored core metrics
  (population std across the markets compared), rescaled so the baseline is 100 and the
  most distant market is 0. The score is relative to the markets in the comparison.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Market

log = logging.getLogger(__name__)

CORE_METRICS = ("occupancy_proxy", "adr_usd", "revenue_per_listing_usd",
                "seasonality_index", "pro_host_share")
NIGHTS_PER_YEAR = 365
MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ---------- per-listing and per-month building blocks ----------

def listing_occupancy(calendar: pd.DataFrame, horizon_nights: int) -> pd.Series:
    """Blocked share of each listing's first `horizon_nights` calendar nights."""
    first = calendar.groupby("listing_id")["date"].transform("min")
    window = calendar[calendar["date"] < first + pd.Timedelta(days=horizon_nights)]
    return window.groupby("listing_id")["blocked"].mean()


def monthly_blocked_share(calendar: pd.DataFrame) -> pd.DataFrame:
    """Mean across listings of each listing's blocked share, per month of the year (1-12).

    A 365-day calendar covers every month of the year once; the snapshot month is split
    between its start and the same month a year later.
    """
    cal = calendar.assign(month=calendar["date"].dt.month)
    per_listing = cal.groupby(["listing_id", "month"])["blocked"].mean()
    monthly = per_listing.groupby("month").agg(blocked_share="mean", n_listings="size")
    monthly = monthly.reindex(range(1, 13))
    monthly["month_label"] = MONTH_LABELS
    return monthly.reset_index()


def coefficient_of_variation(values) -> float:
    """Population std / mean; NaN if the mean is 0."""
    arr = np.asarray(values, dtype=float)
    mean = arr.mean()
    return float(arr.std(ddof=0) / mean) if mean else float("nan")


def adr_by_bedrooms(listings: pd.DataFrame, bins: list[dict]) -> pd.DataFrame:
    """Median USD price and count per bedroom group, in the configured order."""
    order = [b["label"] for b in bins]
    grouped = (listings.dropna(subset=["bedroom_bin"])
               .groupby("bedroom_bin")["price_usd"].agg(adr_usd="median", n_listings="size"))
    grouped = grouped.reindex(order)
    grouped["n_listings"] = grouped["n_listings"].fillna(0).astype(int)
    return grouped.rename_axis("bedroom_bin").reset_index()


# ---------- one market ----------

def market_metrics(listings: pd.DataFrame, calendar: pd.DataFrame, settings: dict) -> dict:
    """All headline metrics for one set of listings and their calendars."""
    m = settings["metrics"]
    occ = listing_occupancy(calendar, m["occupancy_horizon_nights"])
    monthly = monthly_blocked_share(calendar)
    adr = float(listings["price_usd"].median())
    occ_proxy = float(occ.mean())
    est = listings["estimated_occupancy_l365d"]
    occ_review = float((est / NIGHTS_PER_YEAR).mean()) if est.notna().any() else float("nan")
    return {
        "n_listings": int(len(listings)),
        "n_listings_with_calendar": int(occ.size),
        "occupancy_proxy": occ_proxy,
        "occupancy_review_based": occ_review,
        "adr_usd": adr,
        "revenue_per_listing_usd": adr * occ_proxy * NIGHTS_PER_YEAR,
        "revenue_per_listing_usd_review": adr * occ_review * NIGHTS_PER_YEAR,
        "seasonality_index": coefficient_of_variation(monthly["blocked_share"]),
        "pro_host_share": float((listings["calculated_host_listings_count"]
                                 >= m["pro_host_min_listings"]).mean()),
    }


# ---------- similarity ----------

def similarity(metrics: pd.DataFrame, baseline: str, weights: dict) -> pd.DataFrame:
    """Score markets (index = slug) by closeness to `baseline` on the core metrics.

    Returns per-metric z-gaps (market z minus baseline z), the weighted distance and a
    0-100 score (baseline 100, most distant market 0).
    """
    cols = [c for c in CORE_METRICS if weights.get(c, 0)]
    w = np.array([float(weights[c]) for c in cols])
    values = metrics[cols].astype(float)
    std = values.std(ddof=0).replace(0, np.nan)
    z = ((values - values.mean()) / std).fillna(0.0)
    gaps = z - z.loc[baseline]
    distance = np.sqrt((gaps.pow(2) * w).sum(axis=1) / w.sum())
    furthest = distance.max()
    score = 100 * (1 - distance / furthest) if furthest > 0 else pd.Series(100.0, index=distance.index)
    out = gaps.add_prefix("z_gap_")
    out["distance"] = distance
    out["similarity_score"] = score
    out["rank"] = score.rank(ascending=False, method="min").astype(int)
    return out.sort_values("rank")


def leave_one_out(metrics: pd.DataFrame, baseline: str, weights: dict) -> pd.DataFrame:
    """Re-rank with each non-baseline market removed; report whether the others keep their order."""
    full = similarity(metrics, baseline, weights)
    full_order = [s for s in full.index if s != baseline]
    rows = []
    for dropped in full_order:
        sub = similarity(metrics.drop(index=dropped), baseline, weights)
        order = [s for s in sub.index if s != baseline]
        expected = [s for s in full_order if s != dropped]
        rows.append({"dropped": dropped, "ranking": " > ".join(order),
                     "same_order_as_full": order == expected})
    return pd.DataFrame(rows)


# ---------- sanity ----------

def sanity_flags(metrics: pd.DataFrame, sanity: dict) -> list[str]:
    """Human-readable warnings for values outside plausible ranges."""
    flags = []
    for slug, row in metrics.iterrows():
        for col in ("occupancy_proxy", "occupancy_review_based"):
            v = row[col]
            if pd.notna(v) and not sanity["occupancy_min"] <= v <= sanity["occupancy_max"]:
                flags.append(f"{slug}: {col} {v:.1%} outside "
                             f"{sanity['occupancy_min']:.0%}-{sanity['occupancy_max']:.0%}")
        if not sanity["adr_usd_min"] <= row["adr_usd"] <= sanity["adr_usd_max"]:
            flags.append(f"{slug}: adr_usd ${row['adr_usd']:.0f} outside "
                         f"${sanity['adr_usd_min']}-${sanity['adr_usd_max']}")
        gap = row["occupancy_proxy"] - row["occupancy_review_based"]
        if pd.notna(gap) and abs(gap) > sanity["max_occupancy_gap"]:
            flags.append(f"{slug}: calendar proxy and review-based occupancy differ by "
                         f"{gap * 100:+.0f} points")
    return flags


# ---------- stage ----------

def _load(slug: str, interim: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    return (pd.read_parquet(interim / f"{slug}_listings.parquet"),
            pd.read_parquet(interim / f"{slug}_calendar.parquet"))


def _round(df: pd.DataFrame) -> pd.DataFrame:
    return df.round(6)


def run(markets: list[Market], settings: dict) -> dict:
    """Compute and write all metrics files; return the run-log section."""
    paths, m = settings["paths"], settings["metrics"]
    interim, out = Path(paths["interim"]), Path(paths["processed"])
    out.mkdir(parents=True, exist_ok=True)
    baseline = next(mk for mk in markets if mk.role == "baseline")
    weights = m["similarity_weights"]
    lens_cfg = settings["vacation_home_lens"]

    rows, monthly_parts, adr_parts = [], [], []
    for mk in markets:
        listings, calendar = _load(mk.slug, interim)
        variants = [("all", listings, calendar)]
        if mk.role == "baseline":
            lens = listings[listings["is_vacation_home_lens"]]
            variants.append(("vacation_home_lens", lens,
                             calendar[calendar["listing_id"].isin(lens["listing_id"])]))
        for variant, lst, cal in variants:
            rows.append({"slug": mk.slug, "variant": variant, "display_name": mk.display_name,
                         "role": mk.role, "currency": mk.currency,
                         "snapshot_date": mk.snapshot_date,
                         **market_metrics(lst, cal, settings)})
            monthly_parts.append(monthly_blocked_share(cal).assign(slug=mk.slug, variant=variant))
            adr_parts.append(adr_by_bedrooms(lst, m["bedroom_bins"]).assign(slug=mk.slug, variant=variant))
        log.info("%s: %s listings", mk.slug, f"{len(listings):,}")

    metrics = pd.DataFrame(rows)
    main = metrics[metrics["variant"] == "all"].set_index("slug")
    sim_parts = [similarity(main, baseline.slug, weights).assign(baseline_variant="all")]
    lens_row = metrics[(metrics["slug"] == baseline.slug) & (metrics["variant"] == "vacation_home_lens")]
    if not lens_row.empty:
        alt = main.copy()
        alt.loc[baseline.slug] = lens_row.set_index("slug").loc[baseline.slug]
        sim_parts.append(similarity(alt, baseline.slug, weights)
                         .assign(baseline_variant="vacation_home_lens"))
    sim = pd.concat(sim_parts).rename_axis("slug").reset_index()
    metrics = metrics.merge(sim.loc[sim["baseline_variant"] == "all", ["slug", "similarity_score", "rank"]]
                            .assign(variant="all"), on=["slug", "variant"], how="left")
    loo = leave_one_out(main, baseline.slug, weights)

    files = {
        "metrics.csv": metrics,
        "metrics_by_month.csv": pd.concat(monthly_parts)[["slug", "variant", "month", "month_label",
                                                          "blocked_share", "n_listings"]],
        "adr_by_bedrooms.csv": pd.concat(adr_parts)[["slug", "variant", "bedroom_bin",
                                                     "adr_usd", "n_listings"]],
        "similarity.csv": sim,
        "similarity_leave_one_out.csv": loo,
    }
    for name, df in files.items():
        _round(df).to_csv(out / name, index=False)

    flags = sanity_flags(metrics.set_index("slug"), settings["sanity"])
    return {"outputs": sorted(files), "baseline": baseline.slug,
            "similarity_weights": weights, "sanity_flags": flags,
            "leave_one_out_all_stable": bool(loo["same_order_as_full"].all()),
            "review_occupancy_note": "Inside Airbnb caps estimated_occupancy_l365d at 255 nights (70%)"}
