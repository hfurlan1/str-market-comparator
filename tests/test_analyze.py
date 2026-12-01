"""Analyze: every metric against hand-computed values.

Fixture market: three listings with 365-night calendars starting 2026-09-23.
  L1 blocked every night; L2 blocked the first 45 nights (Sep 23 - Nov 6); L3 never blocked.
  Prices 100 / 200 / 300 USD; host listing counts 1 / 5 / 10;
  estimated_occupancy_l365d 73 / 146 / 0 nights.
  Reviews (snapshot 2026-09-22, window Sep 2025 - Aug 2026): see REVIEW_COUNTS.
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from pipeline import analyze

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings():
    return yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())


@pytest.fixture
def calendar():
    dates = pd.date_range("2026-09-23", periods=365, freq="D")
    l2 = np.zeros(365, dtype=bool)
    l2[:45] = True
    return pd.concat([
        pd.DataFrame({"listing_id": 1, "date": dates, "blocked": True}),
        pd.DataFrame({"listing_id": 2, "date": dates, "blocked": l2}),
        pd.DataFrame({"listing_id": 3, "date": dates, "blocked": False}),
    ], ignore_index=True)


# Reviews per month in the window, Sep 2025 ... Aug 2026, chosen by hand.
REVIEW_COUNTS = [2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 4]
SNAPSHOT = "2026-09-22"


@pytest.fixture
def reviews():
    months = pd.period_range("2025-09", "2026-08", freq="M")
    dates = [m.to_timestamp() + pd.Timedelta(days=9)
             for m, n in zip(months, REVIEW_COUNTS) for _ in range(n)]
    # Just outside the window on both sides: must be ignored. The 2025-08-31 review also
    # makes listing 1 "established" (reviewed before the window started).
    dates += [pd.Timestamp("2025-08-31"), pd.Timestamp("2026-09-01"), pd.Timestamp("2026-09-20")]
    established = pd.DataFrame({"listing_id": 1, "date": pd.to_datetime(dates)})
    # Listing 2 is new supply: first reviewed inside the window, so it is left out of seasonality.
    new = pd.DataFrame({"listing_id": 2, "date": pd.to_datetime(["2026-07-05"] * 5)})
    return pd.concat([established, new], ignore_index=True)


@pytest.fixture
def listings():
    return pd.DataFrame({
        "listing_id": [1, 2, 3],
        "price_usd": [100.0, 200.0, 300.0],
        "bedroom_bin": ["Studio/1", "3", "3"],
        "calculated_host_listings_count": [1, 5, 10],
        "estimated_occupancy_l365d": [73.0, 146.0, 0.0],
        "is_vacation_home_lens": [False, True, True],
    })


# Month-of-year blocked shares, worked out by hand:
#   L2 blocks Sep 23-30 (8 nights), all of Oct (31), Nov 1-6 (6). Its September also
#   includes Sep 1-22 2027 (unblocked): 8 of 30 nights.
EXPECTED_MONTHS = {m: 1 / 3 for m in range(1, 13)}
EXPECTED_MONTHS[9] = (1 + 8 / 30 + 0) / 3
EXPECTED_MONTHS[10] = (1 + 1 + 0) / 3
EXPECTED_MONTHS[11] = (1 + 6 / 30 + 0) / 3


def test_listing_occupancy_first_90_nights(calendar):
    occ = analyze.listing_occupancy(calendar, 90)
    assert occ.to_dict() == {1: 1.0, 2: 0.5, 3: 0.0}


def test_occupancy_window_starts_at_each_listings_own_first_date(calendar):
    later = calendar[calendar["listing_id"] == 2].copy()
    later["listing_id"] = 4
    later["date"] = later["date"] + pd.Timedelta(days=3)  # scraped 3 days later
    occ = analyze.listing_occupancy(pd.concat([calendar, later]), 90)
    assert occ[4] == 0.5


def test_monthly_blocked_share(calendar):
    monthly = analyze.monthly_blocked_share(calendar).set_index("month")
    for month, expected in EXPECTED_MONTHS.items():
        assert monthly.loc[month, "blocked_share"] == pytest.approx(expected)
    assert monthly.loc[1, "month_label"] == "Jan" and (monthly["n_listings"] == 3).all()


def test_coefficient_of_variation():
    assert analyze.coefficient_of_variation([1, 1, 1]) == 0.0
    assert analyze.coefficient_of_variation([1, 3]) == pytest.approx(0.5)  # std 1 / mean 2
    assert np.isnan(analyze.coefficient_of_variation([0, 0]))


def test_established_reviews_drop_new_listings(reviews):
    assert analyze.seasonality_window_start(SNAPSHOT) == pd.Timestamp("2025-09-01")
    got = analyze.established_reviews(reviews, SNAPSHOT)
    assert set(got["listing_id"]) == {1}


def test_review_seasonality_window_and_shares(reviews):
    got = analyze.review_seasonality(reviews[reviews["listing_id"] == 1], SNAPSHOT)
    assert got["year_month"].tolist()[0] == "2025-09" and got["year_month"].tolist()[-1] == "2026-08"
    assert got["month_label"].tolist()[0] == "Sep 2025"
    assert got["reviews"].tolist() == REVIEW_COUNTS          # out-of-window reviews ignored
    assert got["share_of_year"].sum() == pytest.approx(1.0)
    assert got["share_of_year"].iloc[-1] == pytest.approx(4 / 16)


def test_review_seasonality_empty_month_is_zero(reviews):
    got = analyze.review_seasonality(reviews[(reviews["date"].dt.month != 3)
                                             & (reviews["listing_id"] == 1)], SNAPSHOT)
    assert got.loc[got["year_month"] == "2026-03", "reviews"].item() == 0


def test_calendar_diagnostics():
    dates = pd.date_range("2026-09-23", periods=365, freq="D")
    tail = np.zeros(365, dtype=bool)
    tail[-100:] = True                      # booking window: last 100 nights blocked
    cal = pd.concat([pd.DataFrame({"listing_id": 1, "date": dates, "blocked": tail}),
                     pd.DataFrame({"listing_id": 2, "date": dates, "blocked": False})])
    got = analyze.calendar_diagnostics(cal, 90)
    assert got["share_listings_blocked_to_end_for_90_plus_nights"] == 0.5
    assert got["blocked_share_by_nights_ahead"]["0-29"] == 0.0
    # Nights 270-364 (95 per listing) are all blocked for listing 1 only.
    assert got["blocked_share_by_nights_ahead"]["270+"] == 0.5
    assert set(got["blocked_share_by_month"]) == set(analyze.MONTH_LABELS)


def test_market_metrics(listings, calendar, reviews, settings):
    got = analyze.market_metrics(listings, calendar, reviews, SNAPSHOT, settings)
    counts = np.array(REVIEW_COUNTS, dtype=float)
    assert got["n_listings"] == 3
    assert got["occupancy_proxy"] == pytest.approx(0.5)
    assert got["occupancy_review_based"] == pytest.approx((0.2 + 0.4 + 0.0) / 3)
    assert got["adr_usd"] == 200.0
    assert got["revenue_per_listing_usd"] == pytest.approx(200 * 0.2 * 365)           # 14,600
    assert got["revenue_per_listing_usd_calendar"] == pytest.approx(200 * 0.5 * 365)  # 36,500
    # 12 counts, mean 16/12; population std by hand = sqrt(mean(x^2) - mean^2)
    mean = 16 / 12
    std = np.sqrt((4 + 10 * 1 + 16) / 12 - mean ** 2)
    assert got["seasonality_index"] == pytest.approx(std / mean)
    assert got["seasonality_index"] == pytest.approx(counts.std() / counts.mean())
    assert got["reviews_in_seasonality_window"] == 16   # listing 2's 5 new-supply reviews excluded
    assert got["seasonality_listings"] == 1
    assert got["pro_host_share"] == pytest.approx(2 / 3)


def test_review_occupancy_skipped_when_column_empty(listings, calendar, reviews, settings):
    listings["estimated_occupancy_l365d"] = np.nan
    got = analyze.market_metrics(listings, calendar, reviews, SNAPSHOT, settings)
    assert np.isnan(got["occupancy_review_based"])


def test_adr_by_bedrooms(listings, settings):
    got = analyze.adr_by_bedrooms(listings, settings["metrics"]["bedroom_bins"])
    assert got["bedroom_bin"].tolist() == ["Studio/1", "2", "3", "4+"]
    assert got["n_listings"].tolist() == [1, 0, 2, 0]
    assert got.loc[0, "adr_usd"] == 100.0 and got.loc[2, "adr_usd"] == 250.0
    assert got["adr_usd"].isna().tolist() == [False, True, False, True]


# ---------- similarity ----------

@pytest.fixture
def three_markets():
    # Hand-worked z-scores (population std):
    #   x: 0, 1, 2      -> z = -1.2247, 0, 1.2247
    #   y: 10, 10, 40   -> z = -0.7071, -0.7071, 1.4142
    # Squared gaps to A: B = 1.5 + 0 ; C = 6 + 4.5. With 2 equal weights:
    #   d_B = sqrt(1.5 / 2) = 0.8660, d_C = sqrt(10.5 / 2) = 2.2913
    #   score_B = 100 * (1 - d_B / d_C) = 100 * (1 - sqrt(1/7)) = 62.20
    return pd.DataFrame({"occupancy_review_based": [0, 1, 2], "adr_usd": [10, 10, 40]},
                        index=["A", "B", "C"])


def test_similarity_hand_computed(three_markets):
    w = {"occupancy_review_based": 1, "adr_usd": 1}
    got = analyze.similarity(three_markets, "A", w)
    assert got.loc["A", "similarity_score"] == 100
    assert got.loc["A", "distance"] == 0
    assert got.loc["B", "distance"] == pytest.approx(np.sqrt(0.75))
    assert got.loc["C", "distance"] == pytest.approx(np.sqrt(5.25))
    assert got.loc["B", "similarity_score"] == pytest.approx(100 * (1 - np.sqrt(1 / 7)))
    assert got.loc["C", "similarity_score"] == 0
    assert got.loc["C", "z_gap_occupancy_review_based"] == pytest.approx(2 * np.sqrt(1.5))
    assert got.index.tolist() == ["A", "B", "C"]


def test_similarity_weights_and_constant_metric(three_markets):
    # Weight 0 removes a metric; a metric with no spread contributes nothing.
    only_x = analyze.similarity(three_markets, "A", {"occupancy_review_based": 1, "adr_usd": 0})
    assert only_x.loc["B", "distance"] == pytest.approx(np.sqrt(1.5))
    flat = three_markets.assign(adr_usd=5)
    got = analyze.similarity(flat, "A", {"occupancy_review_based": 1, "adr_usd": 1})
    assert got.loc["B", "distance"] == pytest.approx(np.sqrt(1.5 / 2))


def test_leave_one_out(three_markets):
    w = {"occupancy_review_based": 1, "adr_usd": 1}
    four = pd.concat([three_markets, pd.DataFrame({"occupancy_review_based": [5], "adr_usd": [90]},
                                                  index=["D"])])
    loo = analyze.leave_one_out(four, "A", w).set_index("dropped")
    assert set(loo.index) == {"B", "C", "D"}
    assert loo.loc["D", "ranking"] == "B > C"


def test_sanity_flags(settings):
    m = pd.DataFrame({"occupancy_proxy": [0.5, 0.97, 0.6], "occupancy_review_based": [0.4, 0.5, 0.2],
                      "adr_usd": [200, 2000, 150]}, index=["ok", "bad", "gap"])
    flags = analyze.sanity_flags(m, settings["sanity"])
    assert not any(f.startswith("ok:") for f in flags)
    assert any("bad: occupancy_proxy 97.0%" in f for f in flags)
    assert any("bad: adr_usd $2000" in f for f in flags)
    assert any("gap: calendar proxy and review-based occupancy differ by +40 points" in f
               for f in flags)
