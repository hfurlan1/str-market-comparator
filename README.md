# Can the Orlando Vacation-Home Model Travel?

A repeatable data pipeline and a static dashboard that compare a Florida short-term-rental
market with four other tourist markets, using free public data from
[Inside Airbnb](https://insideairbnb.com).

**Live site:** https://hfurlan1.github.io/str-market-comparator/

> **Research question.** Using public short-term-rental data, how does a Florida vacation-home
> market compare with other tourist markets on occupancy, nightly rates, revenue per listing,
> seasonality and the share of professionally managed supply? And which markets look most like
> Florida?

**Finding (September 2026 snapshots).** Clark County, NV looks most like Florida's Broward County:
it ranks first against all Broward entire-home listings, against Broward's 3+ bedroom houses only,
and in every leave-one-out run. The order of Hawaii, Mallorca and Rio de Janeiro below it changes
depending on which markets are compared, so it is reported as tentative.

| Market | Role | Listings | Nightly price | Occupancy | Revenue / listing | Seasonality | Pro hosts | Similarity |
|---|---|---|---|---|---|---|---|---|
| Broward County, FL | baseline | 9,909 | $248 | 25.4% | $22.9k | 0.19 | 55% | 100 |
| Clark County, NV | US comparison | 6,984 | $260 | 29.5% | $27.9k | 0.14 | 53% | 62 |
| Hawaii | US comparison | 19,676 | $374 | 22.3% | $30.5k | 0.06 | 63% | 39 |
| Mallorca, Spain | international | 6,864 | $374 | 17.4% | $23.8k | 0.59 | 56% | 3 |
| Rio de Janeiro, Brazil | international | 26,977 | $88 | 24.7% | $8.0k | 0.14 | 34% | 0 |

Orlando/Kissimmee, home of the resort-style vacation-home communities that motivated the
question, is not covered by Inside Airbnb, so Broward County stands in as the Florida baseline.

---

## Quick start

Requires Python 3.11+ and `make`.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 1. Get the data

Raw files are not committed (about 800 MB). Each market needs three files from Inside Airbnb in
`data/raw/<slug>/`: `listings.csv.gz`, `calendar.csv.gz` and `reviews.csv.gz`. The exact URLs are in
`config/markets.yaml`. From the project folder, on macOS or Linux:

```bash
cd data/raw
B=https://data.insideairbnb.com
get() { mkdir -p "$1"; for f in listings calendar reviews; do curl -fL --progress-bar -o "$1/$f.csv.gz" "$B/$2/data/$f.csv.gz" || echo "FAILED: $1 $f"; done; }
get broward-county  united-states/fl/broward-county/2026-09-22
get clark-county    united-states/nv/clark-county-nv/2026-09-20
get hawaii          united-states/hi/hawaii/2026-09-17
get mallorca        spain/islas-baleares/mallorca/2026-09-19
get rio-de-janeiro  brazil/rj/rio-de-janeiro/2026-09-22
cd ../..
```

Inside Airbnb only keeps about a year of snapshots online. If a link stops working, pick the
current snapshot on [Get the Data](https://insideairbnb.com/get-the-data/) and update the date
and URLs in `config/markets.yaml`.

`python -m pipeline ingest` also tries to download any missing file. If downloads are blocked
where you run it, it stops and prints each URL and the exact path to save it to.

### 2. Build, test and preview

```bash
make all      # ingest -> clean -> analyze -> publish   (about 1.5 minutes)
make test     # pytest: 67 tests, no raw data needed
make serve    # preview at http://localhost:8000
```

Opening `site/index.html` directly will not load the data; use `make serve`.
Single stages: `make ingest | clean-data | analyze | publish`, or
`python -m pipeline <stage> [--markets SLUG ...] [--force]`.

---

## How it works

| Stage | Reads | Writes | Checks |
|---|---|---|---|
| **ingest** | `config/markets.yaml`, `data/raw/` | `data/raw/<slug>/manifest.json` (URL, snapshot date, size, SHA-256, row count) | every file present, a valid gzipped CSV with the required columns and at least one row |
| **clean** | raw files | `data/interim/<slug>_{listings,calendar,reviews}.parquet` | rows in/out and the reason for every drop, logged to `data/processed/run_log.json` |
| **analyze** | interim files | `data/processed/metrics.csv`, `metrics_by_month.csv`, `adr_by_bedrooms.csv`, `similarity.csv`, `similarity_leave_one_out.csv` | prints a sanity table and flags values outside plausible ranges |
| **publish** | processed files, run log | `site/data/*.json` | JSON matches a schema; no NaN values |

All thresholds live in `config/settings.yaml`, not in code. The site (`site/`) is plain HTML, CSS
and JavaScript with Chart.js 4.4.9 from jsDelivr, pinned with a subresource-integrity hash. Every
market name, number and sentence on the page is read from `site/data/`.

### Which listings count

- Entire homes/apartments with a valid nightly price.
- Active: at least one review in the last 12 months **and** at least one open night in the coming year.
- Short stays: minimum stay under 30 nights (Florida's definition of a transient rental).
- Prices outside the market's 1st–99th percentile are trimmed.
- Prices are converted to USD at fixed ECB reference rates, each with its date and source in
  `settings.yaml`: 1 USD = 0.8726 EUR (18 Sep 2026) and 5.1231 BRL (22 Sep 2026).

### Metrics

| Metric | Definition |
|---|---|
| Occupancy | Inside Airbnb's review-based estimate of nights booked in the past 12 months ÷ 365, averaged across listings (capped by Inside Airbnb at 255 nights) |
| Occupancy upper bound | Share of the next 90 calendar nights marked unavailable. Shown for reference only (see Limits) |
| Nightly price (ADR) | Median nightly price in USD; also by bedrooms (studio/1, 2, 3, 4+) |
| Revenue per listing | ADR × occupancy × 365 |
| Seasonality index | Coefficient of variation of monthly review counts over the 12 months before the snapshot, for listings already reviewed before that year |
| Professional hosts | Share of listings whose host has 5+ listings |
| Similarity score | Each core metric is z-scored across markets; weighted Euclidean distance to the baseline (equal weights), rescaled so the baseline is 100 and the most distant market 0 |

Checked against hand-computed fixtures in `tests/`. Full reasoning for every choice, including
what changed from the original brief and why, is in `PROJECT_PROMPT.md` §11–§14.

### Limits

- **Occupancy is estimated, never observed.** The review-based model assumes guests review at the
  same rate in every country. The calendar measure overstates occupancy: in 60% of Rio and 44% of
  Clark County listings, every night from some date to the end of the calendar is blocked for 90+
  nights (a host's booking-window setting), and Mallorca's calendar is most blocked in winter
  (seasonal closures).
- **Prices are late-September quotes.** Each listing's price is Inside Airbnb's quote for one short
  stay just after the scrape, not a yearly average.
- **One snapshot per market**, taken in September 2026.
- **The similarity score is relative** to the markets compared; adding or removing one changes it.
  Only the top of the ranking is robust.
- **Broward is a stand-in.** It is mostly condos and apartments, unlike Orlando's gated
  vacation-home resorts; the 3+ bedroom house subset is reported as a check.

---

## Deployment (GitHub Pages)

`.github/workflows/pages.yml` runs on every push to `main`: it installs `requirements.txt`, runs
`pytest`, and if the tests pass, publishes the `site/` folder to GitHub Pages. The site only
needs the JSON already committed in `site/data/`, so CI never downloads raw data.

One-time setup: in the repository, go to **Settings → Pages** and set **Source** to
**GitHub Actions**.

To update the live site with new data: place new raw files, run `make all`, commit the changed
`site/data/` and `data/processed/` files, and push.

## Adding a market

Add one entry to `config/markets.yaml` (slug, display name, role, currency, snapshot date and the
three file URLs), download its files into `data/raw/<slug>/`, add an FX rate to
`config/settings.yaml` if it uses a new currency, and run `make all`. There is no market-specific
code.

## Project structure

```
config/          markets.yaml, settings.yaml (all thresholds, FX rates with sources)
pipeline/        __main__.py (CLI), ingest.py, clean.py, analyze.py, publish.py, config.py, runlog.py
tests/           pytest suites + tiny hand-made fixtures with known answers
data/raw/        Inside Airbnb downloads (gitignored)
data/interim/    cleaned parquet files (gitignored)
data/processed/  committed metrics CSVs + run_log.json
site/            index.html, styles.css, app.js, data/*.json (the published dashboard)
PROJECT_PROMPT.md  the project brief and a log of every decision made along the way
```

## Data and credit

Data from [Inside Airbnb](https://insideairbnb.com/get-the-data/), licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Snapshots: Broward County, FL
(2026-09-22), Clark County, NV (2026-09-20), Hawaii (2026-09-17), Mallorca, Spain (2026-09-19),
Rio de Janeiro, Brazil (2026-09-22). Inside Airbnb is not affiliated with Airbnb. Only the listing
ID and date columns of the reviews files are read; reviewer names and comments never enter the
pipeline.

Built by Henrique Furlan for AI Agent Programming at New College of Florida.
