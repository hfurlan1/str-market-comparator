# Can the Orlando Vacation-Home Model Travel?

A repeatable pipeline and static dashboard that compares a Florida short-term-rental
market (Broward County) with other tourist markets (Clark County NV, Hawaii, Mallorca,
Rio de Janeiro) on occupancy, nightly rates, revenue per listing, seasonality and the
share of professionally managed supply, using public [Inside Airbnb](https://insideairbnb.com)
snapshots (CC BY 4.0).

> Status: Milestone 4 (full pipeline + dashboard). Deployment to GitHub Pages comes next. The full brief is in `PROJECT_PROMPT.md`.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Get the data

Raw files are not committed. Each market needs `listings.csv.gz`, `calendar.csv.gz` and
`reviews.csv.gz` in `data/raw/<slug>/`; the URLs are in `config/markets.yaml`.

`python -m pipeline ingest` downloads any file that is missing. If downloads are blocked
where you run it, it stops and prints the URL and the exact path to save each file to.
To fetch everything from a Mac or Linux terminal:

```bash
cd data/raw
B=https://data.insideairbnb.com
get() { mkdir -p "$1"; for f in listings calendar reviews; do curl -fL --progress-bar -o "$1/$f.csv.gz" "$B/$2/data/$f.csv.gz" || echo "FAILED: $1 $f"; done; }
get broward-county  united-states/fl/broward-county/2026-09-22
get clark-county    united-states/nv/clark-county-nv/2026-09-20
get hawaii          united-states/hi/hawaii/2026-09-17
get mallorca        spain/islas-baleares/mallorca/2026-09-19
get rio-de-janeiro  brazil/rj/rio-de-janeiro/2026-09-22
```

Ingest checks that each file is a valid gzipped CSV with the columns later stages need,
then writes `data/raw/<slug>/manifest.json` (URL, snapshot date, how the file was obtained,
size, SHA-256, row count). Reruns reuse the manifest when files are unchanged.

## What clean does

`python -m pipeline clean` keeps entire-home listings that have a valid price, at least one
review in the last 12 months, some open nights and a minimum stay under 30 nights, then
trims prices outside the market's 1st–99th percentile. Prices are converted to USD with
fixed ECB rates (`config/settings.yaml`, each with its date and source); the original
currency is kept. Every step's row counts and drop reason go to `data/processed/run_log.json`.
Outputs: `data/interim/<slug>_listings.parquet` and `<slug>_calendar.parquet`.

## What analyze computes

`python -m pipeline analyze` writes `data/processed/metrics.csv`, `metrics_by_month.csv`,
`adr_by_bedrooms.csv`, `similarity.csv` and `similarity_leave_one_out.csv`, and prints a
sanity table. Headline occupancy is Inside Airbnb's review-based estimate; the calendar's
blocked-night share is kept as an upper bound only, because blocked nights include owner
closures and booking-window limits. Seasonality comes from monthly review counts.
Definitions are in `pipeline/analyze.py` and `PROJECT_PROMPT.md` §6 and §13.

## The dashboard

`python -m pipeline publish` writes five small JSON files to `site/data/` (markets, seasonality,
price by bedrooms, similarity and a meta file with filters, FX rates and row counts). The site in
`site/` is plain HTML, CSS and JavaScript with Chart.js 4.4.9 from jsDelivr, pinned with a
subresource-integrity hash. Every market name, number and sentence on the page is read from those
JSON files. Preview it with `make serve`; opening `index.html` directly will not load the data.

## Run

```bash
make all       # python -m pipeline run: ingest -> clean -> analyze -> publish
make ingest    # one stage at a time: ingest | clean-data | analyze | publish
make test      # pytest
make serve     # preview the site at http://localhost:8000
```

Options: `--markets SLUG ...` to run a subset, `--force` to re-download.

## Adding a market

Add one entry to `config/markets.yaml` (slug, display name, role, currency, snapshot
date and the two file URLs) and rerun. There is no market-specific code.
