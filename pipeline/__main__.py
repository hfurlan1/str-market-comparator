"""Command line: python -m pipeline {run|ingest|clean|analyze|publish} [options]."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from . import clean, ingest
from .config import ConfigError, load_markets, load_settings
from .runlog import record_stage

STAGES = ("ingest", "clean", "analyze", "publish")


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m pipeline", description=__doc__)
    parser.add_argument("command", choices=("run",) + STAGES)
    parser.add_argument("--config-dir", type=Path, default=Path("config"))
    parser.add_argument("--markets", nargs="+", metavar="SLUG",
                        help="only these markets (default: all in markets.yaml)")
    parser.add_argument("--force", action="store_true",
                        help="ingest: re-download files even if present")
    return parser.parse_args(argv)


def _select(markets, slugs):
    if not slugs:
        return markets
    unknown = set(slugs) - {m.slug for m in markets}
    if unknown:
        raise ConfigError(f"unknown market slug(s): {sorted(unknown)}")
    return [m for m in markets if m.slug in slugs]


def stage_ingest(markets, settings, args) -> None:
    paths = settings["paths"]
    summary = ingest.run(markets, Path(paths["raw"]), force=args.force)
    record_stage(Path(paths["processed"]) / "run_log.json", "ingest", {"markets": summary})
    for slug, s in summary.items():
        print(f"  {slug:<16} {s['snapshot_date']}  listings {s['listings_rows']:>7,}  "
              f"calendar {s['calendar_rows']:>11,}")


def stage_clean(markets, settings, args) -> None:
    summary = clean.run(markets, settings)
    record_stage(Path(settings["paths"]["processed"]) / "run_log.json", "clean",
                 {"settings": {"filters": settings["filters"], "fx": settings["fx"]},
                  "markets": summary})
    for slug, s in summary.items():
        lst, cal = s["listings"], s["calendar"]
        print(f"  {slug:<16} listings {lst['rows_in']:>7,} -> {lst['rows_out']:>6,}   "
              f"calendar {cal['rows_in']:>11,} -> {cal['rows_out']:>10,}")


def stage_not_built(name: str):
    def _stage(markets, settings, args) -> None:
        raise NotImplementedError(f"the '{name}' stage is not built yet")
    return _stage


HANDLERS = {
    "ingest": stage_ingest,
    "clean": stage_clean,
    "analyze": stage_not_built("analyze"),
    "publish": stage_not_built("publish"),
}


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = load_settings(args.config_dir / "settings.yaml")
        markets = _select(load_markets(args.config_dir / "markets.yaml"), args.markets)
        for stage in (STAGES if args.command == "run" else (args.command,)):
            print(f"[{stage}]")
            HANDLERS[stage](markets, settings, args)
    except (ConfigError, ingest.IngestError, clean.CleanError, NotImplementedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
