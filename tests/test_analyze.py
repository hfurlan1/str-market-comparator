"""Analyze: every metric against hand-computed values.

Fixture market: three listings with 365-night calendars starting 2026-09-23.
  L1 blocked every night; L2 blocked the first 45 nights (Sep 23 - Nov 6); L3 never blocked.
  Prices 100 / 200 / 300 USD; host listing counts 1 / 5 / 10;
  estimated_occupancy_l365d 73 / 146 / 0 nights.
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


def test_market_metrics(listings, calendar, settings):
    got = analyze.market_metrics(listings, calendar, settings)
    months = np.array(list(EXPECTED_MONTHS.values()))
    assert got["n_listings"] == 3
    assert got["occupancy_proxy"] == pytest.approx(0.5)
    assert got["occupancy_review_based"] == pytest.approx((0.2 + 0.4 + 0.0) / 3)
    assert got["adr_usd"] == 200.0
    assert got["revenue_per_listing_usd"] == pytest.approx(200 * 0.5 * 365)        # 36,500
    assert got["revenue_per_listing_usd_review"] == pytest.approx(200 * 0.2 * 365)  # 14,600
    assert got["seasonality_index"] == pytest.approx(months.std() / months.mean())
    assert got["pro_host_share"] == pytest.approx(2 / 3)


def test_review_occupancy_skipped_when_column_empty(listings, calendar, settings):
    listings["estimated_occupancy_l365d"] = np.nan
    got = analyze.market_metrics(listings, calendar, settings)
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
    return pd.DataFrame({"occupancy_proxy": [0, 1, 2], "adr_usd": [10, 10, 40]},
                        index=["A", "B", "C"])


def test_similarity_hand_computed(three_markets):
    w = {"occupancy_proxy": 1, "adr_usd": 1}
    got = analyze.similarity(three_markets, "A", w)
    assert got.loc["A", "similarity_score"] == 100
    assert got.loc["A", "distance"] == 0
    assert got.loc["B", "distance"] == pytest.approx(np.sqrt(0.75))
    assert got.loc["C", "distance"] == pytest.approx(np.sqrt(5.25))
    assert got.loc["B", "similarity_score"] == pytest.approx(100 * (1 - np.sqrt(1 / 7)))
    assert got.loc["C", "similarity_score"] == 0
    assert got.loc["C", "z_gap_occupancy_proxy"] == pytest.approx(2 * np.sqrt(1.5))
    assert got.index.tolist() == ["A", "B", "C"]


def test_similarity_weights_and_constant_metric(three_markets):
    # Weight 0 removes a metric; a metric with no spread contributes nothing.
    only_x = analyze.similarity(three_markets, "A", {"occupancy_proxy": 1, "adr_usd": 0})
    assert only_x.loc["B", "distance"] == pytest.approx(np.sqrt(1.5))
    flat = three_markets.assign(adr_usd=5)
    got = analyze.similarity(flat, "A", {"occupancy_proxy": 1, "adr_usd": 1})
    assert got.loc["B", "distance"] == pytest.approx(np.sqrt(1.5 / 2))


def test_leave_one_out(three_markets):
    w = {"occupancy_proxy": 1, "adr_usd": 1}
    four = pd.concat([three_markets, pd.DataFrame({"occupancy_proxy": [5], "adr_usd": [90]},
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
