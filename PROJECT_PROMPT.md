# Build Brief: Vacation-Rental Market Comparator

> Paste this whole file into your coding agent (Codex / Claude Code) at the start of the project, or save it in the repo as `PROJECT_PROMPT.md` and tell the agent to read it first.

---

## 1. Your role

You are my engineering partner on a class final project for **AI Agent Programming** (New College of Florida). I'm an economics student with a CS minor. The project also feeds into my economics capstone, so **the numbers must be correct, traceable, and honestly labeled**. Correctness and clarity come before features.

Work in **milestones** (section 9). At the end of each one, stop and give me a short summary: what you built, what you checked, anything surprising in the data, and what's next. Don't start the next milestone until I say go.

## 2. The project in one paragraph

My capstone asks why vacation-home resort communities (e.g. Villatel Orlando, a gated short-term-rental resort) work so well in Florida, and whether the model can be replicated in other tourist markets. This project builds a **repeatable data pipeline + a clean public dashboard**. They compare a Florida baseline against other tourist markets using free public short-term-rental data, then rank which markets look most like Florida.

**Research question:** *Using public short-term-rental data, how does a Florida vacation-home market compare with other tourist markets on occupancy, nightly rates, revenue per listing, seasonality and the share of professionally managed supply? And which markets look most like Florida?*

## 3. Hard constraints

- **Data source:** Inside Airbnb public snapshots only (`listings.csv.gz`, `calendar.csv.gz`, optionally `reviews.csv.gz` and `neighbourhoods.geojson`). No scraping of Airbnb or any booking site, no paid data (AirDNA etc.), no API keys.
- **Language:** Python 3.11+, with `pandas`, `pyyaml` and `pytest`. Keep dependencies minimal and pinned in `requirements.txt`.
- **One command rebuilds everything:** `python -m pipeline run` (or `make all`) goes from download → cleaned data → metrics → site data.
- **Site:** static HTML/CSS/JS in `site/`, deployed on **GitHub Pages**. There's no backend. The site reads pre-computed JSON.
- **Raw data is never committed.** `data/raw/` and `data/interim/` go in `.gitignore`. Only the small processed outputs the site needs get committed.
- **Git hygiene:** small, focused commits with clear messages. **Do not add any AI attribution anywhere**: no co-author trailers, no "Generated with…" lines, no AI mentions in commits, PRs, or comments.

## 4. Markets

Put markets in `config/markets.yaml`, not in code. Each entry has: `slug`, `display_name`, `role` (`baseline` | `case_study` | `us_comparison` | `international`), `currency`, `snapshot_url_listings`, `snapshot_url_calendar`, `snapshot_date`.

| Market | Role | Why |
|---|---|---|
| Broward County, FL | **baseline** | Florida market with Inside Airbnb coverage |
| ~~Orlando / Kissimmee, FL~~ | — | **Not covered by Inside Airbnb (checked 2026-11-29).** Excluded from the data; the site says so and explains Broward is a stand-in (see §11) |
| Hawaii | us_comparison | Mature resort market, strict STR rules |
| Clark County, NV | us_comparison | Entertainment-driven demand, similar to Orlando |
| Mallorca, Spain | international | Vacation-home island, seasonal European demand |
| Rio de Janeiro, Brazil | international | Major Brazilian tourist market |

**Before writing pipeline code (Milestone 0):** check the Inside Airbnb "Get the Data" page (insideairbnb.com/get-the-data). For each market, confirm it exists and record the exact file URLs and snapshot date. If I can't reach a URL from your environment, tell me and I'll download the files manually into `data/raw/<slug>/`. **The pipeline must also work from manually placed files.**

## 5. Repo structure

```
str-market-comparator/
├── README.md                 # what it is, how to run, method summary, limits
├── PROJECT_PROMPT.md         # this file
├── requirements.txt
├── Makefile                  # make all / make test / make serve
├── config/
│   ├── markets.yaml
│   └── settings.yaml         # filters, thresholds, FX rates (with date + source)
├── pipeline/
│   ├── __main__.py           # CLI: run | ingest | clean | analyze | publish
│   ├── ingest.py
│   ├── clean.py
│   ├── analyze.py
│   └── publish.py
├── tests/
│   ├── fixtures/             # tiny hand-made CSVs (10–20 rows) with known answers
│   └── test_*.py
├── data/
│   ├── raw/                  # gitignored
│   ├── interim/              # gitignored (parquet or csv)
│   └── processed/            # committed: metrics.csv, metrics_by_month.csv
└── site/
    ├── index.html
    ├── styles.css
    ├── app.js
    └── data/                 # committed JSON produced by publish.py
```

## 6. Pipeline stages: input → output → check

Every stage logs row counts in and out, plus the reason for any rows dropped, to `data/processed/run_log.json`. The dashboard's method section uses this log.

### Stage 1: Ingest
- **In:** `markets.yaml`. **Out:** `data/raw/<slug>/listings.csv.gz`, `calendar.csv.gz`, plus `manifest.json` (URL, snapshot date, download time, file size, row count).
- Skip the download if the file is already there (use `--force` to re-download).
- **Check:** every market has both files; row counts are non-zero; the snapshot date is recorded.

### Stage 2: Clean
- **First, inspect the real columns** of one market's files and print them for me. Don't assume a schema; Inside Airbnb columns change between snapshots. Write the column mapping explicitly in `clean.py`.
- Parse `price` strings like `"$1,234.00"` to floats. Calendar `price` may be empty in recent snapshots. If so, take ADR from listings, not the calendar, and say so in the log.
- **Vacation-home filter** (thresholds live in `settings.yaml`):
  - `room_type == "Entire home/apt"`
  - has a valid price
  - active: `number_of_reviews_ltm >= 1` **and** `availability_365 > 0` (booked at least once in the last 12 months and not fully blocked; both thresholds in `settings.yaml`; the run log also records counts under the original OR rule)
  - trim price outliers below the 1st percentile and above the 99th percentile, **per market**
- Convert prices to **USD** with fixed FX rates from `settings.yaml` (each with a date and source). Keep the original currency column too.
- **Out:** `data/interim/<slug>_listings.parquet`, `<slug>_calendar.parquet`.
- **Check:** unit tests on the fixtures cover price parsing, filtering and FX conversion.

### Stage 3: Analyze
Compute per market, and per market × month where relevant:

| Metric | Definition |
|---|---|
| `n_listings` | Listings after filters |
| `occupancy_proxy` | **Blocked-night share**: share of the next 90 calendar nights marked unavailable (`available == "f"`), averaged across listings. Upper bound on occupancy: owner blocks count as "occupied" |
| `occupancy_review_based` | Inside Airbnb's `estimated_occupancy_l365d / 365` if that column exists (otherwise skip and log why). Shown **next to** the proxy everywhere, not hidden as a footnote; a large gap between the two is flagged per market |
| `adr_usd` | Median nightly price (USD), also split by bedrooms: 1, 2, 3, 4+ |
| `revenue_per_listing_usd` | `adr_usd × occupancy_review_based × 365` (annualized). `revenue_per_listing_usd_calendar` uses `occupancy_proxy` instead and is an upper bound (see §13) |
| `seasonality_index` | Coefficient of variation of monthly **review counts** over the 12 full months before the snapshot month, for listings already reviewed before that window (see §13) |
| `pro_host_share` | Share of listings whose host has `calculated_host_listings_count >= 5` |
| `similarity_score` | z-score each core metric across markets, take the Euclidean distance to the baseline, and rescale to 0–100 (100 = identical to Florida). Weights live in `settings.yaml`, equal by default. Also publish each market's per-metric z-gap to the baseline, and a leave-one-out check (re-rank with each non-baseline market removed) so the ranking's stability is visible |

- **Out:** `data/processed/metrics.csv`, `metrics_by_month.csv`, `adr_by_bedrooms.csv`.
- **Check:** fixtures give hand-computed expected values for every metric; the baseline's similarity score is 100. Also run a sanity check: print each market's ADR and occupancy next to each other, flag any value outside plausible ranges (e.g. occupancy outside 5%–95%), and show me before moving on.

### Stage 4: Publish
- Write `site/data/markets.json` (one object per market with all metrics, role, snapshot date and currency note), `site/data/seasonality.json`, `site/data/adr_by_bedrooms.json` and `site/data/meta.json` (build date, filter settings, FX rates, row-count log).
- **Check:** the JSON validates against a small schema in a test; the site loads with no console errors.

## 7. Dashboard: useful and visually appealing, not extravagant

One scrolling page with editorial "data journalism" feel, like a short report you'd see in The Economist or FT, not a busy admin panel.

**Sections, top to bottom:**
1. **Header:** title *"Can the Orlando Vacation-Home Model Travel?"*, a one-line subtitle, data snapshot dates, and a "Method" link.
2. **The answer first:** a ranked horizontal bar chart of `similarity_score`, with the baseline highlighted, a short "what drives the gap" breakdown (per-metric z-gaps), a note that the score is relative to only five markets, plus one sentence of takeaway generated from the data (e.g. "Clark County looks most like Florida; Rio looks least like it").
3. **Market cards:** one card per market showing ADR, occupancy, revenue per listing and pro-host share. Each number shows its gap from Florida (▲/▼ %).
4. **Compare a metric:** a dropdown to pick a metric, which updates one bar chart across markets.
5. **Seasonality:** a line chart of each month's share of the year's reviews (a proxy for stays), one line per market. Florida is bold and the others are muted, with highlight on hover.
6. **Price by size:** ADR by bedroom count as grouped bars or a dot plot.
7. **Method & limits:** plain-language definitions of each metric, the filters, the FX rates and their date, and row counts from the run log. State clearly that occupancy is a **proxy** (blocked nights ≠ booked nights), that seasonality uses forward calendar blocks, that the data is a snapshot, and that Orlando/Kissimmee is not covered by Inside Airbnb so Broward stands in as the Florida baseline.
8. **Footer:** data credit to Inside Airbnb (CC BY 4.0), link to the repo, and my name.

**Design rules:**
- **Palette:** navy `#1F3A5F`, teal `#2A8C82` (the Florida/baseline highlight), warm sand background `#F7F3EC`, ink `#22262B`, muted gray `#5F6670`. Other markets use one calm categorical palette. Never use rainbow colors.
- **Type:** one clean sans (e.g. Inter via Google Fonts) for UI, with tabular numerals for figures.
- Generous whitespace and a max content width of ~1100px. Fully responsive, with no horizontal scroll on a phone.
- **Charts:** use **Chart.js** or **Observable Plot** from a CDN, pinned to an exact version. No build step, no React. Label axes with units ($, %). Tooltips show exact values. Use no 3D, no pie charts, no gradients on data.
- Accessible: sufficient contrast, chart colors that aren't the only carrier of meaning, alt text or a summary sentence for each chart.
- Format numbers sensibly: `$215`, `63%`, `$49.3k`.

## 8. Quality bar

- `pytest` passes; every metric has a fixture test with a known answer.
- No hard-coded market logic. Adding a market means adding one YAML entry and rerunning.
- Functions are small and documented; no notebook-only logic.
- The README covers setup (`python -m venv`, `pip install -r requirements.txt`), `make all`, `make serve` (local preview with `python -m http.server` in `site/`) and GitHub Pages deployment (serve from `/site` via a GitHub Actions workflow, or by copying to `/docs`; pick one and document it).
- If something in this brief turns out to be wrong for the real data (a missing column, a market not covered), **tell me and propose a fix** instead of silently working around it.

## 9. Milestones (stop after each)

| # | Milestone | Done when |
|---|---|---|
| 0 | **Data check:** confirm markets and URLs, inspect columns of one market | I approve the final market list and column mapping |
| 1 | **Repo skeleton + Ingest:** structure, config, CLI, download/manifest | `python -m pipeline ingest` works for all markets |
| 2 | **Clean + tests** | Fixture tests pass; row-count log looks sane |
| 3 | **Analyze + sanity table** | Metrics CSVs exist; I've reviewed the sanity table |
| 4 | **Publish + dashboard** | Site runs locally with real data and looks polished on desktop and mobile |
| 5 | **Deploy + README + polish** | Live on GitHub Pages; README complete; `make all` works from a fresh clone |

## 10. What to do first

Start **Milestone 0** now:
1. List the markets above with the exact Inside Airbnb file URLs and snapshot dates you found, or tell me which ones you couldn't confirm.
2. Download (or ask me to place) one market's `listings.csv.gz` and `calendar.csv.gz`. Print the column names and 3 sample rows of the columns relevant to section 6.
3. Flag anything in the brief that the real data contradicts.

Then stop and wait for my go-ahead.

## 11. Milestone 0 decisions (approved 2026-11-29)

**Confirmed markets** (slugs, URLs and snapshot dates are in `config/markets.yaml`): Broward County (baseline, 2026-09-22), Clark County NV (2026-09-20), Hawaii (2026-09-17), Mallorca (2026-09-19), Rio de Janeiro (2026-09-22). Orlando/Kissimmee has no Inside Airbnb coverage. The `case_study` role stays in the schema for future use; no market uses it now.

**Downloads are manual.** Neither the build environment nor the shell on my Mac can reach data.insideairbnb.com. I download files in a browser into `data/raw/<slug>/`. Ingest must treat manually placed files as the normal path: it checks they exist, records size/row count/snapshot date in `manifest.json`, and only tries a download when a file is missing (failing with a clear message that names the URL and target folder).

**Fixes to the brief:**
1. *Baseline fit.* Broward is mostly a beach-condo market, not a gated vacation-home resort market. Primary baseline stays all Broward entire-home listings. Analyze also computes a **Broward vacation-home lens** (house-type `property_type` values and 3+ bedrooms; exact values chosen once real `property_type` values are seen) and reports the similarity ranking under both baselines as a sensitivity check.
2. *Active filter.* Changed from OR to AND (§6). The OR rule kept almost every listing because nearly all have `availability_365 > 0`.
3. *Occupancy.* The calendar proxy is renamed "blocked-night share" in the UI and shown next to the review-based estimate. Revenue is reported as a range using both.
4. *Similarity.* Per-metric z-gaps and a leave-one-out stability check are published with the score.
5. *Schema checks (done on real files, 2026-11-29).* All five markets have the same 90 listing columns and 5 calendar columns.
   - **Calendar has no `price` column at all** (columns: `listing_id, date, available, minimum_nights, maximum_nights`). ADR comes from listings `price`. Calendar dates cover 366 days from the day after the snapshot.
   - **Listing `price` is a single quote, not a yearly average.** It always equals `price_quote_price_per_night`, which is a quote for one short stay right after the scrape (late September). So ADR describes September prices, not the full year, and price seasonality can't be measured. The site must say so.
   - **The `$` sign in `price` is misleading.** `price_quote_raw` JSON shows the real currency: USD for Broward, Clark and Hawaii, EUR for Mallorca, BRL for Rio. This matches `markets.yaml`. Clean checks this per listing and logs any mismatch.
   - `estimated_occupancy_l365d` exists and is filled in for every row; it counts **nights**, so `occupancy_review_based = estimated_occupancy_l365d / 365`.
   - `bedrooms` is filled in (21 of 17,630 Broward rows blank). `0` means studio, so the bedroom bins are **studio/1, 2, 3, 4+**; blanks are dropped from that breakdown only.
   - Listings with no price (1,243 in Broward) are unbookable and get dropped by the valid-price filter.
   - **Approved:** exclude listings with `minimum_nights >= 30` (monthly rentals, not vacation stays). This matches Florida's legal definition of a transient rental (stays under 30 days). Clark County has 11% of active listings like this; the other markets have 0–4%. Threshold goes in `settings.yaml`; the run log records how many listings each market loses to it.
   - **Approved:** bedroom bins studio/1, 2, 3, 4+.

**Column mapping (listings → pipeline):** `id`→listing_id · `room_type` · `property_type` · `bedrooms` · `price` (strip symbol and commas → float, local currency) · `price_quote_raw.quote.currency` (currency check) · `availability_365` · `number_of_reviews_ltm` · `minimum_nights` · `calculated_host_listings_count` · `estimated_occupancy_l365d` · `last_scraped`. **Calendar:** `listing_id` · `date` · `available` (`t`/`f`).

## 12. Milestone 2 decisions (2026-11-29)

- **FX rates** are ECB euro reference rates (14:10 CET) as republished by Banca d'Italia, taken from the ECB business day on or just before each snapshot: EUR 2026-09-18 (USD 1.1460 per EUR → 0.872600 EUR per USD); BRL 2026-09-22 (BRL 5.8726 and USD 1.1463 per EUR → 5.123092 BRL per USD). `settings.yaml` stores the published quotes and the code derives the USD rate, so every number traces back to a source page.
- **Interim files are parquet**, which adds `pyarrow` as a dependency. The largest calendar has 17.6M rows, and CSV round-trips would be slow.
- **Vacation-home lens property types:** Entire home, villa, townhouse, vacation home, cottage, bungalow, with 3+ bedrooms. That's 2,801 Broward listings.
- **Studio/1 grouping kept.** Studios are cheaper than 1-bedroom listings in Broward ($143 vs $174 median) and Hawaii ($241 vs $316) but more expensive in Clark County ($194 vs $170). 1-bedroom listings outnumber studios 3–10× everywhere, so the combined median sits close to the 1-bedroom figure.
- **Calendar checks on every run:** values other than t/f, unparseable dates and duplicate listing-date rows are all dropped and counted. On the 2026-09 data each count is zero. Each listing's calendar starts on its own scrape day, so analyze measures the 90-night window from each listing's first calendar date.

## 13. Milestone 3 decisions (2026-12-01)

The first analyze run showed that the forward calendar records host settings, not just bookings:
- **Booking windows:** in 60% of Rio, 44% of Clark County and 27% of Broward listings, every night is blocked from some date to the end of the calendar, for 90+ nights.
- **Seasonal closures:** Mallorca's blocked share peaks in winter, the opposite of its demand.
- **Lead time:** nights 0–29 days ahead are the most blocked in every market.

As a result, the calendar made Mallorca look like the *least* seasonal market, and its calendar occupancy (54.6%) was 3× the review-based estimate (17.4%). Changes, approved 2026-12-01:

1. **Headline occupancy = `occupancy_review_based`** (Inside Airbnb's model of the past 12 months, capped at 255 nights = 70%, and assuming the same review rate in every market). It drives revenue and the similarity score. The calendar's 90-night blocked share stays in the outputs as `occupancy_proxy`, labeled as an upper bound.
2. **Seasonality from reviews.** `reviews.csv.gz` is now a required input (only `listing_id` and `date` are read; reviewer names and comments never enter the pipeline). The index is the coefficient of variation of monthly review counts over the 12 full months before the snapshot month. It only counts listings that already had a review before that window: 14–40% of kept listings were new during the window, and their reviews would make supply growth look like seasonality.
3. **The calendar diagnostics** (blocked share by nights ahead, booking-window share, blocked share by month) are written to `run_log.json` for the method section and are not used as metrics.
4. **Robustness:** Clark County ranks first under both baselines and in every leave-one-out run. The order below it (Hawaii, Mallorca, Rio) changes when a market is removed, so the site should present only the top of the ranking as a finding.

## 14. Milestone 4 decisions (2026-12-01)

- **Colors:** five categorical hues that include the fixed teal fail the colorblind checks in every combination tried (validated with an OKLab ΔE script). So market identity is never carried by color: bar charts name markets on the axis (Florida teal, others navy, ΔE 25 between them), seasonality lines are labeled at their ends (Florida bold teal, others muted gray, navy on hover), and bedroom groups use a validated four-step navy ramp.
- **Extra output:** `site/data/similarity.json` (both baselines, per-metric z-gaps, leave-one-out runs and which ends of the ranking are robust). The headline sentence only names a market as most or least similar if every robustness check agrees.
- **Card gaps:** shown in percent for dollar values and in percentage points for shares. Arrows are neutral gray, because higher is not better or worse by default.
- **Accessibility:** every chart has a generated text description and a data table. If Chart.js fails to load, the page says so and still shows the takeaway, the cards, the tables and the method.
- **Checked** in headless Chrome at 1280 px and 390 px: no console errors, no horizontal scroll on a phone, every dropdown metric renders, hover highlighting works, and the chart-library fallback works.
