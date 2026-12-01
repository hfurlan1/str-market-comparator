"""Stage 4: processed CSVs + run log -> small JSON files the static site reads.

Writes site/data/markets.json, seasonality.json, adr_by_bedrooms.json, similarity.json
and meta.json. Numbers are not formatted here (the site formats them); missing values
become null, never NaN, so every file is strict JSON.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from .analyze import CORE_METRICS
from .clean import local_per_usd
from .config import Market
from .runlog import now_iso

SCHEMA_VERSION = 1
CARD_METRICS = ("adr_usd", "occupancy_review_based", "revenue_per_listing_usd", "pro_host_share")
# Metrics that are shares: gaps to the baseline are in percentage points, not percent.
SHARE_METRICS = {"occupancy_review_based", "occupancy_proxy", "pro_host_share"}
METRIC_FIELDS = (
    "n_listings", "occupancy_review_based", "occupancy_proxy", "adr_usd",
    "revenue_per_listing_usd", "revenue_per_listing_usd_calendar", "seasonality_index",
    "pro_host_share", "seasonality_listings", "reviews_in_seasonality_window",
)


def clean_value(value):
    """NaN/inf -> None; numpy scalars -> plain Python numbers."""
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def records(df: pd.DataFrame) -> list[dict]:
    return [{k: clean_value(v) for k, v in row.items()} for row in df.to_dict("records")]


def gap_to_baseline(value: float, base: float, metric: str) -> dict:
    """Signed gap to the baseline: percentage points for shares, percent otherwise."""
    if value is None or base is None:
        return {"value": None, "unit": None}
    if metric in SHARE_METRICS:
        return {"value": (value - base) * 100, "unit": "pts"}
    return {"value": (value / base - 1) * 100 if base else None, "unit": "%"}


def currency_note(market: Market, fx: dict) -> str:
    """Plain-language note on how this market's prices were converted."""
    if market.currency == "USD":
        return "Prices listed in USD."
    spec = fx["rates"][market.currency]
    rate = local_per_usd(market.currency, fx)
    return (f"Prices listed in {market.currency}, converted at 1 USD = {rate:.4f} "
            f"{market.currency} (ECB reference rate, {spec['as_of']}).")


def build_markets(metrics: pd.DataFrame, markets: list[Market], fx: dict) -> dict:
    by_slug = {m.slug: m for m in markets}
    main = metrics[metrics["variant"] == "all"].set_index("slug")
    baseline = next(m.slug for m in markets if m.role == "baseline")
    base = main.loc[baseline]
    out = []
    for slug in [m.slug for m in markets if m.slug in main.index]:
        row, mk = main.loc[slug], by_slug[slug]
        values = {f: clean_value(row[f]) for f in METRIC_FIELDS}
        out.append({
            "slug": slug, "display_name": mk.display_name, "role": mk.role,
            "currency": mk.currency, "snapshot_date": mk.snapshot_date,
            "currency_note": currency_note(mk, fx),
            "metrics": values,
            "vs_baseline": {f: gap_to_baseline(values[f], clean_value(base[f]), f)
                            for f in CARD_METRICS} if slug != baseline else None,
            "similarity_score": clean_value(row["similarity_score"]),
            "rank": int(row["rank"]) if pd.notna(row["rank"]) else None,
        })
    lens = metrics[metrics["variant"] == "vacation_home_lens"]
    lens_out = ({f: clean_value(lens.iloc[0][f]) for f in METRIC_FIELDS} if not lens.empty else None)
    return {"baseline": baseline, "markets": out, "baseline_vacation_home_lens": lens_out}


def build_seasonality(by_month: pd.DataFrame, markets: list[Market]) -> dict:
    main = by_month[by_month["variant"] == "all"]
    baseline = next(m.slug for m in markets if m.role == "baseline")
    months = main[main["slug"] == baseline].sort_values("year_month")
    series = []
    for mk in markets:
        g = main[main["slug"] == mk.slug].sort_values("year_month")
        if g.empty:
            continue
        series.append({"slug": mk.slug, "display_name": mk.display_name, "role": mk.role,
                       "year_months": g["year_month"].tolist(),
                       "share_of_year": [clean_value(v) for v in g["share_of_year"]],
                       "reviews": [int(v) for v in g["reviews"]]})
    return {"labels": months["month_label"].tolist(), "year_months": months["year_month"].tolist(),
            "series": series}


def build_adr_by_bedrooms(adr: pd.DataFrame, markets: list[Market], bins: list[dict]) -> dict:
    labels = [b["label"] for b in bins]
    main = adr[adr["variant"] == "all"].set_index(["slug", "bedroom_bin"])
    series = []
    for mk in markets:
        if mk.slug not in main.index.get_level_values(0):
            continue
        g = main.loc[mk.slug].reindex(labels)
        series.append({"slug": mk.slug, "display_name": mk.display_name, "role": mk.role,
                       "adr_usd": [clean_value(v) for v in g["adr_usd"]],
                       "n_listings": [int(v) if pd.notna(v) else 0 for v in g["n_listings"]]})
    return {"bins": labels, "series": series}


def robust_extremes(sim: pd.DataFrame, loo: pd.DataFrame, baseline: str) -> dict:
    """Most/least similar market, kept only if every robustness check agrees."""
    def order(variant):
        g = sim[sim["baseline_variant"] == variant].sort_values("rank")
        return [s for s in g["slug"] if s != baseline]
    full = order("all")
    if not full:
        return {"most_similar": None, "least_similar": None}
    variants = [order(v) for v in sim["baseline_variant"].unique()]
    loo_orders = [r.split(" > ") for r in loo["ranking"]]
    loo_dropped = list(loo["dropped"])

    def stable(pick, position):
        if any(o and o[position] != pick for o in variants):
            return False
        return all(o[position] == pick for o, d in zip(loo_orders, loo_dropped) if d != pick and o)
    top, bottom = full[0], full[-1]
    return {"most_similar": top if stable(top, 0) else None,
            "least_similar": bottom if stable(bottom, -1) else None,
            "full_order": full}


def build_similarity(sim: pd.DataFrame, loo: pd.DataFrame, baseline: str,
                     markets: list[Market], weights: dict) -> dict:
    names = {m.slug: m.display_name for m in markets}
    gap_cols = [f"z_gap_{c}" for c in CORE_METRICS]
    variants = {}
    for variant, g in sim.groupby("baseline_variant", sort=False):
        g = g.sort_values("rank")
        variants[variant] = [{"slug": r["slug"], "display_name": names.get(r["slug"], r["slug"]),
                              "similarity_score": clean_value(r["similarity_score"]),
                              "rank": int(r["rank"]), "distance": clean_value(r["distance"]),
                              "z_gaps": {c.removeprefix("z_gap_"): clean_value(r[c]) for c in gap_cols}}
                             for _, r in g.iterrows()]
    return {"baseline": baseline, "core_metrics": list(CORE_METRICS), "weights": weights,
            "by_baseline": variants, "leave_one_out": records(loo),
            **robust_extremes(sim, loo, baseline)}


def build_meta(settings: dict, markets: list[Market], run_log: dict) -> dict:
    fx = settings["fx"]
    rates = {}
    for code, spec in fx["rates"].items():
        rates[code] = {"local_per_usd": local_per_usd(code, fx),
                       **{k: spec.get(k) for k in ("as_of", "currency_per_eur", "usd_per_eur",
                                                   "source_url") if spec.get(k) is not None}}
    clean_log = run_log.get("clean", {}).get("markets", {})
    analyze_log = run_log.get("analyze", {})
    row_counts = []
    for mk in markets:
        c = clean_log.get(mk.slug)
        if not c:
            continue
        row_counts.append({"slug": mk.slug, "display_name": mk.display_name,
                           "listings_raw": c["listings"]["rows_in"],
                           "steps": [{k: s[k] for k in ("step", "reason", "dropped", "rows_out")}
                                     for s in c["listings"]["steps"]],
                           "listings_kept": c["listings"]["rows_out"],
                           "calendar_nights": c["calendar"]["rows_out"],
                           "reviews_kept": c.get("reviews", {}).get("rows_out")})
    return {
        "schema_version": SCHEMA_VERSION,
        "build_date": now_iso(),
        "snapshots": [{"slug": m.slug, "display_name": m.display_name,
                       "snapshot_date": m.snapshot_date} for m in markets],
        "filters": settings["filters"],
        "metric_settings": {k: settings["metrics"][k] for k in
                            ("occupancy_horizon_nights", "pro_host_min_listings", "similarity_weights")},
        "vacation_home_lens": settings["vacation_home_lens"],
        "fx": {"source": fx.get("source"), "rates": rates},
        "row_counts": row_counts,
        "sanity_flags": analyze_log.get("sanity_flags", []),
        "calendar_diagnostics": analyze_log.get("calendar_diagnostics", {}),
        "review_occupancy_note": analyze_log.get("review_occupancy_note"),
    }


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=1, allow_nan=False, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def run(markets: list[Market], settings: dict) -> dict:
    """Read processed outputs and write the site's JSON files."""
    processed, site = Path(settings["paths"]["processed"]), Path(settings["paths"]["site_data"])
    site.mkdir(parents=True, exist_ok=True)
    read = lambda name: pd.read_csv(processed / name)
    run_log = json.loads((processed / "run_log.json").read_text(encoding="utf-8"))
    baseline = next(m.slug for m in markets if m.role == "baseline")
    payloads = {
        "markets.json": build_markets(read("metrics.csv"), markets, settings["fx"]),
        "seasonality.json": build_seasonality(read("metrics_by_month.csv"), markets),
        "adr_by_bedrooms.json": build_adr_by_bedrooms(read("adr_by_bedrooms.csv"), markets,
                                                      settings["metrics"]["bedroom_bins"]),
        "similarity.json": build_similarity(read("similarity.csv"),
                                            read("similarity_leave_one_out.csv"), baseline,
                                            markets, settings["metrics"]["similarity_weights"]),
        "meta.json": build_meta(settings, markets, run_log),
    }
    for name, payload in payloads.items():
        write_json(site / name, payload)
    return {"outputs": sorted(payloads),
            "most_similar": payloads["similarity.json"]["most_similar"],
            "least_similar": payloads["similarity.json"]["least_similar"]}
