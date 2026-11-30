"""Append structured events from runs in the local test window."""

from datetime import datetime, timezone
import json
from pathlib import Path


MOVE_LOG_PATH = Path("logs/auto-move.jsonl")
HUNT_LOG_PATH = Path("logs/hunt.jsonl")


def append_move_event(path: Path, run_id: str, event: str, **details: object) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "run_id": run_id,
        "event": event,
        **details,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
