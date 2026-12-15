"""SQLite 存储：主播、监控时段、录像记录、运行状态和设置。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS streamers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    web_rid    TEXT NOT NULL UNIQUE,          -- live.douyin.com/<web_rid> 里的 ID
    sec_uid    TEXT,
    unique_id  TEXT NOT NULL DEFAULT '',      -- 抖音号
    nickname   TEXT NOT NULL,
    avatar_url TEXT NOT NULL DEFAULT '',
    signature  TEXT NOT NULL DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    streamer_id INTEGER NOT NULL REFERENCES streamers(id) ON DELETE CASCADE,
    days_of_week TEXT NOT NULL,               -- "0,1,2,3,4"，0 = 周一
    start_time  TEXT NOT NULL,                -- "HH:MM"
    end_time    TEXT NOT NULL,
    hard_stop   INTEGER NOT NULL DEFAULT 0    -- 到点强制停止，否则录到下播
);
CREATE TABLE IF NOT EXISTS recordings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    streamer_id   INTEGER REFERENCES streamers(id) ON DELETE SET NULL,
    streamer_name TEXT NOT NULL DEFAULT '',
    room_id       TEXT,
    title         TEXT NOT NULL DEFAULT '',
    started_at    TEXT NOT NULL,
    ended_at      TEXT,
    status        TEXT NOT NULL,              -- recording | completed | stopped | failed
    error         TEXT,
    file_path     TEXT,
    parts         TEXT NOT NULL DEFAULT '[]',
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    duration_sec  REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS streamer_state (
    streamer_id    INTEGER PRIMARY KEY REFERENCES streamers(id) ON DELETE CASCADE,
    live_status    TEXT NOT NULL DEFAULT 'unknown',   -- live | offline | unknown | error
    title          TEXT NOT NULL DEFAULT '',
    room_id        TEXT,
    user_count     TEXT NOT NULL DEFAULT '',
    last_checked_at TEXT,
    last_error     TEXT
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_COLUMNS: dict[str, set[str]] = {}
for _table in ("streamers", "recordings", "streamer_state"):
    _COLUMNS[_table] = {
        line.strip().split()[0]
        for line in SCHEMA.split(f"CREATE TABLE IF NOT EXISTS {_table} (")[1].split(");")[0].splitlines()
        if line.strip() and not line.strip().startswith("--")
    }


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @staticmethod
    def _update(conn: sqlite3.Connection, table: str, row_id: int, fields: dict) -> None:
        if not fields:
            return
        unknown = set(fields) - _COLUMNS[table]
        if unknown:
            raise ValueError(f"unknown {table} columns: {sorted(unknown)}")
        assignments = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id = ?", (*fields.values(), row_id))

    # ---------- 主播 ----------

    def list_streamers(self, enabled_only: bool = False) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM streamers WHERE (? = 0 OR enabled = 1) ORDER BY id", (int(enabled_only),)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_streamer(self, streamer_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM streamers WHERE id = ?", (streamer_id,)).fetchone()
            return dict(row) if row else None

    def find_streamer(self, web_rid: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM streamers WHERE web_rid = ?", (web_rid,)).fetchone()
            return dict(row) if row else None

    def create_streamer(self, **fields) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO streamers (web_rid, sec_uid, unique_id, nickname, avatar_url, signature, enabled, created_at) "
                "VALUES (:web_rid, :sec_uid, :unique_id, :nickname, :avatar_url, :signature, :enabled, :created_at)",
                fields,
            )
            return int(cur.lastrowid)

    def update_streamer(self, streamer_id: int, **fields) -> None:
        with self._conn() as conn:
            self._update(conn, "streamers", streamer_id, fields)

    def delete_streamer(self, streamer_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM streamers WHERE id = ?", (streamer_id,))

    # ---------- 时段 ----------

    def list_schedules(self, streamer_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM schedules WHERE streamer_id = ? ORDER BY start_time", (streamer_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def all_schedules(self) -> dict[int, list[dict]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM schedules ORDER BY start_time").fetchall()
        grouped: dict[int, list[dict]] = {}
        for r in rows:
            grouped.setdefault(r["streamer_id"], []).append(dict(r))
        return grouped

    def replace_schedules(self, streamer_id: int, schedules: list[dict]) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM schedules WHERE streamer_id = ?", (streamer_id,))
            conn.executemany(
                "INSERT INTO schedules (streamer_id, days_of_week, start_time, end_time, hard_stop) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        streamer_id,
                        ",".join(str(d) for d in sorted(s["days"])),
                        s["start"],
                        s["end"],
                        int(bool(s.get("hard_stop"))),
                    )
                    for s in schedules
                ],
            )

    # ---------- 录像 ----------

    def create_recording(self, **fields) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO recordings (streamer_id, streamer_name, room_id, title, started_at, status) "
                "VALUES (:streamer_id, :streamer_name, :room_id, :title, :started_at, 'recording')",
                fields,
            )
            return int(cur.lastrowid)

    def update_recording(self, recording_id: int, **fields) -> None:
        if "parts" in fields and not isinstance(fields["parts"], str):
            fields = {**fields, "parts": json.dumps(fields["parts"], ensure_ascii=False)}
        with self._conn() as conn:
            self._update(conn, "recordings", recording_id, fields)

    def list_recordings(self, limit: int = 100, status: str | None = None) -> list[dict]:
        query = "SELECT * FROM recordings WHERE (? IS NULL OR status = ?) ORDER BY id DESC LIMIT ?"
        with self._conn() as conn:
            rows = conn.execute(query, (status, status, limit)).fetchall()
        return [self._recording(r) for r in rows]

    def get_recording(self, recording_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM recordings WHERE id = ?", (recording_id,)).fetchone()
        return self._recording(row) if row else None

    def delete_recording(self, recording_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))

    def fail_stale_recordings(self, reason: str) -> int:
        """服务重启后，上次没来得及收尾的 recording 状态记录标记为失败。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE recordings SET status = 'failed', error = ?, ended_at = ? WHERE status = 'recording'",
                (reason, datetime.now().isoformat(timespec="seconds")),
            )
            return cur.rowcount

    @staticmethod
    def _recording(row: sqlite3.Row) -> dict:
        rec = dict(row)
        try:
            rec["parts"] = json.loads(rec.get("parts") or "[]")
        except ValueError:
            rec["parts"] = []
        return rec

    # ---------- 状态 ----------

    def get_state(self, streamer_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM streamer_state WHERE streamer_id = ?", (streamer_id,)).fetchone()
            return dict(row) if row else None

    def save_state(self, streamer_id: int, fields: dict) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO streamer_state (streamer_id) VALUES (?) ON CONFLICT(streamer_id) DO NOTHING",
                (streamer_id,),
            )
            unknown = set(fields) - _COLUMNS["streamer_state"]
            if unknown:
                raise ValueError(f"unknown streamer_state columns: {sorted(unknown)}")
            assignments = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE streamer_state SET {assignments} WHERE streamer_id = ?", (*fields.values(), streamer_id)
            )

    def delete_state(self, streamer_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM streamer_state WHERE streamer_id = ?", (streamer_id,))

    # ---------- 设置 ----------

    def get_settings(self) -> dict:
        with self._conn() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                out[r["key"]] = r["value"]
        return out

    def save_settings(self, data: dict) -> None:
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in data.items()],
            )
