"""HTTP API：本地界面用的增删改查，以及录像文件播放。只监听 127.0.0.1。"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import shutil
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .ai_analysis import AnalysisError, fetch_ai_models, test_ai_connection
from .douyin.client import USER_AGENT
from .douyin.errors import DetectionLimited, DouyinError
from .douyin.resolve import resolve_target
from .diagnostics import repair_environment, run_diagnostics
from .douyin.room import ROOM_URL, fetch_room, preview_stream_url
from .exports import build_batch_zip, build_recording_markdown, export_recording_filename
from .finder import reveal_path
from .legacy_app import current_app_bundle, find_legacy_apps, remove_legacy_apps
from .recorder import friendly_recording_error
from .runtime import Runtime
from .scheduler import StreamerState
from .updater import UpdateError, check_for_update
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


class PruneIn(BaseModel):
    days: int = Field(ge=1, le=3650)


class AIModelsIn(BaseModel):
    base_url: str = ""
    api_key: str = ""


class AITestIn(AIModelsIn):
    model: str = ""


class KnowledgeAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    streamer_id: int | None = None
    date_from: str = ""
    date_to: str = ""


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

    app = FastAPI(title="拾播", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def same_origin_guard(request: Request, call_next):
        """浏览器里的其他网页不能向本地服务发修改请求（防跨站请求）。"""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host", ""):
                return JSONResponse({"detail": "拒绝跨站请求"}, status_code=403)
        response = await call_next(request)
        # 界面静态文件不做缓存：升级 App 后 WKWebView 必须立即拿到新版 HTML/JS/CSS
        if request.method in ("GET", "HEAD") and not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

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
        rec_error = rec.get("error")
        if rec_error:
            rec_error = friendly_recording_error(str(rec_error), saved=bool(rec.get("file_path") or rec.get("parts")))
        return {
            **{k: v for k, v in rec.items() if k != "parts"},
            "error": rec_error,
            "ai_status": rec.get("ai_status") or "none",
            "ai_error": rec.get("ai_error"),
            "video_cleaned": bool(rec.get("video_cleaned_at")),
            "file_exists": exists,
            "filename": path.name if path else None,
            "url": f"/api/recordings/{rec['id']}/file" if exists else None,
        }

    # ---------- 健康检查 ----------

    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__}

    @app.post("/api/ai/models")
    async def ai_models(body: AIModelsIn):
        base = (body.base_url or "").strip() or str(rt.settings.get("ai_base_url") or "")
        try:
            models = await fetch_ai_models(base, body.api_key)
        except AnalysisError as e:
            raise HTTPException(400, str(e)) from e
        return {"models": models, "base_url": base}

    @app.post("/api/ai/test")
    async def ai_test(body: AITestIn):
        base = (body.base_url or "").strip() or str(rt.settings.get("ai_base_url") or "")
        model = (body.model or "").strip() or str(rt.settings.get("ai_model") or "")
        try:
            result = await test_ai_connection(base, model, body.api_key)
        except AnalysisError as e:
            raise HTTPException(400, str(e)) from e
        return result

    # ---------- 应用更新检查 ----------

    @app.get("/api/update/check")
    async def update_check():
        try:
            return await check_for_update(rt.settings)
        except UpdateError as e:
            raise HTTPException(502, str(e)) from e

    # ---------- 环境检测与修复 ----------

    @app.get("/api/diagnostics")
    async def diagnostics(request: Request):
        port = request.url.port
        return await asyncio.to_thread(run_diagnostics, rt.db, rt.settings, port)

    @app.post("/api/diagnostics/repair")
    async def diagnostics_repair(request: Request):
        port = request.url.port
        repair = await asyncio.to_thread(repair_environment, rt.db, rt.settings)
        report = await asyncio.to_thread(run_diagnostics, rt.db, rt.settings, port)
        return {**report, "repaired": repair["actions"], "repair_errors": repair["errors"]}

    # ---------- 旧版 App 检测与移除（更名后的临时迁移辅助） ----------

    @app.get("/api/legacy-app")
    async def legacy_app_status():
        apps = await asyncio.to_thread(find_legacy_apps)
        current = current_app_bundle()
        return {"found": bool(apps), "apps": apps, "current_app": str(current) if current else None}

    @app.post("/api/legacy-app/remove")
    async def legacy_app_remove():
        return await asyncio.to_thread(remove_legacy_apps)

    # ---------- 主播 ----------

    @app.get("/api/streamers")
    async def list_streamers():
        return [streamer_payload(row) for row in rt.db.list_streamers()]

    @app.post("/api/streamers/check-all")
    async def check_all_streamers():
        """一键检测列表里的所有主播；只更新状态，绝不自动开始录制。全局并发由调度器限制。"""
        rows = rt.db.list_streamers()
        if not rows:
            return {"checked": 0, "live": 0, "errors": 0, "limited": 0}

        async def check_one(row: dict) -> StreamerState | None:
            try:
                return await rt.scheduler.check(row, auto_start=False)
            except Exception:
                return rt.scheduler.state_of(row["id"])

        states = [st for st in await asyncio.gather(*(check_one(r) for r in rows)) if st is not None]
        return {
            "checked": len(rows),
            "live": sum(1 for st in states if st.live_status == "live"),
            "errors": sum(1 for st in states if st.live_status == "error"),
            "limited": sum(1 for st in states if st.live_status == "limited"),
        }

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
        except DetectionLimited as e:
            raise HTTPException(429, str(e)) from e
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

    @app.get("/api/library/recordings")
    async def library_recordings(
        q: str = "", streamer_id: int | None = None, ai_status: str = "", rec_status: str = "",
        date_from: str = "", date_to: str = "", sort: str = "newest", limit: int = 20, offset: int = 0,
    ):
        """录像库分页列表：支持关键词、主播、日期、录制状态、AI 状态筛选与排序。"""
        limit = min(max(int(limit), 1), 100)
        offset = max(int(offset), 0)
        items, total = rt.db.query_recordings(
            q=q, streamer_id=streamer_id, ai_status=ai_status, rec_status=rec_status,
            date_from=date_from, date_to=date_to, sort=sort, limit=limit, offset=offset,
        )
        return {
            "items": [recording_payload(r) for r in items],
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + len(items) < total,
        }

    @app.get("/api/library/export-count")
    async def export_library_count():
        return {"count": len(rt.db.knowledge_recordings())}

    @app.get("/api/library/export.md")
    async def export_library_markdown(ids: str = ""):
        """批量导出已有 AI 笔记/转写的录像为 Markdown zip（不传 ids 导出全部）。"""
        id_list: list[int] = []
        if ids.strip():
            for part in ids.split(","):
                part = part.strip()
                if not part:
                    continue
                if not part.isdigit():
                    raise HTTPException(400, "录像 ID 格式不正确")
                id_list.append(int(part))
        try:
            data, count = build_batch_zip(rt.db, id_list or None)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        filename = f"douyin-notes-{datetime.now():%Y%m%d-%H%M}.zip"
        return Response(
            content=data, media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Export-Count": str(count)},
        )

    @app.post("/api/library/reveal")
    async def reveal_library_folder():
        """在访达中打开录像保存目录。"""
        folder = rt.settings.output_dir()
        if not folder.exists():
            raise HTTPException(404, "录像保存目录不存在")
        try:
            await asyncio.to_thread(reveal_path, folder, False)
        except RuntimeError as e:
            raise HTTPException(400, f"无法打开访达：{e}") from e
        return {"ok": True, "path": str(folder)}

    def remove_recording_record(rec: dict, delete_file: bool) -> int:
        """删除一条录像记录（及可选的文件），返回删掉的文件数。"""
        rt.db.delete_recording(rec["id"])
        removed = 0
        if delete_file:
            paths = [Path(p) for p in {*(rec.get("parts") or []), rec.get("file_path") or ""} if p]
            out = rt.settings.output_dir().resolve()
            for path in paths:
                try:
                    if path.exists():
                        path.unlink()
                        removed += 1
                except OSError:
                    pass
            for folder in {p.parent for p in paths}:
                try:
                    cur = folder.resolve()
                    # 只清理保存在录像目录下的空文件夹，避免误删别的目录
                    if out not in cur.parents and cur != out:
                        continue
                    while cur != out and cur.exists() and not any(cur.iterdir()):
                        cur.rmdir()
                        cur = cur.parent
                except OSError:
                    pass
        return removed

    @app.get("/api/storage")
    async def storage_summary():
        """录像存储总览：总占用、按主播统计、磁盘剩余空间。"""
        summary = rt.db.storage_summary()
        out = rt.settings.output_dir()
        disk_free = disk_total = None
        try:
            target = out if out.exists() else out.parent
            usage = shutil.disk_usage(target)
            disk_free, disk_total = usage.free, usage.total
        except OSError:
            pass
        preview = rt.retention.preview()
        retention = {
            "enabled": bool(rt.settings.get("retention_enabled")),
            "days": int(rt.settings.get("retention_days") or 30),
            "last_at": rt.settings.get("retention_last_at") or "",
            "last_freed_bytes": int(rt.settings.get("retention_last_freed_bytes") or 0),
            "last_cleaned_count": int(rt.settings.get("retention_last_cleaned_count") or 0),
            "pending_count": preview["pending_count"],
            "pending_bytes": preview["pending_bytes"],
        }
        return {
            **summary, "output_dir": str(out), "disk_free_bytes": disk_free,
            "disk_total_bytes": disk_total, "retention": retention,
        }

    @app.post("/api/maintenance/cleanup-failed")
    async def cleanup_failed():
        """清理失败的录像记录及残留文件。"""
        rows = rt.db.list_failed_recordings()
        bytes_removed = sum(int(r.get("size_bytes") or 0) for r in rows)
        for rec in rows:
            remove_recording_record(rec, delete_file=True)
        return {"removed": len(rows), "bytes": bytes_removed}

    @app.post("/api/maintenance/prune")
    async def prune_recordings(body: PruneIn):
        """手动清理 N 天之前的已结束录像（不会动录制中的记录）。"""
        cutoff = (datetime.now() - timedelta(days=body.days)).strftime("%Y-%m-%d")
        rows = rt.db.list_recordings_before(cutoff)
        bytes_removed = sum(int(r.get("size_bytes") or 0) for r in rows)
        for rec in rows:
            remove_recording_record(rec, delete_file=True)
        return {"removed": len(rows), "bytes": bytes_removed, "before": cutoff}

    @app.post("/api/maintenance/retention/run")
    async def run_retention_now():
        """立即执行一次到期视频清理（删除视频文件，保留笔记/转写文字）。"""
        result = await asyncio.to_thread(rt.retention.run, True, True)
        return result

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

    @app.get("/api/recordings/{recording_id}/export.md")
    async def export_recording_markdown(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        md = build_recording_markdown(rt.db, rec)
        if md is None:
            raise HTTPException(404, "这段录像还没有可导出的 AI 笔记或转写")
        filename = export_recording_filename(rec)
        quoted = quote(filename)
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename=\"recording-{recording_id}.md\"; filename*=UTF-8''{quoted}",
                "X-Export-Filename": quoted,
            },
        )

    @app.post("/api/recordings/{recording_id}/reveal")
    async def reveal_recording(recording_id: int):
        """在访达中定位录制的视频文件；已清理或不存在时返回错误。"""
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        candidates = [rec.get("file_path"), *(rec.get("parts") or [])]
        target: Path | None = None
        for raw in candidates:
            if isinstance(raw, dict):
                raw = raw.get("path")
            if raw and Path(str(raw)).exists():
                target = Path(str(raw))
                break
        if target is None:
            if rec.get("video_cleaned_at"):
                raise HTTPException(404, "视频文件已按保留策略清理，无法在访达中显示")
            raise HTTPException(404, "录像文件不存在或已被移走")
        try:
            await asyncio.to_thread(reveal_path, target, True)
        except RuntimeError as e:
            raise HTTPException(400, f"无法打开访达：{e}") from e
        return {"ok": True, "path": str(target)}

    @app.get("/api/recordings/{recording_id}/ai")
    async def get_recording_ai(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        report = rt.db.get_ai_report(recording_id)
        transcript = rt.db.get_transcript(recording_id)
        return {
            "recording": recording_payload(rec),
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

    @app.get("/api/recordings/{recording_id}/transcript")
    async def get_recording_transcript(recording_id: int):
        rec = rt.db.get_recording(recording_id)
        if rec is None:
            raise HTTPException(404, "录像记录不存在")
        transcript = rt.db.get_transcript(recording_id)
        return {
            "segments": transcript.get("segments") or [] if transcript else [],
            "engine": transcript.get("engine") if transcript else None,
            "duration_sec": transcript.get("duration_sec") if transcript else None,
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
        if not rt.settings.get("ai_enabled"):
            raise HTTPException(409, "AI 学习笔记还没有启用，请先到「设置 → AI 学习」里启用并配置")
        if not str(rt.settings.get("ai_base_url") or "").strip() or not str(rt.settings.get("ai_model") or "").strip():
            raise HTTPException(409, "AI 接口还没配置完整，请先到「设置 → AI 学习」里填写接口地址和模型")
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

    @app.post("/api/knowledge/ask")
    async def ask_knowledge(body: KnowledgeAskIn):
        """跨场知识库提问：默认全部已完成录像，可按主播/日期筛选，回答带可点击来源。"""
        try:
            return await rt.analysis.ask_knowledge(
                body.question, streamer_id=body.streamer_id,
                date_from=body.date_from.strip(), date_to=body.date_to.strip(),
            )
        except AnalysisError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:
            raise HTTPException(502, f"跨场提问失败：{e}") from e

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
        removed = remove_recording_record(rec, delete_file=delete_file)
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
            "app_version": __version__,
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
