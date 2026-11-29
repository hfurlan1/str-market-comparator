"""Shared run log (data/processed/run_log.json): row counts and drop reasons per stage."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    """Current UTC time as an ISO-8601 string, to the second."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def record_stage(log_path: Path, stage: str, payload: dict) -> None:
    """Replace one stage's section of the run log, keeping the other stages."""
    log_path = Path(log_path)
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    log[stage] = {"completed_at": now_iso(), **payload}
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")
