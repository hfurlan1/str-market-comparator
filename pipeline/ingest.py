"""Stage 1: make sure each market's raw files are present, then record a manifest.

Manually placed files are the normal path: Inside Airbnb is not always reachable
from build environments. A download is attempted only when a file is missing
(or with --force), and a failure says exactly which URL to fetch and where to put it.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import logging
import os
import shutil
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .config import Market
from .runlog import now_iso

log = logging.getLogger(__name__)

KINDS = ("listings", "calendar", "reviews")
# Columns each file must have for later stages to work.
REQUIRED_COLUMNS = {
    "listings": {"id", "room_type", "price", "bedrooms", "availability_365",
                 "number_of_reviews_ltm", "minimum_nights",
                 "calculated_host_listings_count"},
    "calendar": {"listing_id", "date", "available"},
    "reviews": {"listing_id", "date"},
}
csv.field_size_limit(2**31 - 1)  # listing descriptions can be very long

Downloader = Callable[[str, Path], None]


class IngestError(RuntimeError):
    """A market's raw files are missing or unusable."""


def download(url: str, dest: Path, timeout: int = 120) -> None:
    """Fetch url to dest atomically (temp file, then rename)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(url, timeout=timeout) as resp:
            shutil.copyfileobj(resp, out)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def sha256_of(path: Path) -> str:
    """Hex SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_csv_gz(path: Path) -> tuple[list[str], int]:
    """Return (header, data row count) of a gzipped CSV; multi-line fields count once."""
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, [])
            rows = sum(1 for _ in reader)
    except (OSError, EOFError, csv.Error, UnicodeDecodeError) as exc:
        raise IngestError(f"{path} is not a readable gzipped CSV ({exc})") from exc
    return header, rows


def _file_time(path: Path) -> str:
    stamp = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return stamp.replace(microsecond=0).isoformat()


def _cached_entry(previous: dict | None, path: Path) -> dict | None:
    """Reuse a previous manifest entry if the file's size and mtime are unchanged."""
    if not previous:
        return None
    stat = path.stat()
    if previous.get("bytes") == stat.st_size and previous.get("mtime_ns") == stat.st_mtime_ns:
        return previous
    return None


def ingest_file(market: Market, kind: str, market_dir: Path, *, force: bool,
                downloader: Downloader, previous: dict | None) -> dict:
    """Ensure one raw file exists and is valid; return its manifest entry."""
    url = market.url_for(kind)
    path = market_dir / f"{kind}.csv.gz"
    source, acquired_at = "manual", None  # a file we did not download was placed by hand

    if force or not path.exists():
        try:
            downloader(url, path)
        except Exception as exc:  # network errors vary by platform
            raise IngestError(
                f"{market.slug}: could not download {kind}.csv.gz ({exc}).\n"
                f"  Download it yourself from:\n    {url}\n"
                f"  and save it as:\n    {path}"
            ) from exc
        source, acquired_at, previous = "downloaded", now_iso(), None

    cached = _cached_entry(previous, path)
    if cached:
        return cached

    header, rows = inspect_csv_gz(path)
    missing = REQUIRED_COLUMNS[kind] - set(header)
    if missing:
        raise IngestError(f"{path}: missing required columns {sorted(missing)}")
    if rows == 0:
        raise IngestError(f"{path}: file has a header but no data rows")
    stat = path.stat()
    return {
        "url": url,
        "path": str(path.as_posix()),
        "source": source,
        "acquired_at": acquired_at or _file_time(path),
        "bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": sha256_of(path),
        "rows": rows,
        "columns": len(header),
    }


def ingest_market(market: Market, raw_dir: Path, *, force: bool = False,
                  downloader: Downloader = download) -> dict:
    """Ingest both files for one market and write data/raw/<slug>/manifest.json."""
    market_dir = Path(raw_dir) / market.slug
    market_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = market_dir / "manifest.json"
    old = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    old_files = old.get("files", {}) if old.get("snapshot_date") == market.snapshot_date else {}

    files = {}
    for kind in KINDS:
        files[kind] = ingest_file(market, kind, market_dir, force=force,
                                  downloader=downloader, previous=old_files.get(kind))
        log.info("%s %s: %s rows (%s)", market.slug, kind,
                 f"{files[kind]['rows']:,}", files[kind]["source"])

    manifest = {
        "slug": market.slug,
        "snapshot_date": market.snapshot_date,
        "checked_at": now_iso(),
        "files": files,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def run(markets: list[Market], raw_dir: Path, *, force: bool = False,
        downloader: Downloader = download) -> dict:
    """Ingest every market. Collects all failures before raising, so one run shows everything missing."""
    summary, errors = {}, []
    for market in markets:
        try:
            manifest = ingest_market(market, raw_dir, force=force, downloader=downloader)
        except IngestError as exc:
            errors.append(str(exc))
            continue
        summary[market.slug] = {
            "snapshot_date": manifest["snapshot_date"],
            **{f"{k}_rows": manifest["files"][k]["rows"] for k in KINDS},
            **{f"{k}_source": manifest["files"][k]["source"] for k in KINDS},
        }
    if errors:
        raise IngestError("\n\n".join(errors))
    return summary
