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
    duration_sec  REAL NOT NULL DEFAULT 0,
    ai_status     TEXT NOT NULL DEFAULT 'none',  -- none | queued | transcribing | analyzing | completed | failed
    ai_error      TEXT,
    ai_progress   INTEGER NOT NULL DEFAULT 0,
    ai_stage      TEXT NOT NULL DEFAULT '',
    video_cleaned_at    TEXT NOT NULL DEFAULT '',  -- 非空表示视频文件已按保留策略清理，笔记/转写仍保留
    original_size_bytes INTEGER NOT NULL DEFAULT 0  -- 清理前的视频大小（用于展示）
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
CREATE TABLE IF NOT EXISTS transcripts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER UNIQUE REFERENCES recordings(id) ON DELETE CASCADE,
    engine       TEXT NOT NULL DEFAULT '',
    language     TEXT NOT NULL DEFAULT 'zh',
    duration_sec REAL NOT NULL DEFAULT 0,
    segments     TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    streamer_id  INTEGER,
    t_sec        REAL NOT NULL DEFAULT 0,
    nickname     TEXT NOT NULL DEFAULT '',
    text         TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL DEFAULT 'chat',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_recording ON chat_messages(recording_id);
CREATE TABLE IF NOT EXISTS ai_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER UNIQUE REFERENCES recordings(id) ON DELETE CASCADE,
    summary      TEXT NOT NULL DEFAULT '',
    topics       TEXT NOT NULL DEFAULT '[]',
    key_points   TEXT NOT NULL DEFAULT '[]',
    model        TEXT NOT NULL DEFAULT '',
    engine       TEXT NOT NULL DEFAULT '',
    usage        TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qa_pairs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER REFERENCES recordings(id) ON DELETE CASCADE,
    streamer_id  INTEGER,
    question     TEXT NOT NULL DEFAULT '',
    question_key TEXT NOT NULL DEFAULT '',
    answer       TEXT NOT NULL DEFAULT '',
    answer_quote TEXT NOT NULL DEFAULT '',
    asked_at     REAL NOT NULL DEFAULT 0,
    answered_at  REAL NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'unanswered',
    confidence   REAL NOT NULL DEFAULT 0,
    askers       TEXT NOT NULL DEFAULT '[]',
    verified     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qa_recording ON qa_pairs(recording_id);
CREATE INDEX IF NOT EXISTS idx_qa_key ON qa_pairs(question_key);
CREATE TABLE IF NOT EXISTS video_comments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    aweme_id    TEXT NOT NULL,
    cid         TEXT NOT NULL UNIQUE,
    nickname    TEXT NOT NULL DEFAULT '',
    text        TEXT NOT NULL DEFAULT '',
    digg_count  INTEGER NOT NULL DEFAULT 0,
    ip_label    TEXT NOT NULL DEFAULT '',
    create_time INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_video_comments_aweme ON video_comments(aweme_id);
CREATE TABLE IF NOT EXISTS recording_questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER NOT NULL REFERENCES recordings(id) ON DELETE CASCADE,
    question     TEXT NOT NULL,
    answer       TEXT NOT NULL DEFAULT '',
    citations    TEXT NOT NULL DEFAULT '[]',
    confidence   REAL NOT NULL DEFAULT 0,
    found        INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recording_questions_recording ON recording_questions(recording_id);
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
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """给旧数据库补新增的列。"""
        additions = {
            "recordings": {
                "ai_status": "TEXT NOT NULL DEFAULT 'none'",
                "ai_error": "TEXT",
                "ai_progress": "INTEGER NOT NULL DEFAULT 0",
                "ai_stage": "TEXT NOT NULL DEFAULT ''",
                "video_cleaned_at": "TEXT NOT NULL DEFAULT ''",
                "original_size_bytes": "INTEGER NOT NULL DEFAULT 0",
            }
        }
        for table, cols in additions.items():
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            for name, decl in cols.items():
                if name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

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

    def recording_start_times(self, streamer_id: int, limit: int = 12) -> list[str]:
        """该主播最近几次录像的开播时间（用于学习常开播时段，本地历史，不联网）。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT started_at FROM recordings WHERE streamer_id = ? AND started_at != '' "
                "ORDER BY started_at DESC LIMIT ?",
                (streamer_id, max(1, min(100, int(limit)))),
            ).fetchall()
        return [str(r["started_at"]) for r in rows]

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

    # ---------- 转写、弹幕、AI 报告 ----------

    def save_transcript(self, recording_id: int, engine: str, language: str, duration_sec: float, segments: list) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO transcripts (recording_id, engine, language, duration_sec, segments, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(recording_id) DO UPDATE SET "
                "engine = excluded.engine, language = excluded.language, duration_sec = excluded.duration_sec, "
                "segments = excluded.segments, created_at = excluded.created_at",
                (recording_id, engine, language, float(duration_sec), json.dumps(segments, ensure_ascii=False),
                 datetime.now().isoformat(timespec="seconds")),
            )

    def get_transcript(self, recording_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM transcripts WHERE recording_id = ?", (recording_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["segments"] = json.loads(data.get("segments") or "[]")
        except ValueError:
            data["segments"] = []
        return data

    def add_chat_message(self, recording_id: int, streamer_id: int | None, t_sec: float,
                         nickname: str, text: str, kind: str = "chat") -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_messages (recording_id, streamer_id, t_sec, nickname, text, kind, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (recording_id, streamer_id, float(t_sec), nickname, text, kind,
                 datetime.now().isoformat(timespec="seconds")),
            )

    def list_chat_messages(self, recording_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE recording_id = ? ORDER BY t_sec, id", (recording_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_chat_messages(self, recording_id: int) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM chat_messages WHERE recording_id = ?", (recording_id,))

    def set_ai_status(self, recording_id: int, status: str, error: str | None = None,
                      progress: int | None = None, stage: str | None = None) -> None:
        fields = ["ai_status = ?", "ai_error = ?"]
        params: list = [status, error]
        if progress is not None:
            fields.append("ai_progress = ?")
            params.append(max(0, min(100, int(progress))))
        if stage is not None:
            fields.append("ai_stage = ?")
            params.append(stage)
        params.append(recording_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE recordings SET {', '.join(fields)} WHERE id = ?", params)

    def set_ai_progress(self, recording_id: int, progress: int, stage: str | None = None) -> None:
        with self._conn() as conn:
            if stage is None:
                conn.execute("UPDATE recordings SET ai_progress = ? WHERE id = ?",
                             (max(0, min(100, int(progress))), recording_id))
            else:
                conn.execute("UPDATE recordings SET ai_progress = ?, ai_stage = ? WHERE id = ?",
                             (max(0, min(100, int(progress))), stage, recording_id))

    def queue_ai(self, recording_id: int) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE recordings SET ai_status = 'queued', ai_error = NULL, ai_progress = 0, ai_stage = '排队中' "
                "WHERE id = ? AND status != 'recording' AND file_path IS NOT NULL",
                (recording_id,),
            )
            return cur.rowcount > 0

    def next_queued_ai(self) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE ai_status = 'queued' ORDER BY id LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def reset_interrupted_ai(self) -> int:
        """服务重启后，把上次没跑完的分析重新排队。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE recordings SET ai_status = 'queued', ai_progress = 0, ai_stage = '排队中' "
                "WHERE ai_status IN ('transcribing', 'analyzing')"
            )
            return cur.rowcount

    def save_ai_report(self, recording_id: int, streamer_id: int | None, summary: str, topics: list,
                       key_points: list, model: str, engine: str, usage: dict, qa: list) -> int:
        from .util import normalize_question

        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            conn.execute("DELETE FROM ai_reports WHERE recording_id = ?", (recording_id,))
            conn.execute("DELETE FROM qa_pairs WHERE recording_id = ?", (recording_id,))
            cur = conn.execute(
                "INSERT INTO ai_reports (recording_id, summary, topics, key_points, model, engine, usage, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (recording_id, summary, json.dumps(topics, ensure_ascii=False),
                 json.dumps(key_points, ensure_ascii=False), model, engine,
                 json.dumps(usage or {}, ensure_ascii=False), now),
            )
            for item in qa:
                conn.execute(
                    "INSERT INTO qa_pairs (recording_id, streamer_id, question, question_key, answer, answer_quote, "
                    "asked_at, answered_at, status, confidence, askers, verified, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        recording_id, streamer_id,
                        str(item.get("question") or "").strip(),
                        normalize_question(str(item.get("question") or "")),
                        str(item.get("answer") or "").strip(),
                        str(item.get("answer_quote") or "").strip(),
                        float(item.get("asked_at") or 0),
                        float(item.get("answered_at") or 0),
                        str(item.get("status") or "unanswered"),
                        float(item.get("confidence") or 0),
                        json.dumps(item.get("askers") or [], ensure_ascii=False),
                        1 if item.get("verified") else 0,
                        now,
                    ),
                )
            return int(cur.lastrowid)

    def get_ai_report(self, recording_id: int) -> dict | None:
        with self._conn() as conn:
            report = conn.execute(
                "SELECT * FROM ai_reports WHERE recording_id = ?", (recording_id,)
            ).fetchone()
            if report is None:
                return None
            qa_rows = conn.execute(
                "SELECT * FROM qa_pairs WHERE recording_id = ? ORDER BY asked_at, id", (recording_id,)
            ).fetchall()
        data = dict(report)
        for key, default in (("topics", []), ("key_points", []), ("usage", {})):
            try:
                data[key] = json.loads(data.get(key) or "null") or default
            except ValueError:
                data[key] = default
        qa = []
        for row in qa_rows:
            item = dict(row)
            try:
                item["askers"] = json.loads(item.get("askers") or "[]")
            except ValueError:
                item["askers"] = []
            item["verified"] = bool(item.get("verified"))
            qa.append(item)
        data["qa"] = qa
        return data

    def knowledge(self, query: str = "", limit: int = 500) -> list[dict]:
        """所有已抽取的问答，附带所属录像标题，供知识库聚合。"""
        like = f"%{query.strip()}%"
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT q.*, r.title AS recording_title, r.started_at AS recording_started_at, "
                "r.streamer_name AS streamer_name "
                "FROM qa_pairs q LEFT JOIN recordings r ON r.id = q.recording_id "
                "WHERE q.question != '' AND (? = '' OR q.question LIKE ? OR q.answer LIKE ? OR q.answer_quote LIKE ?) "
                "ORDER BY q.id DESC LIMIT ?",
                (query.strip(), like, like, like, limit),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["askers"] = json.loads(item.get("askers") or "[]")
            except ValueError:
                item["askers"] = []
            out.append(item)
        return out


    # ---------- 视频作品评论 ----------

    def save_video_comments(self, aweme_id: str, comments: list[dict]) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        added = 0
        with self._conn() as conn:
            for c in comments:
                cid = str(c.get("cid") or "").strip()
                text = str(c.get("text") or "").strip()
                if not cid or not text:
                    continue
                cur = conn.execute(
                    "INSERT OR IGNORE INTO video_comments "
                    "(aweme_id, cid, nickname, text, digg_count, ip_label, create_time, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(aweme_id), cid, str(c.get("nickname") or "").strip(), text,
                        int(c.get("digg_count") or 0), str(c.get("ip_label") or "").strip(),
                        int(c.get("create_time") or 0), now,
                    ),
                )
                added += cur.rowcount
        return added

    def list_video_comments(self, query: str = "", limit: int = 500) -> list[dict]:
        like = f"%{query.strip()}%"
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM video_comments WHERE (? = '' OR text LIKE ? OR nickname LIKE ? OR aweme_id LIKE ?) "
                "ORDER BY aweme_id DESC, digg_count DESC, id DESC LIMIT ?",
                (query.strip(), like, like, like, limit),
            ).fetchall()
        return [dict(r) for r in rows]


    # ---------- 向录屏提问 ----------

    def save_recording_question(self, recording_id: int, question: str, answer: str,
                                citations: list, confidence: float, found: bool) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO recording_questions (recording_id, question, answer, citations, confidence, found, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (recording_id, question, answer, json.dumps(citations or [], ensure_ascii=False),
                 float(confidence or 0), 1 if found else 0, now),
            )
            return int(cur.lastrowid)

    def list_recording_questions(self, recording_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM recording_questions WHERE recording_id = ? ORDER BY id DESC", (recording_id,)
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                item["citations"] = json.loads(item.get("citations") or "[]")
            except ValueError:
                item["citations"] = []
            item["found"] = bool(item.get("found"))
            out.append(item)
        return out

    # ---------- 资源库分页、筛选与存储统计 ----------

    def query_recordings(self, q: str = "", streamer_id: int | None = None, ai_status: str = "",
                         rec_status: str = "", date_from: str = "", date_to: str = "",
                         sort: str = "newest", limit: int = 20, offset: int = 0) -> tuple[list[dict], int]:
        where: list[str] = []
        params: list = []
        if rec_status == "recording":
            where.append("r.status = 'recording'")
        elif rec_status == "finished":
            where.append("r.status != 'recording'")
        if streamer_id is not None:
            where.append("r.streamer_id = ?")
            params.append(int(streamer_id))
        if ai_status == "running":
            where.append("r.ai_status IN ('queued','transcribing','analyzing')")
        elif ai_status:
            where.append("r.ai_status = ?")
            params.append(ai_status)
        if date_from:
            where.append("substr(r.started_at, 1, 10) >= ?")
            params.append(date_from[:10])
        if date_to:
            where.append("substr(r.started_at, 1, 10) <= ?")
            params.append(date_to[:10])
        text = (q or "").strip()
        if text:
            like = f"%{text}%"
            where.append(
                "(r.title LIKE ? OR r.streamer_name LIKE ? "
                "OR EXISTS (SELECT 1 FROM ai_reports ar WHERE ar.recording_id = r.id "
                "AND (ar.summary LIKE ? OR ar.key_points LIKE ?)) "
                "OR EXISTS (SELECT 1 FROM qa_pairs qp WHERE qp.recording_id = r.id "
                "AND (qp.question LIKE ? OR qp.answer LIKE ? OR qp.answer_quote LIKE ?)) "
                "OR EXISTS (SELECT 1 FROM recording_questions rq WHERE rq.recording_id = r.id "
                "AND (rq.question LIKE ? OR rq.answer LIKE ?)) "
                "OR EXISTS (SELECT 1 FROM transcripts tr WHERE tr.recording_id = r.id AND tr.segments LIKE ?))"
            )
            params.extend([like] * 10)
        order = {
            "oldest": "r.started_at ASC, r.id ASC",
            "duration": "r.duration_sec DESC, r.id DESC",
            "size": "r.size_bytes DESC, r.id DESC",
            "newest": "r.started_at DESC, r.id DESC",
        }.get(sort, "r.started_at DESC, r.id DESC")
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        limit = max(1, min(100, int(limit)))
        offset = max(0, int(offset))
        with self._conn() as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM recordings r {clause}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT r.* FROM recordings r {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return [self._recording(r) for r in rows], total

    def storage_summary(self) -> dict:
        with self._conn() as conn:
            total = conn.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(size_bytes), 0) b FROM recordings WHERE status != 'recording'"
            ).fetchone()
            by = conn.execute(
                "SELECT streamer_name, COUNT(*) c, COALESCE(SUM(size_bytes), 0) b "
                "FROM recordings WHERE status != 'recording' GROUP BY streamer_name ORDER BY b DESC"
            ).fetchall()
            failed = conn.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(size_bytes), 0) b FROM recordings WHERE status = 'failed'"
            ).fetchone()
            paths = conn.execute(
                "SELECT id, file_path FROM recordings WHERE status != 'recording' AND video_cleaned_at = '' "
                "AND file_path IS NOT NULL AND file_path != ''"
            ).fetchall()
            cleaned = conn.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(original_size_bytes), 0) b FROM recordings WHERE video_cleaned_at != ''"
            ).fetchone()
        missing = sum(1 for row in paths if not Path(row["file_path"]).exists())
        return {
            "count": int(total["c"]),
            "total_bytes": int(total["b"]),
            "by_streamer": [
                {"streamer_name": r["streamer_name"] or "未命名主播", "count": int(r["c"]), "bytes": int(r["b"])}
                for r in by
            ],
            "failed_count": int(failed["c"]),
            "failed_bytes": int(failed["b"]),
            "missing_count": missing,
            "cleaned_count": int(cleaned["c"]),
            "cleaned_bytes": int(cleaned["b"]),
        }

    def list_failed_recordings(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE status = 'failed' ORDER BY id DESC"
            ).fetchall()
        return [self._recording(r) for r in rows]

    def list_recordings_before(self, before_date: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE status != 'recording' AND substr(started_at, 1, 10) < ? ORDER BY id",
                (before_date[:10],),
            ).fetchall()
        return [self._recording(r) for r in rows]

    def get_transcript_segments(self, recording_id: int) -> list[dict]:
        transcript = self.get_transcript(recording_id)
        return transcript.get("segments", []) if transcript else []

    # ---------- 知识库检索范围、自动清理 ----------

    def knowledge_recordings(self, streamer_id: int | None = None, date_from: str = "",
                             date_to: str = "") -> list[dict]:
        """有转写或 AI 报告的已完成录像，供跨场知识库检索。"""
        where = ["r.status != 'recording'", "(t.id IS NOT NULL OR ar.id IS NOT NULL)"]
        params: list = []
        if streamer_id is not None:
            where.append("r.streamer_id = ?")
            params.append(int(streamer_id))
        if date_from:
            where.append("substr(r.started_at, 1, 10) >= ?")
            params.append(date_from[:10])
        if date_to:
            where.append("substr(r.started_at, 1, 10) <= ?")
            params.append(date_to[:10])
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT r.id, r.title, r.streamer_name, r.started_at, r.streamer_id, r.duration_sec "
                "FROM recordings r "
                "LEFT JOIN transcripts t ON t.recording_id = r.id "
                "LEFT JOIN ai_reports ar ON ar.recording_id = r.id "
                f"WHERE {' AND '.join(where)} ORDER BY r.started_at DESC, r.id DESC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_retention_candidates(self, before_date: str) -> list[dict]:
        """到期可自动清理视频文件的录像：非录制中、非 AI 排队/处理中、尚未清理过。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM recordings WHERE status != 'recording' AND video_cleaned_at = '' "
                "AND ai_status NOT IN ('queued', 'transcribing', 'analyzing') "
                "AND substr(started_at, 1, 10) < ? ORDER BY id",
                (before_date[:10],),
            ).fetchall()
        return [self._recording(r) for r in rows]

    def mark_video_cleaned(self, recording_id: int, cleaned_at: str, original_size_bytes: int) -> None:
        """只把到期视频文件标记为已清理：保留记录、转写、AI 笔记和问答文字。"""
        with self._conn() as conn:
            conn.execute(
                "UPDATE recordings SET video_cleaned_at = ?, original_size_bytes = ?, file_path = NULL, "
                "parts = '[]', size_bytes = 0 WHERE id = ? AND status != 'recording'",
                (cleaned_at, max(0, int(original_size_bytes or 0)), recording_id),
            )
