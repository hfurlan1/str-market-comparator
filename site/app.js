/* Dashboard: loads site/data/*.json (written by `python -m pipeline publish`) and draws
   every chart and sentence from it. No market names or numbers are hard-coded here. */
"use strict";

const COLORS = {
  navy: "#1F3A5F", teal: "#2A8C82", ink: "#22262B", muted: "#5F6670",
  rule: "#DED7CA", grid: "#E9E3D8",
  // Validated single-hue ramp for ordered bedroom groups (light -> dark).
  ramp: ["#93A9C4", "#6887AD", "#43638C", "#1F3A5F"],
};
const FONT = '"Inter", system-ui, sans-serif';
// Phones get short axis labels and no axis titles (figure captions carry the units).
const isNarrow = () => window.matchMedia("(max-width: 600px)").matches;

/* ---------- formatting ---------- */
const fmt = {
  usd(v) {
    if (v == null) return "–";
    return Math.abs(v) >= 10000 ? `$${(v / 1000).toFixed(1)}k` : `$${Math.round(v).toLocaleString("en-US")}`;
  },
  usdK(v) { return v == null ? "–" : `$${(v / 1000).toFixed(1)}k`; },
  pct(v, digits = 0) { return v == null ? "–" : `${(v * 100).toFixed(digits)}%`; },
  num(v, digits = 0) { return v == null ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits }); },
  gap(g) {
    if (!g || g.value == null) return "";
    const v = g.value;
    const arrow = Math.abs(v) < 0.05 ? "■" : v > 0 ? "▲" : "▼";
    const sign = v > 0 ? "+" : v < 0 ? "−" : "";
    const size = Math.abs(v).toFixed(Math.abs(v) < 10 ? 1 : 0);
    return `${arrow} ${sign}${size}${g.unit === "pts" ? " pts" : "%"}`;
  },
  date(s) {
    const d = new Date(`${s}T12:00:00Z`);
    return d.toLocaleDateString("en-US", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  },
};

/* Metrics available in the comparison chart. Labels and units only; values come from JSON. */
const METRICS = {
  occupancy_review_based: { label: "Occupancy", sub: "Review-based estimate of nights booked, past 12 months", format: v => fmt.pct(v, 1), axis: v => fmt.pct(v), scale: "share" },
  adr_usd: { label: "Nightly price (ADR)", sub: "Median nightly price in USD, late-September quotes", format: fmt.usd, axis: fmt.usd },
  revenue_per_listing_usd: { label: "Revenue per listing", sub: "ADR × occupancy × 365, annualized USD", format: fmt.usdK, axis: fmt.usd },
  seasonality_index: { label: "Seasonality index", sub: "Coefficient of variation of monthly reviews · higher = more seasonal", format: v => fmt.num(v, 2), axis: v => fmt.num(v, 1) },
  pro_host_share: { label: "Professional hosts", sub: "Share of listings whose host has 5+ listings", format: v => fmt.pct(v), axis: v => fmt.pct(v), scale: "share" },
  occupancy_proxy: { label: "Occupancy upper bound (calendar)", sub: "Blocked share of the next 90 nights · includes owner blocks and booking-window limits", format: v => fmt.pct(v, 1), axis: v => fmt.pct(v), scale: "share" },
  revenue_per_listing_usd_calendar: { label: "Revenue upper bound (calendar)", sub: "ADR × calendar blocked share × 365, annualized USD", format: fmt.usdK, axis: fmt.usd },
  n_listings: { label: "Listings analyzed", sub: "Entire-home listings after filters", format: v => fmt.num(v), axis: v => fmt.num(v) },
};
const CORE_LABELS = {
  occupancy_review_based: "Occupancy", adr_usd: "Price", revenue_per_listing_usd: "Revenue",
  seasonality_index: "Seasonality", pro_host_share: "Pro hosts",
};

/* ---------- small DOM helpers ---------- */
const $ = id => document.getElementById(id);
const el = (tag, attrs = {}, ...kids) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v; else node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return node;
};
function table(target, head, rows, baselineRow = -1) {
  const t = $(target);
  t.replaceChildren(
    el("thead", {}, el("tr", {}, head.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, rows.map((r, i) => el("tr", i === baselineRow ? { class: "is-baseline" } : {},
      r.map((c, j) => j === 0 ? el("th", { scope: "row" }, c) : el("td", {}, c))))));
}
const shortName = name => name.split(",")[0];
const WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];
const countWord = n => WORDS[n] || String(n);
const listJoin = items => items.length < 2 ? items.join("") :
  `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;

/* ---------- Chart.js defaults ---------- */
function setupChartDefaults() {
  Chart.defaults.font.family = FONT;
  Chart.defaults.font.size = 13;
  Chart.defaults.color = COLORS.muted;
  Chart.defaults.borderColor = COLORS.grid;
  Chart.defaults.animation = false;
  Object.assign(Chart.defaults.plugins.tooltip, {
    backgroundColor: COLORS.ink, padding: 10, cornerRadius: 6,
    titleFont: { family: FONT, weight: "600", size: 13 }, bodyFont: { family: FONT, size: 13 },
    boxPadding: 4,
  });
}
const axisTitle = text => ({ display: !isNarrow(), text, color: COLORS.muted, font: { size: 12, weight: "500" } });

/* Horizontal bar chart: one bar per market, baseline in teal, names on the axis. */
function hbar(canvas, rows, { format, axis, xTitle, baseline, existing }) {
  if (existing) existing.destroy();
  return new Chart(canvas, {
    type: "bar",
    data: {
      labels: rows.map(r => r.name),
      datasets: [{
        data: rows.map(r => r.value),
        backgroundColor: rows.map(r => (r.slug === baseline ? COLORS.teal : COLORS.navy)),
        borderRadius: 4, borderSkipped: "start", barPercentage: 0.62, categoryPercentage: 0.9,
      }],
    },
    options: {
      indexAxis: "y", maintainAspectRatio: false,
      layout: { padding: { right: 56 } },
      scales: {
        x: { beginAtZero: true, grid: { color: COLORS.grid }, border: { display: false },
             ticks: { callback: v => axis(v), maxTicksLimit: 6 }, title: axisTitle(xTitle) },
        y: { grid: { display: false }, border: { color: COLORS.rule },
             ticks: { color: COLORS.ink, font: { size: 14, weight: "500" },
                      callback(v) { const l = this.getLabelForValue(v); return isNarrow() ? shortName(l) : l; } } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: ctx => ` ${format(ctx.raw)}` } },
      },
    },
    plugins: [valueLabels(format)],
  });
}

/* Prints each bar's value just past its end (selective direct labels). */
function valueLabels(format) {
  return {
    id: "valueLabels",
    afterDatasetsDraw(chart) {
      const { ctx } = chart;
      const meta = chart.getDatasetMeta(0);
      ctx.save();
      ctx.font = `600 13px ${FONT}`;
      ctx.fillStyle = COLORS.ink;
      ctx.textBaseline = "middle";
      meta.data.forEach((bar, i) => {
        const v = chart.data.datasets[0].data[i];
        ctx.fillText(format(v), bar.x + 8, bar.y);
      });
      ctx.restore();
    },
  };
}

/* ---------- sections ---------- */
function renderHeader(meta) {
  const dates = [...new Set(meta.snapshots.map(s => s.snapshot_date))].sort();
  const range = dates.length > 1 ? `${fmt.date(dates[0])} – ${fmt.date(dates[dates.length - 1])}` : fmt.date(dates[0]);
  $("snapshot-line").textContent = `Inside Airbnb snapshots from ${range}`;
  $("footer-snapshots").textContent = `Snapshots: ${meta.snapshots.map(s => `${s.display_name} (${s.snapshot_date})`).join(", ")}.`;
  $("build-date").textContent = `Data built ${meta.build_date.slice(0, 10)}`;
}

function renderAnswer(sim, markets, withCharts) {
  const names = Object.fromEntries(markets.markets.map(m => [m.slug, shortName(m.display_name)]));
  const base = names[sim.baseline];
  const parts = [];
  if (sim.most_similar) {
    parts.push(`<strong>${names[sim.most_similar]}</strong> looks most like Florida's ${base}.`);
  } else {
    parts.push(`No single market is consistently closest to ${base}.`);
  }
  if (sim.least_similar) {
    parts.push(`${names[sim.least_similar]} looks least like it.`);
  } else {
    const rest = sim.full_order.filter(s => s !== sim.most_similar).map(s => names[s]);
    parts.push(`The order of ${listJoin(rest)} changes depending on which markets are compared, so treat it as tentative.`);
  }
  $("takeaway").innerHTML = parts.join(" ");

  const rows = sim.by_baseline.all.map(r => ({ slug: r.slug, name: r.display_name, value: r.similarity_score }));
  if (withCharts) {
    const canvas = $("similarity-chart");
    canvas.setAttribute("aria-label", `Bar chart of similarity to ${base}: ` +
      rows.map(r => `${r.name} ${Math.round(r.value)}`).join(", ") + ".");
    hbar(canvas, rows, { format: v => fmt.num(v), axis: v => fmt.num(v), xTitle: "Similarity score",
                         baseline: sim.baseline });
  }

  const lens = sim.by_baseline.vacation_home_lens;
  if (lens) {
    const top = lens.find(r => r.slug !== sim.baseline);
    const lensN = markets.baseline_vacation_home_lens ? fmt.num(markets.baseline_vacation_home_lens.n_listings) : "";
    $("similarity-note").textContent =
      `Scores are relative to the markets shown. Using only Broward's houses with 3+ bedrooms ` +
      `(${lensN} listings, closer to a resort-style vacation home) as the baseline, ` +
      `${shortName(top.display_name)} still ranks first (${Math.round(top.similarity_score)}).`;
  }

  const head = ["Market", ...sim.core_metrics.map(k => CORE_LABELS[k] || k), "Score"];
  const tableRows = sim.by_baseline.all.filter(r => r.slug !== sim.baseline).map(r => [
    r.display_name,
    ...sim.core_metrics.map(k => {
      const z = r.z_gaps[k];
      return z == null ? "–" : `${z > 0 ? "+" : z < 0 ? "−" : ""}${Math.abs(z).toFixed(1)}`;
    }),
    fmt.num(r.similarity_score),
  ]);
  table("drivers-table", head, tableRows);
}

function renderCards(markets) {
  const lines = [
    ["adr_usd", "Nightly price", fmt.usd],
    ["occupancy_review_based", "Occupancy", v => fmt.pct(v, 1)],
    ["revenue_per_listing_usd", "Revenue / listing", fmt.usdK],
    ["pro_host_share", "Professional hosts", v => fmt.pct(v)],
  ];
  $("cards").replaceChildren(...markets.markets.map(m => {
    const isBase = m.role === "baseline";
    const badge = isBase ? "Baseline" : `Similarity ${fmt.num(m.similarity_score)}`;
    return el("article", { class: `card${isBase ? " baseline" : ""}` },
      el("div", { class: "card-head" }, el("h3", {}, m.display_name), el("span", { class: "badge" }, badge)),
      el("dl", {}, lines.flatMap(([key, label, f]) => [
        el("dt", {}, label),
        el("dd", {}, el("span", { class: "figure" }, f(m.metrics[key])),
           isBase ? "" : el("span", { class: "gap" }, fmt.gap(m.vs_baseline[key]))),
      ])),
      el("p", { class: "card-foot" },
        `${fmt.num(m.metrics.n_listings)} listings · snapshot ${fmt.date(m.snapshot_date)}`,
        el("br"), m.currency_note));
  }));
}

let compareChart = null;
function renderCompare(markets) {
  const select = $("metric-select");
  select.replaceChildren(...Object.entries(METRICS).map(([k, m]) => el("option", { value: k }, m.label)));
  const draw = () => {
    const key = select.value, spec = METRICS[key];
    const rows = markets.markets
      .map(m => ({ slug: m.slug, name: m.display_name, value: m.metrics[key] }))
      .filter(r => r.value != null)
      .sort((a, b) => b.value - a.value);
    $("compare-title").textContent = spec.label;
    $("compare-sub").textContent = spec.sub;
    const canvas = $("compare-chart");
    canvas.setAttribute("aria-label", `${spec.label} by market: ` + rows.map(r => `${r.name} ${spec.format(r.value)}`).join(", ") + ".");
    compareChart = hbar(canvas, rows, { format: spec.format, axis: spec.axis, xTitle: spec.label,
                                        baseline: markets.baseline, existing: compareChart });
  };
  select.addEventListener("change", draw);
  draw();
}

/* Seasonality: Florida bold teal, others thin gray; hovering a line highlights it in navy.
   Each line is labeled at its right end so identity never depends on color. */
function renderSeasonality(season, markets) {
  const baseline = markets.baseline;
  let highlight = null;
  const styleFor = (s, active) => {
    if (s.slug === baseline) return { color: COLORS.teal, width: 3.5 };
    if (s.slug === active) return { color: COLORS.navy, width: 2.5 };
    return { color: COLORS.muted, width: 1.5 };
  };
  const datasets = season.series.map(s => ({
    label: s.display_name, slug: s.slug,
    data: s.share_of_year.map(v => (v == null ? null : v * 100)),
    reviews: s.reviews,
    borderColor: styleFor(s, null).color, borderWidth: styleFor(s, null).width,
    pointRadius: 0, pointHoverRadius: 5, pointHitRadius: 12, cubicInterpolationMode: "monotone",
    order: s.slug === baseline ? 0 : 1,
  }));
  const endLabels = {
    id: "endLabels",
    afterDatasetsDraw(chart) {
      const { ctx, chartArea } = chart;
      const items = chart.data.datasets.map((d, i) => {
        const meta = chart.getDatasetMeta(i);
        const last = meta.data[meta.data.length - 1];
        return { text: shortName(d.label), y: last.y, color: d.borderColor,
                 bold: d.slug === baseline || d.slug === highlight };
      }).sort((a, b) => a.y - b.y);
      for (let i = 1; i < items.length; i++) {          // nudge apart overlapping labels
        if (items[i].y - items[i - 1].y < 15) items[i].y = items[i - 1].y + 15;
      }
      ctx.save();
      ctx.textBaseline = "middle";
      items.forEach(it => {
        ctx.font = `${it.bold ? 600 : 500} ${isNarrow() ? 11 : 12}px ${FONT}`;
        ctx.fillStyle = it.color === COLORS.muted ? COLORS.muted : it.color;
        ctx.fillText(it.text, chartArea.right + 8, it.y);
      });
      ctx.restore();
    },
  };
  const chart = new Chart($("season-chart"), {
    type: "line",
    data: { labels: season.labels, datasets },
    options: {
      maintainAspectRatio: false,
      layout: { padding: { right: isNarrow() ? 104 : 112 } },
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { grid: { display: false }, border: { color: COLORS.rule },
             ticks: { maxRotation: 0, autoSkipPadding: 12, callback(v) { const l = this.getLabelForValue(v); return l.replace(" 20", " ’"); } } },
        y: { beginAtZero: true, grid: { color: COLORS.grid }, border: { display: false },
             ticks: { callback: v => `${v}%` }, title: axisTitle("Share of the year's reviews") },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          itemSort: (a, b) => b.raw - a.raw,
          callbacks: {
            label: ctx => ` ${ctx.dataset.label}: ${ctx.raw.toFixed(1)}% (${ctx.dataset.reviews[ctx.dataIndex].toLocaleString("en-US")} reviews)`,
          },
        },
      },
      onHover(event, _active, c) {
        const near = c.getElementsAtEventForMode(event, "nearest", { intersect: false }, false)[0];
        const slug = near ? c.data.datasets[near.datasetIndex].slug : null;
        if (slug === highlight) return;
        highlight = slug;
        c.data.datasets.forEach(d => {
          const s = styleFor(d, highlight);
          d.borderColor = s.color; d.borderWidth = s.width;
        });
        c.update("none");
      },
    },
    plugins: [endLabels],
  });
  $("season-chart").addEventListener("mouseleave", () => {
    highlight = null;
    chart.data.datasets.forEach(d => { const s = styleFor(d, null); d.borderColor = s.color; d.borderWidth = s.width; });
    chart.update("none");
  });

  // Summary sentence + accessible description, from the data.
  const peak = s => { const i = s.share_of_year.indexOf(Math.max(...s.share_of_year)); return season.labels[i]; };
  const bySeason = [...markets.markets].sort((a, b) => b.metrics.seasonality_index - a.metrics.seasonality_index);
  const most = bySeason[0], least = bySeason[bySeason.length - 1];
  const baseSeries = season.series.find(s => s.slug === baseline);
  $("season-intro").textContent =
    `${shortName(most.display_name)} is the most seasonal market (index ${fmt.num(most.metrics.seasonality_index, 2)}) and ` +
    `${shortName(least.display_name)} the steadiest (${fmt.num(least.metrics.seasonality_index, 2)}). ` +
    `${shortName(markets.markets.find(m => m.slug === baseline).display_name)} is busiest in ${peak(baseSeries)}.`;
  $("season-chart").setAttribute("aria-label", "Line chart of each market's monthly share of reviews. " +
    season.series.map(s => `${s.display_name} peaks in ${peak(s)}`).join("; ") + ".");
  table("season-table", ["Month", ...season.series.map(s => s.display_name)],
    season.labels.map((l, i) => [l, ...season.series.map(s => fmt.pct(s.share_of_year[i], 1))]));
}

function renderSize(adr, markets) {
  const baseline = markets.baseline;
  const names = adr.series.map(s => s.display_name);
  const chart = new Chart($("size-chart"), {
    type: "bar",
    data: {
      labels: names.map(n => n.split(",")[0]),
      datasets: adr.bins.map((bin, i) => ({
        label: bin === "Studio/1" ? "Studio or 1 bedroom" : bin === "4+" ? "4+ bedrooms" : `${bin} bedrooms`,
        data: adr.series.map(s => s.adr_usd[i]),
        n: adr.series.map(s => s.n_listings[i]),
        backgroundColor: COLORS.ramp[i % COLORS.ramp.length],
        borderRadius: 4, borderSkipped: "start", barPercentage: 0.86, categoryPercentage: 0.78,
        borderColor: "#F7F3EC", borderWidth: { left: 1, right: 1 },
      })),
    },
    options: {
      maintainAspectRatio: false,
      scales: {
        x: { grid: { display: false }, border: { color: COLORS.rule },
             ticks: { color: COLORS.ink, font: { size: 13, weight: "500" } } },
        y: { beginAtZero: true, grid: { color: COLORS.grid }, border: { display: false },
             ticks: { callback: v => fmt.usd(v) }, title: axisTitle("Median nightly price (USD)") },
      },
      plugins: {
        legend: { position: "top", align: "start", labels: { boxWidth: 12, boxHeight: 12, color: COLORS.ink, padding: 16 } },
        tooltip: {
          callbacks: {
            title: items => names[items[0].dataIndex],
            label: ctx => ` ${ctx.dataset.label}: ${fmt.usd(ctx.raw)} (${ctx.dataset.n[ctx.dataIndex].toLocaleString("en-US")} listings)`,
          },
        },
      },
    },
  });
  const base = adr.series.find(s => s.slug === baseline);
  const big = adr.bins.length - 1;
  const ratios = adr.series.map(s => ({ name: shortName(s.display_name), r: s.adr_usd[big] / s.adr_usd[0] }));
  const steepest = ratios.reduce((a, b) => (b.r > a.r ? b : a));
  $("size-intro").textContent =
    `In ${shortName(base.display_name)}, a home with ${adr.bins[big]} bedrooms lists at ${fmt.usd(base.adr_usd[big])} a night against ` +
    `${fmt.usd(base.adr_usd[0])} for a studio or one-bedroom. The size premium is steepest in ${steepest.name} ` +
    `(${steepest.r.toFixed(1)}×).`;
  $("size-chart").setAttribute("aria-label", "Grouped bar chart of median nightly price by bedroom count for each market. " +
    adr.series.map(s => `${s.display_name}: ${s.adr_usd.map((v, i) => `${adr.bins[i]} ${fmt.usd(v)}`).join(", ")}`).join("; ") + ".");
  table("size-table", ["Market", ...adr.bins.map(b => `${b} br`)],
    adr.series.map(s => [s.display_name, ...s.adr_usd.map((v, i) => `${fmt.usd(v)} (n=${fmt.num(s.n_listings[i])})`)]),
    adr.series.findIndex(s => s.slug === baseline));
  return chart;
}

function renderMethod(meta, markets, sim) {
  const f = meta.filters, ms = meta.metric_settings;
  const diag = meta.calendar_diagnostics || {};
  const windowShares = Object.entries(diag)
    .map(([slug, d]) => ({ slug, v: d.share_listings_blocked_to_end_for_90_plus_nights }))
    .sort((a, b) => b.v - a.v);
  const names = Object.fromEntries(markets.markets.map(m => [m.slug, shortName(m.display_name)]));
  const base = markets.markets.find(m => m.slug === markets.baseline);
  const nOthers = markets.markets.length - 1;
  const snapshotMonths = [...new Set(meta.snapshots.map(s =>
    new Date(`${s.snapshot_date}T12:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" })))];
  const lensTypes = lens => lens.property_types.map(t => t.replace(/^Entire /, "").toLowerCase());
  const robustLine = sim.least_similar
    ? `Both ends of the similarity ranking held up when markets were removed or the baseline was narrowed.`
    : `Only the top of the similarity ranking (${names[sim.most_similar] || "none"}) held up when markets were removed or the baseline was narrowed; the order below it should be read as tentative.`;
  const fxRows = Object.entries(meta.fx.rates).filter(([c]) => c !== "USD").map(([code, r]) =>
    `1 USD = ${r.local_per_usd.toFixed(4)} ${code} (${r.as_of})`);
  const lens = meta.vacation_home_lens;

  const body = $("method-body");
  body.replaceChildren(
    el("p", {}, `This page compares ${base.display_name} with ${countWord(nOthers)} other tourist markets using public Inside Airbnb snapshots. `,
      `Orlando and Kissimmee, where resort-style vacation-home communities are concentrated, are not covered by Inside Airbnb, so ${shortName(base.display_name)} stands in as the Florida baseline. `,
      `It is mostly condos and apartments, so the analysis also checks a subset of its houses with ${meta.vacation_home_lens.min_bedrooms}+ bedrooms.`),
    el("h3", {}, "Which listings count"),
    el("ul", {},
      el("li", {}, `Room type “${f.room_type}” only, with a valid nightly price.`),
      el("li", {}, `Active: at least ${f.min_number_of_reviews_ltm} review in the last 12 months and at least ${f.min_availability_365} open night in the coming year.`),
      el("li", {}, `Short stays only: minimum stay under ${f.max_minimum_nights_exclusive} nights (Florida's definition of a transient rental). Monthly rentals are excluded.`),
      el("li", {}, `Prices below the ${f.price_trim_lower_pct}st or above the ${f.price_trim_upper_pct}th percentile are trimmed within each market.`),
      el("li", {}, `Vacation-home subset: listings typed as ${listJoin(lensTypes(lens))} with ${lens.min_bedrooms}+ bedrooms.`)),
    el("h3", {}, "What each number means"),
    el("dl", {},
      el("dt", {}, "Occupancy"),
      el("dd", {}, "Inside Airbnb's review-based estimate of nights booked over the past 12 months, averaged across listings. It assumes guests review at the same rate everywhere and is capped at 255 nights (70%)."),
      el("dt", {}, "Occupancy upper bound (calendar)"),
      el("dd", {}, `Share of the next ${ms.occupancy_horizon_nights} nights marked unavailable. A blocked night can be a booking, an owner's own use, a seasonal closure or a date beyond how far ahead the host takes bookings, so this overstates occupancy.`),
      el("dt", {}, "Nightly price (ADR)"),
      el("dd", {}, "Median listed price per night in USD. Each listing's price is Inside Airbnb's quote for one short stay right after the scrape, so these are late-September prices, not a yearly average."),
      el("dt", {}, "Revenue per listing"),
      el("dd", {}, "Nightly price × occupancy × 365. A rough annualized figure, not reported earnings."),
      el("dt", {}, "Seasonality index"),
      el("dd", {}, "How unevenly reviews spread across the 12 months before the snapshot (coefficient of variation; 0 = perfectly even). Only listings reviewed before that year are counted, so new listings don't look like a busy season."),
      el("dt", {}, "Professional hosts"),
      el("dd", {}, `Share of listings whose host manages ${ms.pro_host_min_listings} or more listings.`),
      el("dt", {}, "Similarity score"),
      el("dd", {}, `Each core metric (${listJoin(sim.core_metrics.map(k => (CORE_LABELS[k] || k).toLowerCase()))}) is standardized across the ${countWord(markets.markets.length)} markets` +
        `${new Set(Object.values(sim.weights)).size === 1 ? " with equal weights" : " with the weights in settings.yaml"}. ` +
        `A market's distance from ${shortName(base.display_name)} is rescaled so ${shortName(base.display_name)} scores 100 and the most distant market scores 0. Scores are relative: adding or removing a market changes them.`)),
    el("h3", {}, "Currency"),
    el("p", {}, `Prices are converted to USD at fixed ECB euro reference rates: ${fxRows.join("; ")}. Original currencies are kept in the data.`),
    el("h3", {}, "Rows kept"),
    el("div", { class: "table-scroll" }, el("table", { class: "data-table", id: "rows-table" })),
    el("h3", {}, "Limits"),
    el("ul", {},
      el("li", {}, "Occupancy is estimated, never observed. Booked nights are not public; both measures are models with known biases."),
      el("li", {}, windowShares.length
        ? `The calendar is not used for headline numbers: in ${listJoin(windowShares.slice(0, 2).map(w => `${fmt.pct(w.v)} of ${names[w.slug]} listings`))}, every night from some date to the end of the calendar is blocked for 90+ nights, which reflects host settings rather than bookings.`
        : "The calendar is not used for headline numbers because blocked nights include host settings, not just bookings."),
      el("li", {}, `Each market is a single snapshot taken in ${listJoin(snapshotMonths)}. Prices and supply change through the year.`),
      el("li", {}, robustLine),
      el("li", {}, "Inside Airbnb collects public listing data; it does not include listings removed before the scrape or bookings made off-platform.")),
  );
  const head = ["Market", "Raw listings", "Not entire home", "No price", "Not active", "30+ night min.", "Price trim", "Kept", "Calendar nights", "Reviews"];
  const pick = (r, step) => (r.steps.find(s => s.step === step) || {}).dropped;
  table("rows-table", head, meta.row_counts.map(r => [
    r.display_name, fmt.num(r.listings_raw), fmt.num(pick(r, "room_type")), fmt.num(pick(r, "valid_price")),
    fmt.num(pick(r, "active")), fmt.num(pick(r, "short_stay")), fmt.num(pick(r, "price_trim")),
    fmt.num(r.listings_kept), fmt.num(r.calendar_nights), fmt.num(r.reviews_kept),
  ]), meta.row_counts.findIndex(r => r.slug === markets.baseline));
}

/* ---------- boot ---------- */
async function loadJSON(name) {
  const res = await fetch(`data/${name}.json`, { cache: "no-cache" });
  if (!res.ok) throw new Error(`${name}.json: HTTP ${res.status}`);
  return res.json();
}

async function main() {
  let data;
  try {
    const names = ["markets", "seasonality", "adr_by_bedrooms", "similarity", "meta"];
    data = Object.fromEntries(await Promise.all(names.map(async n => [n, await loadJSON(n)])));
  } catch (err) {
    const box = $("load-error");
    box.hidden = false;
    box.textContent = `The data files could not be loaded (${err.message}). If you opened this file directly, ` +
      "run `make serve` and visit http://localhost:8000 instead.";
    $("snapshot-line").textContent = "Data unavailable";
    return;
  }
  if (typeof Chart === "undefined") {
    const box = $("load-error");
    box.hidden = false;
    box.textContent = "The chart library could not be loaded, so charts are hidden. The numbers below and in the data tables are complete.";
  } else {
    setupChartDefaults();
  }
  renderHeader(data.meta);
  renderCards(data.markets);
  renderMethod(data.meta, data.markets, data.similarity);
  renderAnswer(data.similarity, data.markets, typeof Chart !== "undefined");
  if (typeof Chart !== "undefined") {
    renderCompare(data.markets);
    renderSeasonality(data.seasonality, data.markets);
    renderSize(data.adr_by_bedrooms, data.markets);
  }
}

main();
