"""SQLite persistence for games, turn history and saves (FR-2, FR-12, FR-15).

Three tables:
  games  - the current state of each session, updated every turn
  turns  - one row per turn: the response sent and the full debug trace
  saves  - named snapshots the player can load later

A turn's new state and its history row are written in one transaction, so a
crash can never leave them out of step. SQLite ships with Python, needs no
server and survives app restarts.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from app.engine.state import GameState

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    session_id TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    turn_no    INTEGER NOT NULL,
    input      TEXT NOT NULL,
    response   TEXT NOT NULL,
    trace      TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS turns_by_session ON turns (session_id, id);
CREATE TABLE IF NOT EXISTS saves (
    session_id TEXT NOT NULL,
    slot       TEXT NOT NULL,
    state      TEXT NOT NULL,
    last_turn  INTEGER NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (session_id, slot)
);
"""


class Store:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # One connection shared across threads, guarded by a lock. Game turns
        # are short writes, so this is simpler than a connection pool.
        self._conn = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._lock = threading.Lock()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------ games

    def get_game(self, session_id: str) -> GameState | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT state FROM games WHERE session_id = ?", (session_id,)
            ).fetchone()
        return GameState.model_validate_json(row[0]) if row else None

    def new_game(self, session_id: str, state: GameState) -> None:
        """Start (or restart) a session: replaces its state and clears its history."""
        now = time.time()
        with self._lock, self._transaction():
            self._conn.execute("DELETE FROM turns WHERE session_id = ?", (session_id,))
            self._conn.execute(
                "INSERT INTO games (session_id, state, created_at, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET state = excluded.state, "
                "created_at = excluded.created_at, updated_at = excluded.updated_at",
                (session_id, state.model_dump_json(), now, now),
            )

    def record_turn(
        self,
        session_id: str,
        state: GameState,
        player_input: str,
        response: dict[str, Any],
        trace: dict[str, Any],
    ) -> int:
        """Save the new state and the turn's history row atomically. Returns the turn id."""
        now = time.time()
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE games SET state = ?, updated_at = ? WHERE session_id = ?",
                (state.model_dump_json(), now, session_id),
            )
            cursor = self._conn.execute(
                "INSERT INTO turns (session_id, turn_no, input, response, trace, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, state.turn, player_input, json.dumps(response), json.dumps(trace, default=str), now),
            )
            return int(cursor.lastrowid)

    def history(self, session_id: str, limit: int = 200) -> list[dict[str, Any]]:
        """The most recent turns, oldest first, including debug traces."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, turn_no, input, response, trace, created_at FROM turns "
                "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [
            {
                "id": row[0],
                "turn": row[1],
                "input": row[2],
                "response": json.loads(row[3]),
                "trace": json.loads(row[4]),
                "created_at": row[5],
            }
            for row in reversed(rows)
        ]

    # ------------------------------------------------------------ saves

    def save(self, session_id: str, slot: str) -> dict[str, Any] | None:
        """Snapshot the session's current state into a named slot."""
        now = time.time()
        with self._lock, self._transaction():
            row = self._conn.execute(
                "SELECT state FROM games WHERE session_id = ?", (session_id,)
            ).fetchone()
            if row is None:
                return None
            last = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM turns WHERE session_id = ?", (session_id,)
            ).fetchone()[0]
            self._conn.execute(
                "INSERT OR REPLACE INTO saves (session_id, slot, state, last_turn, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (session_id, slot, row[0], last, now),
            )
        return {"slot": slot, "saved_at": now}

    def load(self, session_id: str, slot: str) -> GameState | None:
        """Restore a saved slot. Turns played after the save are removed from history."""
        with self._lock, self._transaction():
            row = self._conn.execute(
                "SELECT state, last_turn FROM saves WHERE session_id = ? AND slot = ?",
                (session_id, slot),
            ).fetchone()
            if row is None:
                return None
            state_json, last_turn = row
            self._conn.execute(
                "DELETE FROM turns WHERE session_id = ? AND id > ?", (session_id, last_turn)
            )
            self._conn.execute(
                "UPDATE games SET state = ?, updated_at = ? WHERE session_id = ?",
                (state_json, time.time(), session_id),
            )
        return GameState.model_validate_json(state_json)

    def list_saves(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT slot, state, created_at FROM saves WHERE session_id = ? ORDER BY created_at DESC",
                (session_id,),
            ).fetchall()
        result = []
        for slot, state_json, created_at in rows:
            state = GameState.model_validate_json(state_json)
            result.append({"slot": slot, "saved_at": created_at, "room": state.room, "turn": state.turn,
                           "status": state.status})
        return result

    # ------------------------------------------------------------ helpers

    def _transaction(self):
        return _Transaction(self._conn)


class _Transaction:
    """BEGIN/COMMIT, or ROLLBACK if the block raises."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def __enter__(self):
        self._conn.execute("BEGIN IMMEDIATE")
        return self._conn

    def __exit__(self, exc_type, exc, tb):
        self._conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False
