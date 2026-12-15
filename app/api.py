"""HTTP API：本地界面用的增删改查，以及录像文件播放。只监听 127.0.0.1。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .ai_analysis import AnalysisError
from .douyin.client import USER_AGENT
from .douyin.errors import DouyinError
from .douyin.resolve import resolve_target
from .douyin.room import ROOM_URL, fetch_room, preview_stream_url
from .runtime import Runtime
from .scheduler import StreamerState
from .util import describe_windows, parse_hhmm, windows_from_rows
from .video_comments import fetch_video_comments, resolve_aweme_id

WEB_DIR = Path(__file__).resolve().parent / "web"
MEDIA_TYPES = {".mp4": "video/mp4", ".ts": "video/mp2t", ".flv": "video/x-flv"}


class ScheduleIn(BaseModel):
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1)
    start: str
    end: str
    hard_stop: bool = False


class StreamerCreate(BaseModel):
    url: str
    enabled: bool = True
    schedules: list[ScheduleIn] = []


class StreamerUpdate(BaseModel):
    enabled: bool | None = None
    nickname: str | None = None


class SchedulesIn(BaseModel):
    schedules: list[ScheduleIn]


class VideoCommentIn(BaseModel):
    url: str


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


def normalize_schedules(items: list[ScheduleIn]) -> list[dict]:
    """校验时段：HH:MM 格式，开始和结束不能相同。"""
    out = []
    for s in items:
        try:
            start, end = parse_hhmm(s.start), parse_hhmm(s.end)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        if start == end:
            raise HTTPException(422, "时段的开始和结束时间不能相同")
        out.append({"days": s.days, "start": f"{start:%H:%M}", "end": f"{end:%H:%M}", "hard_stop": s.hard_stop})
    return out


def create_app(rt: Runtime) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await rt.start()
        try:
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="抖音直播定时录制", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def same_origin_guard(request: Request, call_next):
        """浏览器里的其他网页不能向本地服务发修改请求（防跨站请求）。"""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"detail": "拒绝跨站请求"}, status_code=403)
        return await call_next(request)

    def get_streamer(streamer_id: int) -> dict:
        row = rt.db.get_streamer(streamer_id)
        if row is None:
            raise HTTPException(404, "主播不存在")
        return row

    def state_payload(st: StreamerState | None) -> dict | None:
        if st is None:
            return None
        return {
            "live_status": st.live_status,
            "title": st.title,
            "room_id": st.room_id,
            "user_count": st.user_count,
            "last_checked_at": st.last_checked_at,
            "last_error": st.last_error,
            "in_window": st.in_window,
            "auto_paused": bool(st.skip_room_id and st.skip_room_id == st.room_id),
            "auto_paused_reason": st.skip_reason if st.skip_room_id and st.skip_room_id == st.room_id else None,
            "next_check_at": st.next_check_at.isoformat(timespec="seconds") if st.next_check_at.year > 1 else None,
            "next_window_start": st.next_window_start.isoformat(timespec="minutes") if st.next_window_start else None,
        }

    def streamer_payload(row: dict) -> dict:
        schedules = rt.db.list_schedules(row["id"])
        session = rt.recorders.get(row["id"])
        return {
            "id": row["id"],
            "web_rid": row["web_rid"],
            "unique_id": row["unique_id"],
            "nickname": row["nickname"],
            "avatar_url": row["avatar_url"],
            "signature": row["signature"],
            "enabled": bool(row["enabled"]),
            "live_url": ROOM_URL.format(rid=row["web_rid"]),
            "schedules": [
                {
                    "days": [int(d) for d in s["days_of_week"].split(",") if d],
                    "start": s["start_time"],
                    "end": s["end_time"],
                    "hard_stop": bool(s["hard_stop"]),
                }
                for s in schedules
            ],
            "schedule_text": describe_windows(windows_from_rows(schedules)),
            "state": state_payload(rt.scheduler.state_of(row["id"])),
            "recording": session.snapshot() if session else None,
        }

    def recording_payload(rec: dict) -> dict:
        path = Path(rec["file_path"]) if rec.get("file_path") else None
        exists = bool(path and path.exists())
        return {
            **{k: v for k, v in rec.items() if k != "parts"},
            "ai_status": rec.get("ai_status") or "none",
            "ai_error": rec.get("ai_error"),
            "file_exists": exists,
            "filename": path.name if path else None,
            "url": f"/api/recordings/{rec['id']}/file" if exists else None,
        }

    # ---------- 健康检查 ----------

    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__}

    # ---------- 主播 ----------

    @app.get("/api/streamers")
    async def list_streamers():
        return [streamer_payload(row) for row in rt.db.list_streamers()]

    @app.post("/api/streamers", status_code=201)
    async def create_streamer(body: StreamerCreate):
        try:
            target = await resolve_target(rt.client, body.url)
        except (ValueError, DouyinError) as e:
            raise HTTPException(400, str(e)) from e
        if rt.db.find_streamer(target.web_rid):
            raise HTTPException(409, "这个主播已经在监控列表里了")
        schedules = normalize_schedules(body.schedules)
        streamer_id = rt.db.create_streamer(
            web_rid=target.web_rid,
            sec_uid=target.sec_uid,
            unique_id=target.unique_id,
            nickname=target.nickname,
            avatar_url=target.avatar_url,
            signature=target.signature,
            enabled=int(body.enabled),
            created_at=datetime.now().isoformat(timespec="seconds"),
        )
        rt.db.replace_schedules(streamer_id, schedules)
        rt.scheduler.reload()
        await rt.scheduler.check(get_streamer(streamer_id), auto_start=False)  # 只查状态，不顺手开录
        rt.scheduler.mark_added(streamer_id)  # 刚添加时当前这场直播不自动录，留给用户决定
        return streamer_payload(get_streamer(streamer_id))

    @app.patch("/api/streamers/{streamer_id}")
    async def update_streamer(streamer_id: int, body: StreamerUpdate):
        get_streamer(streamer_id)
        fields = {}
        if body.enabled is not None:
            fields["enabled"] = int(body.enabled)
        if body.nickname is not None and body.nickname.strip():
            fields["nickname"] = body.nickname.strip()[:40]
        if fields:
            rt.db.update_streamer(streamer_id, **fields)
            rt.scheduler.reload()
        if body.enabled is False and rt.recorders.get(streamer_id) is not None:
            await rt.recorders.stop(streamer_id)
        return streamer_payload(get_streamer(streamer_id))

    @app.delete("/api/streamers/{streamer_id}")
    async def delete_streamer(streamer_id: int):
        get_streamer(streamer_id)
        if rt.recorders.get(streamer_id) is not None:
            await rt.recorders.stop(streamer_id)
        rt.db.delete_streamer(streamer_id)
        rt.scheduler.forget(streamer_id)
        return {"ok": True}

    @app.put("/api/streamers/{streamer_id}/schedules")
    async def replace_schedules(streamer_id: int, body: SchedulesIn):
        get_streamer(streamer_id)
        rt.db.replace_schedules(streamer_id, normalize_schedules(body.schedules))
        rt.scheduler.reload()
        return streamer_payload(get_streamer(streamer_id))

    @app.post("/api/streamers/{streamer_id}/check")
    async def check_streamer(streamer_id: int):
        await rt.scheduler.check(get_streamer(streamer_id), auto_start=False)
        return streamer_payload(get_streamer(streamer_id))

    @app.post("/api/streamers/{streamer_id}/record")
    async def record_now(streamer_id: int):
        row = get_streamer(streamer_id)
        try:
            room = await rt.scheduler.record_now(row)
        except (DouyinError, ValueError, RuntimeError) as e:
            raise HTTPException(502, f"获取直播状态失败：{e}") from e
        if not room.is_recordable:
            raise HTTPException(409, "当前没有开播")
        return streamer_payload(get_streamer(row["id"]))

    @app.delete("/api/streamers/{streamer_id}/record")
    async def stop_recording(streamer_id: int):
        get_streamer(streamer_id)
        if not await rt.scheduler.manual_stop(streamer_id):
            raise HTTPException(404, "这个主播当前没有在录制")
        return streamer_payload(get_streamer(streamer_id))

    @app.post("/api/streamers/{streamer_id}/resume")
    async def resume_streamer(streamer_id: int):
        """手动停止后恢复自动录制：清掉暂停标记并立刻检查一次。"""
        row = get_streamer(streamer_id)
        await rt.scheduler.resume(row)
        return streamer_payload(get_streamer(row["id"]))

    @app.get("/api/recordings")
    async def list_recordings(limit: int = 100, status: str | None = None):
        return [recording_payload(r) for r in rt.db.list_recordings(limit=min(limit, 500), status=status)]

    @app.get("/api/streamers/{streamer_id}/live.flv")
    async def live_preview(streamer_id: int):
        """把主播的低码率直播流转发成本地 FLV，供界面实时观看（不落盘）。"""
        row = get_streamer(streamer_id)
        try:
            room = await fetch_room(rt.client, row["web_rid"])
        except DouyinError as e:
            raise HTTPException(409, str(e)) from e
        if not room.is_recordable:
            raise HTTPException(409, "当前没有开播")
        url = preview_stream_url(room)
        if not url:
            raise HTTPException(409, "拿不到直播流地址")
        client = rt.client.stream_client()
        request = client.build_request(
            "GET", url, headers={"User-Agent": USER_AGENT, "Referer": "https://live.douyin.com/"}
        )
        try:
            upstream = await client.send(request, stream=True)
        except httpx.HTTPError as e:
            await client.aclose()
            raise HTTPException(502, f"连接直播流出错：{e.__class__.__name__}") from e
        if upstream.status_code != 200:
            status = upstream.status_code
            await upstream.aclose()
            await client.aclose()
            raise HTTPException(502, f"直播流返回 HTTP {status}")

        async def body():
            try:
                async for chunk in upstream.aiter_bytes(65536):
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(
            body(),
            media_type="video/x-flv",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/recordings/{recording_id}/file")
    async def recording_file(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        path = Path(rec["file_path"]) if rec and rec.get("file_path") else None
        if path is None or not path.exists():
            raise HTTPException(404, "录像文件不存在")
        return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix, "application/octet-stream"))

    @app.get("/api/recordings/{recording_id}/ai")
    async def get_recording_ai(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        report = rt.db.get_ai_report(recording_id)
        transcript = rt.db.get_transcript(recording_id)
        return {
            "status": rec.get("ai_status") or "none",
            "error": rec.get("ai_error"),
            "progress": int(rec.get("ai_progress") or 0),
            "stage": rec.get("ai_stage") or "",
            "report": report,
            "transcript": {
                "engine": transcript.get("engine"),
                "duration_sec": transcript.get("duration_sec"),
                "segment_count": len(transcript.get("segments") or []),
            } if transcript else None,
            "questions": rt.db.list_recording_questions(recording_id),
        }

    @app.post("/api/recordings/{recording_id}/ask")
    async def ask_recording(recording_id: int, body: AskIn):
        if rt.db.get_recording(recording_id) is None:
            raise HTTPException(404, "录像记录不存在")
        try:
            return await rt.analysis.ask(recording_id, body.question)
        except AnalysisError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:
            raise HTTPException(502, f"提问失败：{e}") from e

    @app.post("/api/recordings/{recording_id}/analyze")
    async def analyze_recording(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        if rec.get("status") == "recording":
            raise HTTPException(409, "这段录像还在录制中")
        if not rec.get("file_path") or not Path(rec["file_path"]).exists():
            raise HTTPException(400, "录像文件不存在，无法分析")
        if not rt.db.queue_ai(recording_id):
            raise HTTPException(400, "无法加入分析队列")
        return recording_payload(rt.db.get_recording(recording_id))

    @app.get("/api/knowledge")
    async def knowledge(q: str = ""):
        rows = rt.db.knowledge(q, limit=1000)
        groups: dict[str, dict] = {}
        for row in rows:
            key = row.get("question_key") or row.get("question") or ""
            item = groups.get(key)
            if item is None:
                item = groups[key] = {
                    "key": key,
                    "question": row.get("question") or "",
                    "count": 0,
                    "status": row.get("status") or "unanswered",
                    "answer": "",
                    "answer_quote": "",
                    "confidence": 0.0,
                    "askers": [],
                    "sources": [],
                    "latest_at": row.get("created_at") or "",
                }
            item["count"] += 1
            # 取最近一次已回答的内容作为代表回答
            if row.get("status") != "unanswered" and row.get("answer"):
                item["answer"] = row.get("answer") or ""
                item["answer_quote"] = row.get("answer_quote") or ""
                item["status"] = row.get("status") or "answered"
                item["confidence"] = max(item["confidence"], float(row.get("confidence") or 0))
            for nick in row.get("askers") or []:
                if nick not in item["askers"]:
                    item["askers"].append(nick)
            rid = row.get("recording_id")
            if rid and not any(s["recording_id"] == rid for s in item["sources"]):
                item["sources"].append({
                    "recording_id": rid,
                    "title": row.get("recording_title") or "",
                    "started_at": row.get("recording_started_at") or "",
                    "streamer_name": row.get("streamer_name") or "",
                })
        result = sorted(groups.values(), key=lambda x: (-x["count"], x["latest_at"]))
        return result[:200]

    @app.post("/api/video-comments/fetch")
    async def fetch_video_comments_endpoint(body: VideoCommentIn):
        try:
            aweme_id = await resolve_aweme_id(rt.client, body.url)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        try:
            comments = await fetch_video_comments(rt.client, aweme_id)
        except ValueError as e:
            raise HTTPException(502, str(e)) from e
        added = rt.db.save_video_comments(aweme_id, comments)
        return {"aweme_id": aweme_id, "fetched": len(comments), "added": added}

    @app.get("/api/video-comments")
    async def list_video_comments(q: str = ""):
        return rt.db.list_video_comments(q, limit=500)

    @app.delete("/api/recordings/{recording_id}")
    async def delete_recording(recording_id: int, delete_file: bool = False):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        if rec["status"] == "recording" and rec.get("streamer_id") in rt.recorders.sessions:
            raise HTTPException(409, "这段录像还在进行中，先停止录制")
        rt.db.delete_recording(recording_id)
        removed = 0
        if delete_file:
            # 转封装后 parts 只剩最终文件；没转封装时 parts 是各分片
            paths = [Path(p) for p in {*(rec.get("parts") or []), rec.get("file_path") or ""} if p]
            for path in paths:
                if path.exists():
                    path.unlink()
                    removed += 1
            for folder in {p.parent for p in paths}:
                if folder.exists() and not any(folder.iterdir()):
                    folder.rmdir()
        return {"ok": True, "removed_files": removed}

    # ---------- 设置 ----------

    @app.get("/api/settings")
    async def get_settings():
        info = rt.settings.all()
        ffmpeg = rt.settings.ffmpeg
        return {
            **info,
            "ffmpeg_resolved": ffmpeg,
            "ffmpeg_ok": Path(ffmpeg).exists(),
            "output_dir_resolved": str(rt.settings.output_dir()),
        }

    @app.put("/api/settings")
    async def update_settings(body: dict):
        try:
            rt.settings.update(body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        rt.apply_settings()
        return await get_settings()

    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app
