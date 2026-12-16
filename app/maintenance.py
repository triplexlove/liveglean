"""自动清理到期视频文件：删文件释放磁盘，但保留录像记录、转写、笔记和问答文字。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from pathlib import Path

from .db import Database
from .settings import Settings

log = logging.getLogger("douyin.retention")


def recording_file_paths(rec: dict) -> list[Path]:
    """一条录像记录关联的视频文件（最终文件 + 未合并/保留的分片）。"""
    paths: list[Path] = []
    seen: set[str] = set()
    for item in [*(rec.get("parts") or []), rec.get("file_path") or ""]:
        if isinstance(item, dict):
            raw = item.get("path") or ""
        else:
            raw = str(item or "")
        raw = raw.strip()
        if not raw or raw in seen:
            continue
        seen.add(raw)
        paths.append(Path(raw))
    return paths


def delete_video_files(rec: dict, output_dir: Path | None = None) -> tuple[int, int]:
    """删除记录关联的视频文件，返回 (删除文件数, 释放字节数)。只清理 output_dir 下的空目录。"""
    removed = 0
    freed = 0
    paths = recording_file_paths(rec)
    for path in paths:
        try:
            if not path.exists() or not path.is_file():
                continue
            size = path.stat().st_size
            path.unlink()
            removed += 1
            freed += int(size)
        except OSError as e:
            log.warning("删除视频文件失败 %s：%s", path, e)
    if output_dir is not None and paths:
        try:
            out = output_dir.resolve()
            for folder in {p.parent for p in paths}:
                cur = folder.resolve()
                if out not in cur.parents and cur != out:
                    continue
                while cur != out and cur.exists() and not any(cur.iterdir()):
                    cur.rmdir()
                    cur = cur.parent
        except OSError:
            pass
    return removed, freed


def cutoff_date(days: int, now: datetime | None = None) -> str:
    days = max(1, int(days or 30))
    return ((now or datetime.now()) - timedelta(days=days)).strftime("%Y-%m-%d")


class RetentionManager:
    """默认开启：每天 / 服务启动后清理超过 retention_days 的视频文件。

    只删视频文件及分片，保留录像记录本身和转写/AI 笔记/问答文字，方便继续搜索学习。
    录制中的记录，以及 AI 还在排队/转写/分析中的记录会被跳过。
    """

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        first = True
        while True:
            try:
                # 服务启动后先检查一次；之后每 30 分钟检查一次，每个自然日最多自动执行一次
                await asyncio.to_thread(self.run, first, False)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("自动清理任务异常")
            first = False
            await asyncio.sleep(1800)

    def _now(self, now: datetime | None = None) -> datetime:
        return now or datetime.now()

    def preview(self, days: int | None = None, now: datetime | None = None) -> dict:
        """预览按当前保留天数下一次会清理多少段、约多少字节（不删除任何东西）。"""
        days = int(days if days is not None else (self.settings.get("retention_days") or 30))
        cutoff = cutoff_date(days, now)
        count = 0
        total = 0
        for rec in self.db.list_retention_candidates(cutoff):
            paths = recording_file_paths(rec)
            if not paths:
                continue
            if paths:
                count += 1
                try:
                    actual = sum(p.stat().st_size for p in paths if p.exists())
                except OSError:
                    actual = 0
                total += int(actual or rec.get("size_bytes") or 0)
        return {"cutoff": cutoff, "pending_count": count, "pending_bytes": total}

    def run(self, force: bool = False, ignore_enabled: bool = False,
            now: datetime | None = None) -> dict:
        """执行清理。force=False 时每天最多自动执行一次；ignore_enabled=True 用于手动立即清理。"""
        moment = self._now(now)
        now_iso = moment.isoformat(timespec="seconds")
        if not ignore_enabled and not self.settings.get("retention_enabled"):
            return {"enabled": False, "skipped": True, "cleaned": 0, "freed_bytes": 0,
                    "files_removed": 0, "ran_at": now_iso, "cutoff": ""}
        last_at = str(self.settings.get("retention_last_at") or "")
        if not force and last_at[:10] == now_iso[:10]:
            return {"enabled": bool(self.settings.get("retention_enabled")), "skipped": True,
                    "cleaned": 0, "freed_bytes": 0, "files_removed": 0, "ran_at": last_at,
                    "cutoff": cutoff_date(int(self.settings.get("retention_days") or 30), moment)}
        days = max(1, min(3650, int(self.settings.get("retention_days") or 30)))
        cutoff = cutoff_date(days, moment)
        cleaned = 0
        files_removed = 0
        freed = 0
        skipped_no_file = 0
        for rec in self.db.list_retention_candidates(cutoff):
            paths = recording_file_paths(rec)
            if not paths:
                skipped_no_file += 1
                continue
            removed, released = delete_video_files(rec, self.settings.output_dir())
            # 如果还有残留文件（例如权限问题），保留记录路径，下次重试
            if any(p.exists() for p in paths):
                log.warning("视频清理未完成，稍后重试：录像 #%s", rec.get("id"))
                continue
            original_size = max(
                int(rec.get("original_size_bytes") or 0),
                int(rec.get("size_bytes") or 0),
                int(released or 0),
            )
            self.db.mark_video_cleaned(int(rec["id"]), now_iso, original_size)
            cleaned += 1
            files_removed += removed
            freed += int(released)
        self.settings.set_internal({
            "retention_last_at": now_iso,
            "retention_last_freed_bytes": int(freed),
            "retention_last_cleaned_count": int(cleaned),
        })
        if cleaned or skipped_no_file:
            log.info("自动清理视频：清理 %d 段，释放 %d 字节，跳过无视频记录 %d 条（保留 %d 天）",
                     cleaned, freed, skipped_no_file, days)
        return {
            "enabled": bool(self.settings.get("retention_enabled")),
            "skipped": False,
            "cleaned": cleaned,
            "freed_bytes": int(freed),
            "files_removed": int(files_removed),
            "ran_at": now_iso,
            "cutoff": cutoff,
            "skipped_no_file": skipped_no_file,
        }
