"""Clean: price parsing, filters (one fixture row per drop reason), trim, FX, calendar.

Expected values are worked out by hand from tests/fixtures/clean/*.csv; each fixture
row's name says which step should drop or keep it.
"""
import gzip
import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

from pipeline import clean
from pipeline.config import Market

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures" / "clean"


@pytest.fixture
def settings():
    return yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())


def make_market(currency="USD"):
    return Market(slug="fixture", display_name="Fixture", role="baseline", currency=currency,
                  snapshot_url_listings="https://x.test/2026-09-22/l.csv.gz",
                  snapshot_url_calendar="https://x.test/2026-09-22/c.csv.gz",
                  snapshot_url_reviews="https://x.test/2026-09-22/r.csv.gz",
                  snapshot_date="2026-09-22")


@pytest.fixture
def cleaned(settings):
    raw, notes = clean.read_listings(FIX / "listings.csv")
    steps = clean.StepLog(rows_in=len(raw), notes=notes)
    out = clean.clean_listings(raw, make_market(), settings, steps)
    return out, steps


# ---------- helpers ----------

@pytest.mark.parametrize("raw, expected", [
    ("$1,234.00", 1234.0), ("$95.50", 95.5), ("€80", 80.0), ("R$ 1.234", 1.234),
    ("", None), (None, None), ("$0.00", None), ("n/a", None),
])
def test_parse_price(raw, expected):
    got = clean.parse_price(pd.Series([raw], dtype="string")).iloc[0]
    assert (pd.isna(got) and expected is None) or got == pytest.approx(expected)


def test_quote_currency():
    s = pd.Series(['{"quote": {"currency": "BRL"}}', "", None, "{broken", '{"quote": null}'],
                  dtype="string")
    assert clean.quote_currency(s).tolist() == ["BRL", pd.NA, pd.NA, pd.NA, pd.NA]


def test_fx_derived_from_ecb_quotes(settings):
    fx = settings["fx"]
    assert clean.local_per_usd("USD", fx) == 1.0
    assert clean.local_per_usd("EUR", fx) == pytest.approx(1 / 1.1460)
    assert clean.local_per_usd("BRL", fx) == pytest.approx(5.8726 / 1.1463)  # 5.12309...


def test_fx_missing_currency_or_source_rejected():
    with pytest.raises(clean.CleanError, match="no FX rate"):
        clean.local_per_usd("JPY", {"rates": {}})
    with pytest.raises(clean.CleanError, match="source_url"):
        clean.local_per_usd("EUR", {"rates": {"EUR": {"currency_per_eur": 1, "usd_per_eur": 1.1,
                                                      "as_of": "2026-09-18"}}})


def test_bedroom_bins(settings):
    s = pd.Series([0, 1, 2, 3, 4, 9, None], dtype="float")
    got = clean.bedroom_bin(s, settings["metrics"]["bedroom_bins"]).tolist()
    assert got == ["Studio/1", "Studio/1", "2", "3", "4+", "4+", pd.NA]


# ---------- listings pipeline on the fixture ----------

def test_each_filter_drops_the_expected_rows(cleaned):
    _, steps = cleaned
    got = {s["step"]: s["dropped"] for s in steps.steps}
    assert got == {"valid_id": 1, "room_type": 1, "valid_price": 2, "currency_check": 1,
                   "active": 2, "short_stay": 1, "price_trim": 2}
    assert steps.rows_in == 18 and steps.as_dict()["rows_out"] == 8


def test_or_rule_diagnostic_logged(cleaned):
    _, steps = cleaned
    assert any("OR rule would keep 13 of 13" in n and "AND rule keeps 11" in n
               for n in steps.notes)


def test_price_trim_bounds(cleaned):
    out, steps = cleaned
    # Pre-trim prices are 100..1000 step 100: p1 = 109, p99 = 991 (linear interpolation).
    assert "[109.00, 991.00]" in steps.steps[-1]["reason"]
    assert sorted(out["listing_id"].tolist()) == [2, 3, 4, 5, 6, 7, 8, 9]


def test_usd_market_prices_unchanged(cleaned):
    out, _ = cleaned
    assert (out["price_usd"] == out["price_local"]).all()
    assert set(out["currency"]) == {"USD"}


def test_eur_market_converted_and_original_kept(settings):
    raw, _ = clean.read_listings(FIX / "listings.csv")
    raw["price_quote_raw"] = raw["price_quote_raw"].str.replace("USD", "EUR")
    raw.loc[raw["listing_id"] == "14", "price_quote_raw"] = '{"quote": {"currency": "USD"}}'
    out = clean.clean_listings(raw, make_market("EUR"), settings, clean.StepLog(len(raw)))
    row = out.set_index("listing_id").loc[2]
    assert row["price_local"] == 200.0 and row["currency"] == "EUR"
    assert row["price_usd"] == pytest.approx(200.0 * 1.1460)


def test_bedroom_bins_and_lens_on_fixture(cleaned):
    out, _ = cleaned
    assert out["bedroom_bin"].value_counts().to_dict() == {"4+": 3, "Studio/1": 2, "2": 2, "3": 1}
    assert sorted(out.loc[out["is_vacation_home_lens"], "listing_id"]) == [3, 4, 7, 9]


def test_missing_optional_column_noted_not_fatal(settings, tmp_path):
    df = pd.read_csv(FIX / "listings.csv", dtype=str).drop(columns=["estimated_occupancy_l365d"])
    path = tmp_path / "listings.csv"
    df.to_csv(path, index=False)
    raw, notes = clean.read_listings(path)
    steps = clean.StepLog(len(raw), notes=notes)
    out = clean.clean_listings(raw, make_market(), settings, steps)
    assert out["estimated_occupancy_l365d"].isna().all()
    assert any("estimated_occupancy_l365d" in n for n in steps.notes)


def test_missing_required_column_fails(tmp_path):
    df = pd.read_csv(FIX / "listings.csv", dtype=str).drop(columns=["minimum_nights"])
    path = tmp_path / "listings.csv"
    df.to_csv(path, index=False)
    with pytest.raises(clean.CleanError, match="minimum_nights"):
        clean.read_listings(path)


# ---------- calendar ----------

def test_calendar_restricted_and_flagged(tmp_path):
    path = tmp_path / "calendar.csv.gz"
    with open(FIX / "calendar.csv", "rb") as src, gzip.open(path, "wb") as dst:
        shutil.copyfileobj(src, dst)
    cal, stats = clean.clean_calendar(path, pd.Series([2, 3, 4]))
    assert cal["blocked"].tolist() == [True, False, True]
    assert cal["listing_id"].tolist() == [2, 2, 3]
    assert stats["rows_in"] == 6 and stats["rows_out"] == 3
    assert stats["dropped_not_retained_listing"] == 1
    assert stats["dropped_bad_available_value"] == 1
    assert stats["dropped_bad_date"] == 1
    assert stats["listings_without_calendar"] == 1
    assert stats["dropped_duplicate_listing_date"] == 0


def test_calendar_duplicate_dates_dropped(tmp_path):
    path = tmp_path / "calendar.csv.gz"
    with gzip.open(path, "wt") as fh:
        fh.write("listing_id,date,available\n2,2026-09-23,f\n2,2026-09-23,t\n2,2026-09-24,t\n")
    cal, stats = clean.clean_calendar(path, pd.Series([2]))
    assert len(cal) == 2 and stats["dropped_duplicate_listing_date"] == 1
    assert cal["blocked"].tolist() == [True, False]  # first occurrence kept


# ---------- reviews ----------

def test_reviews_restricted_and_private_columns_never_read(tmp_path):
    path = tmp_path / "reviews.csv.gz"
    with gzip.open(path, "wt") as fh:
        fh.write("listing_id,id,date,reviewer_id,reviewer_name,comments\n"
                 '2,1,2026-05-01,9,Ana,"multi\nline, comment"\n'
                 "3,2,2026-06-15,9,Ben,ok\n"
                 "3,3,bad-date,9,Ben,ok\n"
                 "11,4,2026-06-20,9,Caio,dropped listing\n")
    reviews, stats = clean.clean_reviews(path, pd.Series([2, 3]))
    assert list(reviews.columns) == ["listing_id", "date"]
    assert reviews["listing_id"].tolist() == [2, 3]
    assert stats == {"rows_in": 4, "rows_out": 2, "dropped_not_retained_listing": 1,
                     "dropped_bad_date": 1, "listings_with_reviews": 2,
                     "date_min": "2026-05-01", "date_max": "2026-06-15"}


# ---------- whole market, end to end on the fixture ----------

def test_clean_market_writes_parquet(settings, tmp_path):
    raw_dir = tmp_path / "raw" / "fixture"
    raw_dir.mkdir(parents=True)
    with gzip.open(raw_dir / "reviews.csv.gz", "wt") as fh:
        fh.write("listing_id,id,date,reviewer_id,reviewer_name,comments\n2,1,2026-05-01,9,A,x\n")
    for name in ("listings", "calendar"):
        with open(FIX / f"{name}.csv", "rb") as src, gzip.open(raw_dir / f"{name}.csv.gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
    settings["paths"] = {"raw": str(tmp_path / "raw"), "interim": str(tmp_path / "interim")}
    entry = clean.clean_market(make_market(), settings)
    listings = pd.read_parquet(tmp_path / "interim" / "fixture_listings.parquet")
    calendar = pd.read_parquet(tmp_path / "interim" / "fixture_calendar.parquet")
    assert len(listings) == 8 and entry["listings"]["rows_out"] == 8
    assert entry["vacation_home_lens_rows"] == 4
    # Listing 11 is dropped from listings, so its calendar row goes too.
    assert set(calendar["listing_id"]) == {2, 3}
    reviews = pd.read_parquet(tmp_path / "interim" / "fixture_reviews.parquet")
    assert reviews["listing_id"].tolist() == [2] and entry["reviews"]["rows_out"] == 1
