"""调度：按每个主播的监控时段轮询开播状态，开播就录。"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from .db import Database
from .douyin.client import DouyinClient
from .douyin.profile import fetch_profile
from .douyin.room import RoomInfo, fetch_room
from .recorder import RecorderManager
from .settings import Settings
from .util import Window, active_window, in_window, next_window_start, window_end, windows_from_rows

log = logging.getLogger("douyin.scheduler")

TICK_SEC = 5
MAX_ERROR_BACKOFF_SEC = 600


@dataclass
class StreamerState:
    streamer_id: int
    live_status: str = "unknown"  # live | offline | unknown | error
    title: str = ""
    room_id: str | None = None
    user_count: str = ""
    last_checked_at: str | None = None
    last_error: str | None = None
    # 以下只在内存里
    in_window: bool = True
    next_window_start: datetime | None = None
    next_check_at: datetime = datetime.min
    error_streak: int = 0
    skip_room_id: str | None = None  # 手动停止/刚添加时的那一场，不再自动续录
    skip_reason: str | None = None  # manual | added

    def persisted(self) -> dict:
        return {
            "live_status": self.live_status,
            "title": self.title,
            "room_id": self.room_id,
            "user_count": self.user_count,
            "last_checked_at": self.last_checked_at,
            "last_error": self.last_error,
        }


class Scheduler:
    def __init__(self, db: Database, settings: Settings, client: DouyinClient, recorders: RecorderManager) -> None:
        self.db = db
        self.settings = settings
        self.client = client
        self.recorders = recorders
        self._streamers: list[dict] = []
        self._windows: dict[int, list[Window]] = {}
        self._states: dict[int, StreamerState] = {}
        self._task: asyncio.Task | None = None

    # ---------- 生命周期 ----------

    def reload(self) -> None:
        """重新读取主播和时段（启动时以及界面改了配置之后调用）。"""
        streamers = self.db.list_streamers()
        schedules = self.db.all_schedules()
        states: dict[int, StreamerState] = {}
        for s in streamers:
            sid = s["id"]
            st = self._states.get(sid) or StreamerState(sid)
            saved = self.db.get_state(sid) or {}
            for key in st.persisted():
                if saved.get(key) is not None:
                    setattr(st, key, saved[key])
            states[sid] = st
        self._streamers = streamers
        self._windows = {sid: windows_from_rows(rows) for sid, rows in schedules.items()}
        self._states = states

    def windows(self, streamer_id: int) -> list[Window]:
        return self._windows.get(streamer_id, [])

    def state_of(self, streamer_id: int) -> StreamerState | None:
        return self._states.get(streamer_id)

    def streamer_count(self) -> int:
        return len(self._streamers)

    def streamer(self, streamer_id: int) -> dict | None:
        return next((s for s in self._streamers if s["id"] == streamer_id), None)

    async def start(self) -> None:
        self.reload()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("调度循环异常")
            await asyncio.sleep(TICK_SEC)

    # ---------- 调度 ----------

    async def tick(self) -> None:
        now = datetime.now()
        due = []
        for s in self._streamers:
            st = self._states[s["id"]]
            windows = self.windows(s["id"])
            st.in_window = in_window(windows, now)
            st.next_window_start = next_window_start(windows, now)
            if not s["enabled"]:
                continue
            session = self.recorders.get(s["id"])
            if session is not None:
                if session.stop_at is not None and now >= session.stop_at and not session.stop_requested:
                    log.info("时段结束，停止录制：%s", s["nickname"])
                    await self.recorders.stop(s["id"])
                continue
            if st.in_window and now >= st.next_check_at:
                due.append(self.check(s, auto_start=True))
        if due:
            await asyncio.gather(*due)

    async def check(self, streamer: dict, *, auto_start: bool = False) -> StreamerState:
        """查询一次开播状态并更新状态。只有 auto_start=True（调度器轮询）才会自动开始录制。"""
        st = self._states[streamer["id"]]
        interval = self.settings.get("poll_interval_sec")
        st.last_checked_at = datetime.now().isoformat(timespec="seconds")
        room: RoomInfo | None = None
        try:
            room = await fetch_room(self.client, streamer["web_rid"])
        except Exception as e:
            st.error_streak += 1
            st.live_status = "error"
            st.last_error = str(e)
            st.next_check_at = datetime.now() + timedelta(
                seconds=min(interval * 2**st.error_streak, MAX_ERROR_BACKOFF_SEC)
            )
            log.warning("查询开播状态失败（%s）：%s", streamer["nickname"], e)
        else:
            st.error_streak = 0
            st.live_status = "live" if room.is_live else "offline" if room.status == 4 else "unknown"
            st.title, st.room_id, st.user_count = room.title, room.room_id, room.user_count
            st.last_error = "该直播类型暂不支持录制" if (room.is_live and not room.is_recordable) else None
            st.next_check_at = datetime.now() + timedelta(seconds=interval)
            if st.skip_room_id and room.room_id != st.skip_room_id:
                st.skip_room_id = None  # 已经是新的一场，恢复自动录制
                st.skip_reason = None
        self.db.save_state(streamer["id"], st.persisted())
        await self._fill_profile(streamer, room)
        skipped = room is not None and room.room_id == st.skip_room_id
        if (auto_start and room is not None and room.is_recordable and not skipped and st.in_window
                and self.recorders.get(streamer["id"]) is None):
            await self._auto_start(streamer, room)
        return st

    async def manual_stop(self, streamer_id: int) -> bool:
        """手动停止：这一场直播不再自动续录，直到下播或者用户恢复。"""
        session = self.recorders.get(streamer_id)
        if session is None:
            return False
        st = self._states.get(streamer_id)
        if st is not None:
            st.skip_room_id = session.room_id
            st.skip_reason = "manual"
        await session.stop()
        return True

    async def resume(self, streamer: dict) -> None:
        """恢复自动录制，并立刻检查一次。"""
        st = self._states[streamer["id"]]
        st.skip_room_id = None
        st.skip_reason = None
        st.next_check_at = datetime.min
        await self.check(streamer, auto_start=True)

    def mark_added(self, streamer_id: int) -> None:
        """刚添加的主播：当前正在进行的这场直播不自动开录，等用户点「立即录制」或下一场。"""
        st = self._states.get(streamer_id)
        if st is not None and st.live_status == "live" and st.room_id:
            st.skip_room_id = st.room_id
            st.skip_reason = "added"

    async def _auto_start(self, streamer: dict, room: RoomInfo) -> None:
        now = datetime.now()
        window = active_window(self.windows(streamer["id"]), now)
        stop_at = window_end(window, now) if window is not None and window.hard_stop else None
        try:
            await self.recorders.start(streamer, room, stop_at=stop_at)
        except Exception as e:
            log.exception("自动开始录制失败")
            self._states[streamer["id"]].last_error = f"自动录制失败：{e}"

    async def record_now(self, streamer: dict) -> RoomInfo:
        """手动立即录制：不看时段，但如果正好处于一个到点即停的时段里，也遵守它的结束时间。"""
        now = datetime.now()
        room = await fetch_room(self.client, streamer["web_rid"])
        st = self._states[streamer["id"]]
        st.skip_room_id = None
        st.skip_reason = None
        st.live_status = "live" if room.is_live else "offline"
        st.title, st.room_id, st.user_count = room.title, room.room_id, room.user_count
        st.last_checked_at = now.isoformat(timespec="seconds")
        self.db.save_state(streamer["id"], st.persisted())
        window = active_window(self.windows(streamer["id"]), now)
        stop_at = window_end(window, now) if window is not None and window.hard_stop else None
        if self.recorders.get(streamer["id"]) is None:
            await self.recorders.start(streamer, room, stop_at=stop_at)
        return room

    async def _fill_profile(self, streamer: dict, room: RoomInfo | None) -> None:
        """用直播间数据或用户接口补全昵称、头像等信息，只对信息缺失的主播做一次。"""
        if room is None:
            return
        updates: dict = {}
        if room.sec_uid and room.sec_uid != streamer.get("sec_uid"):
            updates["sec_uid"] = room.sec_uid
        if room.nickname and (not streamer.get("nickname") or streamer["nickname"] == streamer["web_rid"]):
            updates["nickname"] = room.nickname
        sec_uid = streamer.get("sec_uid") or updates.get("sec_uid")
        if sec_uid and (not streamer.get("avatar_url") or "nickname" in updates):
            try:
                profile = await fetch_profile(self.client, sec_uid)
                updates.update(
                    avatar_url=profile.avatar_url or streamer.get("avatar_url", ""),
                    signature=profile.signature,
                    unique_id=profile.unique_id or streamer.get("unique_id", ""),
                )
                if profile.nickname:
                    updates["nickname"] = profile.nickname
            except Exception:  # 补全资料是锦上添花，失败无所谓
                pass
        if updates:
            self.db.update_streamer(streamer["id"], **updates)
            streamer.update(updates)

    def forget(self, streamer_id: int) -> None:
        self._states.pop(streamer_id, None)
        self._windows.pop(streamer_id, None)
        self._streamers = [s for s in self._streamers if s["id"] != streamer_id]
