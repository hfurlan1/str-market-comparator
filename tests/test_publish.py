"""Publish: JSON files match a small schema, are strict JSON, and carry correct gaps.

Uses a hand-made processed folder: baseline A plus markets B and C.
"""
import json
import math
from pathlib import Path

import pandas as pd
import pytest
import yaml

from pipeline import publish
from pipeline.config import Market

ROOT = Path(__file__).resolve().parents[1]

# A tiny schema language: {key: type} or {key: (type, None)} for nullable; nested dicts/lists.
NUM = (int, float)
METRICS = {f: (NUM, None) for f in publish.METRIC_FIELDS}
GAP = {"value": (NUM, None), "unit": (str, None)}
SCHEMA = {
    "markets.json": {
        "baseline": str,
        "markets": [{"slug": str, "display_name": str, "role": str, "currency": str,
                     "snapshot_date": str, "currency_note": str, "metrics": METRICS,
                     "vs_baseline": ({f: GAP for f in publish.CARD_METRICS}, None),
                     "similarity_score": (NUM, None), "rank": (int, None)}],
        "baseline_vacation_home_lens": (METRICS, None),
    },
    "seasonality.json": {
        "labels": [str], "year_months": [str],
        "series": [{"slug": str, "display_name": str, "role": str, "year_months": [str],
                    "share_of_year": [(NUM, None)], "reviews": [int]}],
    },
    "adr_by_bedrooms.json": {
        "bins": [str],
        "series": [{"slug": str, "display_name": str, "role": str,
                    "adr_usd": [(NUM, None)], "n_listings": [int]}],
    },
    "similarity.json": {
        "baseline": str, "core_metrics": [str], "weights": dict,
        "by_baseline": dict, "leave_one_out": [dict],
        "most_similar": (str, None), "least_similar": (str, None), "full_order": [str],
    },
    "meta.json": {
        "schema_version": int, "build_date": str,
        "snapshots": [{"slug": str, "display_name": str, "snapshot_date": str}],
        "filters": dict, "metric_settings": dict, "vacation_home_lens": dict,
        "fx": {"source": str, "rates": dict},
        "row_counts": [{"slug": str, "display_name": str, "listings_raw": int,
                        "steps": [dict], "listings_kept": int, "calendar_nights": int,
                        "reviews_kept": (int, None)}],
        "sanity_flags": [str], "calendar_diagnostics": dict, "review_occupancy_note": (str, None),
    },
}


def check(value, schema, path="$"):
    """Raise AssertionError naming the first place `value` does not match `schema`."""
    if isinstance(schema, tuple) and len(schema) == 2 and schema[1] is None:
        if value is None:
            return
        schema = schema[0]
    if isinstance(schema, dict):
        assert isinstance(value, dict), f"{path}: expected object"
        missing = set(schema) - set(value)
        assert not missing, f"{path}: missing {sorted(missing)}"
        for key, sub in schema.items():
            check(value[key], sub, f"{path}.{key}")
    elif isinstance(schema, list):
        assert isinstance(value, list) and value, f"{path}: expected non-empty list"
        for i, item in enumerate(value):
            check(item, schema[0], f"{path}[{i}]")
    else:
        ok = isinstance(value, schema) and not isinstance(value, bool)
        assert ok, f"{path}: expected {schema}, got {type(value).__name__}"
        if isinstance(value, float):
            assert math.isfinite(value), f"{path}: not finite"


def market(slug, role, currency="USD"):
    return Market(slug=slug, display_name=slug.upper(), role=role, currency=currency,
                  snapshot_url_listings=f"https://x.test/{slug}/2026-09-22/l",
                  snapshot_url_calendar=f"https://x.test/{slug}/2026-09-22/c",
                  snapshot_url_reviews=f"https://x.test/{slug}/2026-09-22/r",
                  snapshot_date="2026-09-22")


MARKETS = [market("a", "baseline"), market("b", "us_comparison"),
           market("c", "international", "EUR")]


def metrics_row(slug, variant, adr, occ, pro, score, rank):
    return {"slug": slug, "variant": variant, "n_listings": 10, "occupancy_review_based": occ,
            "occupancy_proxy": occ + 0.05, "adr_usd": adr, "revenue_per_listing_usd": adr * occ * 365,
            "revenue_per_listing_usd_calendar": adr * (occ + 0.05) * 365, "seasonality_index": 0.2,
            "pro_host_share": pro, "seasonality_listings": 8, "reviews_in_seasonality_window": 100,
            "similarity_score": score, "rank": rank}


@pytest.fixture
def built(tmp_path):
    settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())
    processed, site = tmp_path / "processed", tmp_path / "site"
    processed.mkdir()
    settings["paths"] = {"processed": str(processed), "site_data": str(site)}
    pd.DataFrame([metrics_row("a", "all", 200, 0.25, 0.5, 100, 1),
                  metrics_row("a", "vacation_home_lens", 400, 0.3, 0.4, None, None),
                  metrics_row("b", "all", 250, 0.30, 0.4, 60, 2),
                  metrics_row("c", "all", 100, 0.20, 0.6, 0, 3)]).to_csv(processed / "metrics.csv", index=False)
    months = pd.period_range("2025-09", "2026-08", freq="M")
    pd.DataFrame([{"slug": s, "variant": "all", "year_month": str(p), "month": p.month,
                   "month_label": f"M{p.month}", "reviews": 10, "share_of_year": 1 / 12}
                  for s in "abc" for p in months]).to_csv(processed / "metrics_by_month.csv", index=False)
    pd.DataFrame([{"slug": s, "variant": "all", "bedroom_bin": b, "adr_usd": 100.0, "n_listings": 3}
                  for s in "abc" for b in ["Studio/1", "2", "3"]]).to_csv(processed / "adr_by_bedrooms.csv", index=False)
    gaps = {f"z_gap_{c}": 0.0 for c in publish.CORE_METRICS}
    pd.DataFrame([{"slug": s, **gaps, "distance": d, "similarity_score": sc, "rank": r, "baseline_variant": v}
                  for v in ("all", "vacation_home_lens")
                  for s, d, sc, r in [("a", 0, 100, 1), ("b", 1, 60, 2), ("c", 2, 0, 3)]]
                 ).to_csv(processed / "similarity.csv", index=False)
    pd.DataFrame([{"dropped": "b", "ranking": "c", "same_order_as_full": True},
                  {"dropped": "c", "ranking": "b", "same_order_as_full": True}]
                 ).to_csv(processed / "similarity_leave_one_out.csv", index=False)
    step = {"step": "room_type", "reason": "r", "rows_in": 20, "rows_out": 10, "dropped": 10}
    (processed / "run_log.json").write_text(json.dumps({
        "clean": {"markets": {s: {"listings": {"rows_in": 20, "rows_out": 10, "steps": [step]},
                                  "calendar": {"rows_out": 3650}, "reviews": {"rows_out": 99}}
                              for s in "abc"}},
        "analyze": {"sanity_flags": ["c: something"], "calendar_diagnostics": {"a": {}},
                    "review_occupancy_note": "capped"}}))
    publish.run(MARKETS, settings)
    return {name: json.loads((site / name).read_text()) for name in SCHEMA}


@pytest.mark.parametrize("name", list(SCHEMA))
def test_json_matches_schema(built, name):
    check(built[name], SCHEMA[name])


def test_files_are_strict_json(built, tmp_path):
    for path in (tmp_path / "site").glob("*.json"):
        json.loads(path.read_text(), parse_constant=lambda c: pytest.fail(f"{path.name}: {c}"))


def test_gaps_to_baseline(built):
    b = next(m for m in built["markets.json"]["markets"] if m["slug"] == "b")
    assert b["vs_baseline"]["adr_usd"] == {"value": pytest.approx(25.0), "unit": "%"}            # 250 vs 200
    assert b["vs_baseline"]["occupancy_review_based"] == {"value": pytest.approx(5.0), "unit": "pts"}
    assert b["vs_baseline"]["pro_host_share"]["value"] == pytest.approx(-10.0)
    base = built["markets.json"]["markets"][0]
    assert base["role"] == "baseline" and base["vs_baseline"] is None
    assert base["similarity_score"] == 100 and base["rank"] == 1


def test_currency_note_cites_rate_and_date(built):
    c = next(m for m in built["markets.json"]["markets"] if m["slug"] == "c")
    assert "1 USD = 0.8726 EUR" in c["currency_note"] and "2026-09-18" in c["currency_note"]


def test_lens_and_meta(built):
    assert built["markets.json"]["baseline_vacation_home_lens"]["adr_usd"] == 400
    meta = built["meta.json"]
    assert meta["fx"]["rates"]["BRL"]["local_per_usd"] == pytest.approx(5.8726 / 1.1463)
    assert meta["row_counts"][0]["listings_kept"] == 10 and meta["sanity_flags"] == ["c: something"]


@pytest.mark.parametrize("loo, lens_order, expected", [
    # Every check agrees on both ends.
    ([("b", "c"), ("c", "b")], ["b", "c"], ("b", "c")),
    # The lens baseline flips the order, so neither end is robust.
    ([("b", "c"), ("c", "b")], ["c", "b"], (None, None)),
])
def test_robust_extremes(loo, lens_order, expected):
    rows = [{"slug": "a", "rank": 1, "baseline_variant": v} for v in ("all", "lens")]
    rows += [{"slug": s, "rank": i + 2, "baseline_variant": "all"} for i, s in enumerate(["b", "c"])]
    rows += [{"slug": s, "rank": i + 2, "baseline_variant": "lens"} for i, s in enumerate(lens_order)]
    loo_df = pd.DataFrame([{"dropped": d, "ranking": r} for d, r in loo])
    got = publish.robust_extremes(pd.DataFrame(rows), loo_df, "a")
    assert (got["most_similar"], got["least_similar"]) == expected


def test_robust_extremes_on_real_like_case():
    # Mirrors the real data: top is stable, bottom swaps when a market is removed.
    rows = [{"slug": s, "rank": r, "baseline_variant": v}
            for v in ("all", "lens") for s, r in [("fl", 1), ("nv", 2), ("hi", 3), ("es", 4), ("br", 5)]]
    loo_df = pd.DataFrame([{"dropped": "nv", "ranking": "hi > br > es"},
                           {"dropped": "hi", "ranking": "nv > es > br"},
                           {"dropped": "es", "ranking": "nv > br > hi"},
                           {"dropped": "br", "ranking": "nv > es > hi"}])
    got = publish.robust_extremes(pd.DataFrame(rows), loo_df, "fl")
    assert got["most_similar"] == "nv" and got["least_similar"] is None
