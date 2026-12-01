"""Ingest: manual files, downloads, failures, validation, manifest caching."""
import gzip
import json

import pytest

from conftest import gzip_fixture
from pipeline import ingest


def no_network(url, dest):
    raise AssertionError(f"unexpected download of {url}")


def failing_network(url, dest):
    raise OSError("proxy refused")


def test_manual_files_counted_and_manifest_written(placed, market):
    manifest = ingest.ingest_market(market, placed, downloader=no_network)
    files = manifest["files"]
    # The listings fixture has a quoted multi-line field: 3 records, not 4 lines.
    assert files["listings"]["rows"] == 3
    assert files["calendar"]["rows"] == 4
    assert files["reviews"]["rows"] == 3
    assert files["listings"]["source"] == "manual"
    assert manifest["snapshot_date"] == "2026-09-22"
    on_disk = json.loads((placed / market.slug / "manifest.json").read_text())
    assert on_disk["files"]["calendar"]["url"] == market.snapshot_url_calendar


def test_missing_file_failure_names_url_and_target(tmp_path, market):
    with pytest.raises(ingest.IngestError) as err:
        ingest.ingest_market(market, tmp_path / "raw", downloader=failing_network)
    msg = str(err.value)
    assert market.snapshot_url_listings in msg
    assert str(tmp_path / "raw" / market.slug / "listings.csv.gz") in msg


def test_download_used_only_when_missing(tmp_path, market):
    calls = []

    def fake(url, dest):
        calls.append(url)
        gzip_fixture(dest.name.split(".")[0], dest)

    raw = tmp_path / "raw"
    gzip_fixture("listings", raw / market.slug / "listings.csv.gz")  # only listings placed
    manifest = ingest.ingest_market(market, raw, downloader=fake)
    assert calls == [market.snapshot_url_calendar, market.snapshot_url_reviews]
    assert manifest["files"]["calendar"]["source"] == "downloaded"
    assert manifest["files"]["listings"]["source"] == "manual"


def test_force_redownloads(placed, market):
    calls = []

    def fake(url, dest):
        calls.append(url)
        gzip_fixture(dest.name.split(".")[0], dest)

    ingest.ingest_market(market, placed, force=True, downloader=fake)
    assert len(calls) == 3


def test_rerun_reuses_manifest_when_files_unchanged(placed, market, monkeypatch):
    ingest.ingest_market(market, placed, downloader=no_network)
    monkeypatch.setattr(ingest, "inspect_csv_gz", lambda p: pytest.fail("recounted"))
    again = ingest.ingest_market(market, placed, downloader=no_network)
    assert again["files"]["listings"]["rows"] == 3


def test_missing_required_column_rejected(placed, market):
    with gzip.open(placed / market.slug / "calendar.csv.gz", "wt") as fh:
        fh.write("listing_id,date\n1,2026-09-23\n")
    with pytest.raises(ingest.IngestError, match="available"):
        ingest.ingest_market(market, placed, downloader=no_network)


def test_header_only_file_rejected(placed, market):
    with gzip.open(placed / market.slug / "calendar.csv.gz", "wt") as fh:
        fh.write("listing_id,date,available\n")
    with pytest.raises(ingest.IngestError, match="no data rows"):
        ingest.ingest_market(market, placed, downloader=no_network)


def test_not_gzip_rejected(placed, market):
    (placed / market.slug / "listings.csv.gz").write_text("<html>Not Found</html>")
    with pytest.raises(ingest.IngestError, match="not a readable gzipped CSV"):
        ingest.ingest_market(market, placed, downloader=no_network)


def test_run_reports_every_failing_market(tmp_path, market):
    other = type(market)(**{**market.__dict__, "slug": "other-market", "role": "us_comparison"})
    with pytest.raises(ingest.IngestError) as err:
        ingest.run([market, other], tmp_path / "raw", downloader=failing_network)
    assert "tiny-market" in str(err.value) and "other-market" in str(err.value)
