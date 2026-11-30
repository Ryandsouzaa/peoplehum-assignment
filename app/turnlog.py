"""Append-only JSON Lines log of every turn (FR-15, NFR-7).

One line per turn with the input, every model call's prompt and raw output,
the parsed and resolved actions, validation results and timings. Inspect
with any text editor, or e.g. `tail -n 1 logs/turns.jsonl | python -m json.tool`.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class TurnLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()

    def write(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, default=str, ensure_ascii=False)
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
