"""调度：按每个主播的监控时段智能轮询开播状态，开播就录。"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import random
import time

from .db import Database
from .douyin.client import DouyinClient
from .douyin.errors import DetectionLimited
from .douyin.profile import fetch_profile
from .douyin.room import RoomInfo, fetch_room
from .recorder import RecorderManager
from .settings import Settings
from .util import Window, active_window, in_window, next_window_start, window_end, windows_from_rows

log = logging.getLogger("douyin.scheduler")

TICK_SEC = 5
DEFAULT_POLL_SEC = 300
HOT_POLL_SEC = 120
ERROR_BACKOFF_STEPS = (300, 900, 1800)  # 连续失败/被限流：5 → 15 → 30 分钟
MAX_ERROR_BACKOFF_SEC = ERROR_BACKOFF_STEPS[-1]
MAX_CONCURRENT_CHECKS = 2
GLOBAL_BUDGET_REQUESTS = 6
GLOBAL_BUDGET_WINDOW_SEC = 60
GLOBAL_COOLDOWN_SEC = 60
HOT_WINDOW_BEFORE_MIN = 40
HOT_WINDOW_AFTER_MIN = 20
WINDOW_START_HOT_MIN = 20
HISTORY_SAMPLE_LIMIT = 12
INITIAL_STAGGER_STEP_SEC = 5.0
LIMITED_MESSAGE = "检测受限：抖音暂时限制了检测，稍后会自动重试"


def _parse_start_minutes(values: list[str]) -> list[int]:
    out: list[int] = []
    for raw in values:
        try:
            dt = datetime.fromisoformat(str(raw))
        except (TypeError, ValueError):
            continue
        out.append(dt.hour * 60 + dt.minute)
        if len(out) >= HISTORY_SAMPLE_LIMIT:
            break
    return out


def _near_window_start(windows: list[Window], now: datetime, minutes: int = WINDOW_START_HOT_MIN) -> bool:
    """当前是否刚进入某个配置的监控时段（前 N 分钟提高检测频率，常用于等主播准点开播）。"""
    for w in windows:
        for offset in (0, 1):
            day = now.date() - timedelta(days=offset)
            if day.weekday() not in w.days:
                continue
            start = datetime.combine(day, w.start)
            if start <= now < start + timedelta(minutes=minutes):
                return True
    return False


def _is_history_hot(start_minutes: list[int], now: datetime) -> bool:
    """当前是否处于历史常开播时段（开播前 40 分钟到开播后 20 分钟）。"""
    if not start_minutes:
        return False
    now_min = now.hour * 60 + now.minute
    for start in start_minutes:
        since = (now_min - start) % 1440
        until = (start - now_min) % 1440
        if since <= HOT_WINDOW_AFTER_MIN or until <= HOT_WINDOW_BEFORE_MIN:
            return True
    return False


@dataclass
class StreamerState:
    streamer_id: int
    live_status: str = "unknown"  # live | offline | unknown | error | limited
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
        self._start_minutes: dict[int, list[int]] = {}
        self._task: asyncio.Task | None = None
        self._check_sem = asyncio.Semaphore(MAX_CONCURRENT_CHECKS)
        self._budget_lock = asyncio.Lock()
        self._request_times: deque[float] = deque()
        self._cooldown_until = 0.0

    # ---------- 生命周期 ----------

    def reload(self) -> None:
        """重新读取主播和时段（启动时以及界面改了配置之后调用）。"""
        streamers = self.db.list_streamers()
        schedules = self.db.all_schedules()
        states: dict[int, StreamerState] = {}
        now = datetime.now()
        count = len(streamers)
        spread = min(self._base_interval(), max(0.0, (count - 1) * INITIAL_STAGGER_STEP_SEC))
        starts: dict[int, list[int]] = {}
        for idx, s in enumerate(streamers):
            sid = s["id"]
            existing = self._states.get(sid)
            st = existing or StreamerState(sid)
            saved = self.db.get_state(sid) or {}
            for key in st.persisted():
                if saved.get(key) is not None:
                    setattr(st, key, saved[key])
            if existing is None:
                # 启动/新加入时错开首次检测，避免所有主播同一秒扎堆请求
                offset = spread * (idx / (count - 1)) if count > 1 else 0.0
                st.next_check_at = now + timedelta(seconds=offset + random.uniform(0, 2.0))
            states[sid] = st
            starts[sid] = _parse_start_minutes(self.db.recording_start_times(sid, limit=HISTORY_SAMPLE_LIMIT))
        self._streamers = streamers
        self._windows = {sid: windows_from_rows(rows) for sid, rows in schedules.items()}
        self._states = states
        self._start_minutes = starts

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

    # ---------- 间隔 / 限速 ----------

    def _base_interval(self) -> int:
        try:
            value = int(self.settings.get("poll_interval_sec") or DEFAULT_POLL_SEC)
        except (TypeError, ValueError):
            value = DEFAULT_POLL_SEC
        return max(10, value)

    def _is_hot(self, streamer: dict, now: datetime) -> bool:
        if _near_window_start(self.windows(streamer["id"]), now):
            return True
        return _is_history_hot(self._start_minutes.get(streamer["id"], []), now)

    def _next_interval(self, streamer: dict, now: datetime) -> int:
        base = self._base_interval()
        return min(base, HOT_POLL_SEC) if self._is_hot(streamer, now) else base

    @staticmethod
    def _error_delay(streak: int) -> int:
        idx = min(max(streak - 1, 0), len(ERROR_BACKOFF_STEPS) - 1)
        return ERROR_BACKOFF_STEPS[idx]

    @staticmethod
    def _jitter(interval: int | float) -> float:
        return random.uniform(0.0, min(30.0, max(2.0, float(interval) * 0.1)))

    def _cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - time.monotonic())

    def _trip_global_cooldown(self) -> None:
        active = self._cooldown_remaining() > 0
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + GLOBAL_COOLDOWN_SEC)
        if not active:
            log.warning("抖音检测被限流，自动检测暂停 %d 秒", GLOBAL_COOLDOWN_SEC)

    async def _wait_for_budget(self) -> None:
        while True:
            if self._cooldown_remaining() > 0:
                raise DetectionLimited("抖音暂时限制了检测，稍后会自动重试")
            async with self._budget_lock:
                now = time.monotonic()
                cutoff = now - GLOBAL_BUDGET_WINDOW_SEC
                while self._request_times and self._request_times[0] <= cutoff:
                    self._request_times.popleft()
                if len(self._request_times) < GLOBAL_BUDGET_REQUESTS:
                    self._request_times.append(now)
                    return
                wait = GLOBAL_BUDGET_WINDOW_SEC - (now - self._request_times[0]) + 0.05
            await asyncio.sleep(min(max(wait, 0.05), 5.0))

    async def _fetch_room_guarded(self, web_rid: str, *, manual: bool) -> RoomInfo:
        if self._cooldown_remaining() > 0:
            raise DetectionLimited("抖音暂时限制了检测，稍后会自动重试")
        if not manual:
            await self._wait_for_budget()
        async with self._check_sem:
            if self._cooldown_remaining() > 0:
                raise DetectionLimited("抖音暂时限制了检测，稍后会自动重试")
            try:
                return await fetch_room(self.client, web_rid)
            except DetectionLimited:
                self._trip_global_cooldown()
                raise

    # ---------- 调度 ----------

    async def tick(self) -> None:
        now = datetime.now()
        cooling = self._cooldown_remaining()
        due: list[dict] = []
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
                if cooling > 0:
                    st.next_check_at = now + timedelta(seconds=cooling + random.uniform(0.0, 15.0))
                    continue
                due.append(s)
        if not due:
            return
        due.sort(key=lambda item: self._states[item["id"]].next_check_at)
        tasks = [
            self.check(s, auto_start=True, manual=False)
            for s in due[:MAX_CONCURRENT_CHECKS]
        ]
        await asyncio.gather(*tasks)

    async def check(self, streamer: dict, *, auto_start: bool = False, manual: bool = True) -> StreamerState:
        """查询一次开播状态并更新状态。只有 auto_start=True（调度器轮询）才会自动开始录制。"""
        st = self._states[streamer["id"]]
        checked_at = datetime.now()
        st.last_checked_at = checked_at.isoformat(timespec="seconds")
        room: RoomInfo | None = None
        try:
            room = await self._fetch_room_guarded(streamer["web_rid"], manual=manual)
        except DetectionLimited as e:
            st.error_streak += 1
            st.live_status = "limited"
            st.last_error = LIMITED_MESSAGE
            st.next_check_at = checked_at + timedelta(seconds=self._error_delay(st.error_streak))
            log.warning("检测受限（%s）：%s", streamer["nickname"], e)
        except Exception as e:
            st.error_streak += 1
            st.live_status = "error"
            st.last_error = str(e)
            st.next_check_at = checked_at + timedelta(seconds=self._error_delay(st.error_streak))
            log.warning("查询开播状态失败（%s）：%s", streamer["nickname"], e)
        else:
            st.error_streak = 0
            st.live_status = "live" if room.is_live else "offline" if room.status == 4 else "unknown"
            st.title, st.room_id, st.user_count = room.title, room.room_id, room.user_count
            st.last_error = "该直播类型暂不支持录制" if (room.is_live and not room.is_recordable) else None
            interval = self._next_interval(streamer, checked_at)
            st.next_check_at = checked_at + timedelta(seconds=interval + self._jitter(interval))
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

    def _remember_live_start(self, streamer_id: int, when: datetime) -> None:
        minutes = self._start_minutes.setdefault(streamer_id, [])
        value = when.hour * 60 + when.minute
        if not minutes or minutes[0] != value:
            minutes.insert(0, value)
            del minutes[HISTORY_SAMPLE_LIMIT:]

    async def _auto_start(self, streamer: dict, room: RoomInfo) -> None:
        now = datetime.now()
        window = active_window(self.windows(streamer["id"]), now)
        stop_at = window_end(window, now) if window is not None and window.hard_stop else None
        try:
            await self.recorders.start(streamer, room, stop_at=stop_at)
        except Exception as e:
            log.exception("自动开始录制失败")
            self._states[streamer["id"]].last_error = f"自动录制失败：{e}"
        else:
            self._remember_live_start(streamer["id"], now)

    async def record_now(self, streamer: dict) -> RoomInfo:
        """手动立即录制：不看时段，但如果正好处于一个到点即停的时段里，也遵守它的结束时间。"""
        now = datetime.now()
        room = await self._fetch_room_guarded(streamer["web_rid"], manual=True)
        st = self._states[streamer["id"]]
        st.skip_room_id = None
        st.skip_reason = None
        st.live_status = "live" if room.is_live else "offline"
        st.title, st.room_id, st.user_count = room.title, room.room_id, room.user_count
        st.last_checked_at = now.isoformat(timespec="seconds")
        st.error_streak = 0
        interval = self._next_interval(streamer, now)
        st.next_check_at = now + timedelta(seconds=interval + self._jitter(interval))
        self.db.save_state(streamer["id"], st.persisted())
        window = active_window(self.windows(streamer["id"]), now)
        stop_at = window_end(window, now) if window is not None and window.hard_stop else None
        if self.recorders.get(streamer["id"]) is None:
            await self.recorders.start(streamer, room, stop_at=stop_at)
            self._remember_live_start(streamer["id"], now)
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
        self._start_minutes.pop(streamer_id, None)
        self._streamers = [s for s in self._streamers if s["id"] != streamer_id]
