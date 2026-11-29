# Can the Orlando Vacation-Home Model Travel?

A repeatable pipeline and static dashboard that compares a Florida short-term-rental
market (Broward County) with other tourist markets (Clark County NV, Hawaii, Mallorca,
Rio de Janeiro) on occupancy, nightly rates, revenue per listing, seasonality and the
share of professionally managed supply, using public [Inside Airbnb](https://insideairbnb.com)
snapshots (CC BY 4.0).

> Status: Milestone 2 (ingest + clean). Analyze, publish and the dashboard come next. The full brief is in `PROJECT_PROMPT.md`.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Get the data

Raw files are not committed. Each market needs `listings.csv.gz` and `calendar.csv.gz`
in `data/raw/<slug>/`; the URLs are in `config/markets.yaml`.

`python -m pipeline ingest` downloads any file that is missing. If downloads are blocked
where you run it, it stops and prints the URL and the exact path to save each file to.
To fetch everything from a Mac or Linux terminal:

```bash
cd data/raw
B=https://data.insideairbnb.com
get() { mkdir -p "$1"; for f in listings calendar; do curl -fL --progress-bar -o "$1/$f.csv.gz" "$B/$2/data/$f.csv.gz" || echo "FAILED: $1 $f"; done; }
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
