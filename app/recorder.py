"""ffmpeg 录制：一个直播场次对应一个 RecordingSession，断流后重新取流地址续录。"""
from __future__ import annotations

import asyncio
import logging
import shutil
import signal
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .douyin.client import USER_AGENT, child_env
from .douyin.room import RoomInfo, fetch_room
from .notify import notify
from .util import fmt_duration, parse_out_time, sanitize_filename

log = logging.getLogger("douyin.recorder")

FAST_FAIL_SEC = 20  # 分片存活不到这么久且异常退出，算一次快速失败
MAX_FAST_FAILURES = 8  # 连续快速失败这么多次才放弃这一场（连接超时场景约多等几分钟）
RECHECK_ATTEMPTS = 3  # 断流后确认开播状态的重试次数
RECHECK_DELAY = 4
RESTART_DELAY = 3
MAX_RESTART_DELAY = 30  # 快速失败重连的等待上限
STOP_GRACE_SEC = 15  # 停止时给 ffmpeg 收尾写文件的时间
REMUX_TIMEOUT_SEC = 1800

# 把竖屏/横屏统一限制在短边 720，帧率降到 30，明显减小体积
SCALE_FILTER = (
    "scale=w='if(gt(iw,ih),min(1280,iw),min(720,iw))':"
    "h='if(gt(iw,ih),min(720,ih),min(1280,ih))':"
    "force_original_aspect_ratio=decrease:force_divisible_by=2,fps=30"
)


def friendly_recording_error(raw: str, *, saved: bool = True) -> str:
    """把 ffmpeg/网络的原始报错转成非技术用户能看懂的中文提示；原始细节只写日志。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.startswith(("直播画面连接超时", "直播画面连续连接失败", "直播地址已失效", "网络中断", "磁盘空间不足")):
        return text
    low = text.lower()
    timeout_keywords = (
        "connection to tcp://", "operation timed out", "connection timed out", "timed out",
        "network is unreachable", "connection refused", "no route to host",
    )
    expired_keywords = ("403", "401", "forbidden", "unauthorized", "404", "not found")
    if "反复无法拉流" in text or any(k in low for k in timeout_keywords + expired_keywords + (
        "failed to resolve", "name or service not known", "connection reset by peer", "broken pipe",
    )):
        if any(k in low for k in timeout_keywords):
            if saved:
                return "直播画面连接超时：抖音视频服务器暂时连不上，已保存已录内容。如果主播还在直播，稍后点「立即录制」可以继续录。"
            return "直播画面连接超时：抖音视频服务器暂时连不上，暂未录到内容。请稍后点「立即录制」重试。"
        if any(k in low for k in expired_keywords):
            if saved:
                return "直播地址已失效：抖音拒绝了拉流请求，已保存已录内容。稍后点「立即录制」可以重试。"
            return "直播地址已失效：抖音拒绝了拉流请求，暂未录到内容。请稍后点「立即录制」重试。"
        if saved:
            return "直播画面连续连接失败：网络或抖音服务器不稳定，已保存已录内容。如果主播还在直播，稍后点「立即录制」可以继续录。"
        return "直播画面连续连接失败：网络或抖音服务器不稳定，暂未录到内容。请稍后点「立即录制」重试。"
    if "no space left" in low or "disk full" in low:
        return "磁盘空间不足，录制已停止；请清理空间后再试。"
    return text


def stream_url_candidates(room: RoomInfo) -> list[str]:
    """当前直播间可用的拉流地址：主地址 → 其它 FLV 清晰度 → HLS 备用地址，按去重顺序。"""
    urls: list[str] = []

    def add(value):
        if isinstance(value, str) and value and value not in urls:
            urls.append(value)

    add(room.stream_url)
    for group in ("flv", "hls"):
        for value in (room.stream_urls.get(group) or {}).values():
            add(value)
    return urls


def _url_host(url: str) -> str:
    try:
        return urlparse(str(url)).netloc.lower()
    except Exception:
        return str(url)


def choose_stream_url(room: RoomInfo, host_failures: dict[str, int]) -> str | None:
    """按主机失败次数选择下一个拉流地址：优先没失败过的主机，避开坏 CDN 节点。"""
    urls = stream_url_candidates(room)
    if not urls:
        return room.stream_url
    best = urls[0]
    best_count = host_failures.get(_url_host(best), 0)
    for url in urls[1:]:
        count = host_failures.get(_url_host(url), 0)
        if count < best_count:
            best, best_count = url, count
    return best


@dataclass
class Part:
    path: Path
    elapsed: float = 0.0
    size: int = 0
    exit_code: int | None = None
    stalled: bool = False


class RecordingSession:
    """一次直播场次的录制：拉流、卡死看门狗、断流续录、收尾转封装。"""

    def __init__(self, manager: "RecorderManager", row_id: int, streamer: dict, room: RoomInfo,
                 stop_at: datetime | None) -> None:
        self.manager = manager
        self.id = row_id
        self.streamer = streamer
        self.title = room.title
        self.room_id = room.room_id
        self.started_at = datetime.now()
        self.stop_at = stop_at
        self.quality = manager.settings.get("video_quality")  # 一场录制内固定，避免中途换档
        self.parts: list[Part] = []
        self.stop_requested = False
        self.status = "recording"  # recording | completed | stopped | failed
        self.error: str | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._part_elapsed = 0.0
        self._part_size = 0
        self._last_progress = time.monotonic()
        self._stalled = False
        self._recent_errors: list[str] = []
        self.chat_task: asyncio.Task | None = None
        self.task = asyncio.create_task(self._supervise(room))

    # ---------- 对外 ----------

    def current_video_seconds(self) -> float:
        """当前录制到的媒体时间（秒），弹幕时间戳用它对齐最终录像。"""
        return sum(p.elapsed for p in self.parts) + self._part_elapsed

    def snapshot(self) -> dict:
        elapsed = sum(p.elapsed for p in self.parts) + self._part_elapsed
        size = sum(p.size for p in self.parts) + self._part_size
        return {
            "id": self.id,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "title": self.title,
            "room_id": self.room_id,
            "elapsed_sec": round(elapsed),
            "size_bytes": size,
            "part_count": len(self.parts) + (1 if self._process else 0),
            "stop_at": self.stop_at.isoformat(timespec="seconds") if self.stop_at else None,
        }

    async def stop(self) -> None:
        """请求停止：给 ffmpeg 发中断让它把文件写完整，超时再强杀。"""
        self.stop_requested = True
        proc = self._process
        if proc is not None and proc.returncode is None:
            try:
                proc.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(asyncio.shield(self.task), STOP_GRACE_SEC)
        except asyncio.TimeoutError:
            if proc is not None and proc.returncode is None:
                proc.kill()
            try:
                await asyncio.wait_for(asyncio.shield(self.task), STOP_GRACE_SEC)
            except asyncio.TimeoutError:
                log.error("录制会话没有响应停止，强制取消：%s", self.streamer["nickname"])
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)

    # ---------- 内部 ----------

    def _part_path(self, index: int) -> Path:
        folder = self.manager.settings.output_dir() / sanitize_filename(
            self.streamer["nickname"] or self.streamer["web_rid"]
        )
        stem = f"{self.started_at:%Y%m%d_%H%M%S} {sanitize_filename(self.title)}"
        if index > 1:
            stem += f"_p{index}"
        return folder / f"{stem}.ts"

    async def _start_caffeinate(self, pid: int) -> asyncio.subprocess.Process | None:
        """录制期间阻止电脑闲置休眠。"""
        try:
            return await asyncio.create_subprocess_exec(
                "caffeinate", "-i", "-w", str(pid),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            return None

    async def _pump_progress(self, stream: asyncio.StreamReader) -> None:
        while True:
            line = await stream.readline()
            if not line:
                return
            line = line.decode("utf-8", "replace")
            if line.startswith("out_time="):
                seconds = parse_out_time(line[9:])
                if seconds is not None:
                    self._part_elapsed = seconds
                    self._last_progress = time.monotonic()
            elif line.startswith("total_size="):
                try:
                    self._part_size = int(line[11:])
                except ValueError:
                    pass

    async def _pump_stderr(self, stream: asyncio.StreamReader) -> None:
        while True:
            line = await stream.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").strip()
            if text:
                self._recent_errors = (self._recent_errors + [text])[-6:]

    async def _watchdog(self, proc: asyncio.subprocess.Process) -> None:
        timeout = self.manager.settings.get("stall_timeout_sec")
        while proc.returncode is None:
            await asyncio.sleep(5)
            if time.monotonic() - self._last_progress > timeout:
                self._stalled = True
                log.warning("流没有新数据超过 %ss，结束这个分片以便重连：%s", timeout, self.streamer["nickname"])
                proc.kill()
                return

    async def _record_part(self, url: str) -> Part:
        part = Part(path=self._part_path(len(self.parts) + 1))
        part.path.parent.mkdir(parents=True, exist_ok=True)
        cmd = self.manager.ffmpeg_cmd(url, part.path, self.quality)
        log.info("开始拉流：%s", part.path.name)
        self._process = proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.manager.env(),
        )
        caffeine = await self._start_caffeinate(proc.pid)
        if self.stop_requested:  # 停止请求恰好落在进程创建的瞬间，直接结束它
            proc.kill()
        self._part_elapsed, self._part_size, self._stalled = 0.0, 0, False
        self._last_progress = time.monotonic()
        helpers = [
            asyncio.create_task(self._pump_progress(proc.stdout)),
            asyncio.create_task(self._pump_stderr(proc.stderr)),
            asyncio.create_task(self._watchdog(proc)),
        ]
        try:
            part.exit_code = await proc.wait()
        finally:
            for helper in helpers:
                helper.cancel()
            await asyncio.gather(*helpers, return_exceptions=True)
            if caffeine is not None:
                caffeine.kill()
            self._process = None
        part.elapsed = self._part_elapsed
        part.size = part.path.stat().st_size if part.path.exists() else 0
        part.stalled = self._stalled
        log.info("分片结束：exit=%s elapsed=%s size=%s stalled=%s", part.exit_code,
                 fmt_duration(part.elapsed), part.size, part.stalled)
        return part

    async def _still_live(self) -> RoomInfo | None:
        """断流后确认主播是否还在播。返回新的房间信息；下播或判断不了时返回 None 并设置状态。"""
        last_exc: Exception | None = None
        for attempt in range(RECHECK_ATTEMPTS):
            if self.stop_requested:
                return None
            try:
                room = await fetch_room(self.manager.client, self.streamer["web_rid"])
            except Exception as e:  # 网络抖动或风控，稍后重试
                last_exc = e
                await asyncio.sleep(RECHECK_DELAY * (attempt + 1))
                continue
            if room.is_recordable:
                return room
            if room.is_live:
                self.status, self.error = "failed", "该直播类型暂不支持录制"
            else:
                self.status = "completed"
            return None
        self.status = "failed"
        self.error = (
            "网络中断：暂时无法确认主播是否还在直播，已保存已录内容，稍后会自动重试。"
            if self.parts else
            "网络中断：暂时无法确认主播是否还在直播，稍后会自动重试。"
        )
        log.warning("断流后确认状态失败：%s", last_exc)
        return None

    def _last_error_text(self) -> str:
        # ffmpeg 最后一行经常是笼统的 muxer 报错，优先返回更具体的错误行
        keywords = ("error", "invalid", "not divisible", "failed", "could not", "no such", "unsupported", "unknown")
        for line in reversed(self._recent_errors):
            if any(k in line.lower() for k in keywords):
                return line[:200]
        return self._recent_errors[-1][:200] if self._recent_errors else "未知错误"

    async def _supervise(self, room: RoomInfo) -> None:
        fast_failures = 0
        host_failures: dict[str, int] = {}
        try:
            while True:
                if self.stop_requested:  # 两个分片之间收到停止请求
                    self.status = "stopped"
                    break
                url = choose_stream_url(room, host_failures)
                if not url:
                    self.status, self.error = "failed", "直播流地址为空，暂时无法录制"
                    break
                part = await self._record_part(url)
                if part.size > 0:
                    self.parts.append(part)
                else:
                    part.path.unlink(missing_ok=True)
                if self.stop_requested:
                    self.status = "stopped"
                    break
                ended_cleanly = part.exit_code == 0 or part.elapsed >= FAST_FAIL_SEC
                if ended_cleanly:
                    fast_failures = 0
                    host_failures.clear()
                else:
                    fast_failures += 1
                    host = _url_host(url)
                    host_failures[host] = host_failures.get(host, 0) + 1
                    if fast_failures >= MAX_FAST_FAILURES:
                        raw = self._last_error_text()
                        log.warning("反复无法拉流（%s）：%s", self.streamer["nickname"], raw)
                        self.status = "failed"
                        self.error = friendly_recording_error(f"反复无法拉流：{raw}", saved=bool(self.parts))
                        break
                again = await self._still_live()
                if again is None:
                    break
                if self.stop_at is not None and datetime.now() >= self.stop_at:
                    self.status = "stopped"
                    break
                room = again
                await asyncio.sleep(min(MAX_RESTART_DELAY, RESTART_DELAY * max(1, fast_failures)))
        except Exception as e:  # 兜底：任何异常都要走到收尾，避免留下 recording 状态的记录
            log.exception("录制会话异常：%s", self.streamer["nickname"])
            self.status, self.error = "failed", f"录制异常：{e}"
        finally:
            await self._finalize()

    async def _finalize(self) -> None:
        self.manager.forget(self.streamer["id"])
        if self.chat_task is not None:
            self.chat_task.cancel()
            await asyncio.gather(self.chat_task, return_exceptions=True)
            self.chat_task = None
        status = self.status
        recorded = [p for p in self.parts if p.path.exists()]
        if not recorded and status != "stopped":
            status, self.error = "failed", friendly_recording_error(self.error or "", saved=False) or "没有录到任何画面"
        kept: list[Path] = []
        fmt = self.manager.settings.get("record_format")
        if recorded and fmt in ("mp4", "flv"):
            target = recorded[0].path.with_suffix(f".{fmt}")
            if await self.manager.remux(recorded, target, quality=self.quality):
                kept = [target]
                if not self.manager.settings.get("keep_original"):
                    for p in recorded:
                        p.path.unlink(missing_ok=True)
        if not kept:  # 不转封装，或转封装失败时保留原始分片
            kept = [p.path for p in recorded]
        duration = sum(p.elapsed for p in self.parts)
        size = sum(p.stat().st_size for p in kept)
        self.manager.db.update_recording(
            self.id,
            ended_at=datetime.now().isoformat(timespec="seconds"),
            status=status,
            error=self.error,
            file_path=str(kept[0]) if kept else None,
            parts=[str(p) for p in kept],
            size_bytes=size,
            duration_sec=round(duration, 1),
        )
        log.info("录制收尾：status=%s duration=%s size=%s file=%s", status, fmt_duration(duration), size,
                 kept[0].name if kept else "无")
        if kept and status in ("completed", "stopped") and self.manager.settings.get("ai_enabled") \
                and self.manager.settings.get("ai_auto_analyze") \
                and self.manager.settings.get("ai_base_url") and self.manager.settings.get("ai_model"):
            if self.manager.db.queue_ai(self.id):
                log.info("已加入 AI 分析队列：录像 #%s", self.id)
        name = self.streamer["nickname"]
        if status == "completed":
            await notify(name, f"下播了，录制结束，时长 {fmt_duration(duration)}")
        elif status == "stopped":
            await notify(name, f"录制已停止，时长 {fmt_duration(duration)}")
        else:
            await notify(name, f"录制失败：{self.error or '未知错误'}")


class RecorderManager:
    """管理所有正在进行的录制会话。"""

    def __init__(self, db, settings, client, chat_capture=None) -> None:
        self.db = db
        self.settings = settings
        self.client = client
        self.chat_capture = chat_capture
        self.sessions: dict[int, RecordingSession] = {}

    def get(self, streamer_id: int) -> RecordingSession | None:
        return self.sessions.get(streamer_id)

    def forget(self, streamer_id: int) -> None:
        self.sessions.pop(streamer_id, None)

    def env(self) -> dict:
        return child_env(self.settings.get("proxy_mode"), self.settings.get("proxy_url"))

    def ffmpeg_cmd(self, url: str, out_path: Path, quality: str = "original") -> list[str]:
        """拉流命令。quality: original 直接复制；standard 用 H.264 720p；compact 用 H.265 720p。"""
        cmd = [
            self.settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-progress", "pipe:1", "-nostats",
            "-user_agent", USER_AGENT, "-referer", "https://live.douyin.com/",
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
            "-rw_timeout", "20000000", "-fflags", "+genpts",
            "-i", url,
        ]
        if quality == "compact":
            cmd += ["-vf", SCALE_FILTER, "-c:v", "hevc_videotoolbox",
                    "-b:v", "450k", "-maxrate", "450k", "-bufsize", "900k", "-allow_sw", "1",
                    "-c:a", "copy"]
        elif quality == "standard":
            cmd += ["-vf", SCALE_FILTER, "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "copy"]
        else:
            cmd += ["-c", "copy"]
        return cmd + ["-f", "mpegts", str(out_path)]

    async def start(self, streamer: dict, room: RoomInfo, *, stop_at: datetime | None = None) -> RecordingSession:
        if self.sessions.get(streamer["id"]) is not None:
            raise RuntimeError("这个主播已经在录制中")
        if not room.is_recordable:
            raise RuntimeError("当前没有开播，或该直播类型不支持录制")
        output_dir = self.settings.output_dir()
        free_gb = shutil.disk_usage(output_dir).free / 2**30
        if free_gb < self.settings.get("min_free_gb"):
            raise RuntimeError(f"磁盘剩余空间不足（{free_gb:.1f} GB）")
        row_id = self.db.create_recording(
            streamer_id=streamer["id"],
            streamer_name=streamer["nickname"],
            room_id=room.room_id,
            title=room.title,
            started_at=datetime.now().isoformat(timespec="seconds"),
        )
        session = RecordingSession(self, row_id, streamer, room, stop_at)
        self.sessions[streamer["id"]] = session
        log.info("开始录制：%s 《%s》", streamer["nickname"], room.title)
        if self.chat_capture is not None:
            session.chat_task = await self.chat_capture.begin(
                row_id, streamer.get("id"), streamer["web_rid"], session
            )
        if self.settings.get("notify"):
            await notify(streamer["nickname"], f"开播了，开始录制：{room.title}")
        return session

    async def stop(self, streamer_id: int) -> bool:
        session = self.sessions.get(streamer_id)
        if session is None:
            return False
        await session.stop()
        return True

    async def stop_all(self) -> None:
        for session in list(self.sessions.values()):
            try:
                await session.stop()
            except Exception:
                log.exception("停止录制失败")

    async def remux(self, parts: list[Part], target: Path, quality: str = "original") -> bool:
        """无损转封装成一个文件；多个分片用 concat 合并。失败时保留原始分片。"""
        target.parent.mkdir(parents=True, exist_ok=True)
        list_file = target.with_suffix(".txt")
        inputs: list[str]
        if len(parts) == 1:
            inputs = ["-i", str(parts[0].path)]
        else:
            list_file.write_text("".join(f"file '{p.path}'\n" for p in parts), encoding="utf-8")
            inputs = ["-f", "concat", "-safe", "0", "-i", str(list_file)]
        extra = ["-movflags", "+faststart"] if target.suffix == ".mp4" else []
        # Apple 系播放器要求 HEVC 在 MP4 里用 hvc1 标签，否则 QuickTime 打不开
        tag = ["-tag:v", "hvc1"] if quality == "compact" and target.suffix == ".mp4" else []
        cmd = [self.settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs,
               "-c", "copy", *tag, *extra, str(target)]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, env=self.env()
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), REMUX_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            log.error("转封装超时：%s", target.name)
            return False
        finally:
            list_file.unlink(missing_ok=True)
        if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            log.error("转封装失败：%s", err.decode("utf-8", "replace")[-800:])
            target.unlink(missing_ok=True)
            return False
        return True
