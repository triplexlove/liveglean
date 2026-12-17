import asyncio
from datetime import datetime, timedelta
import time

import app.scheduler as scheduler_mod
from app.db import Database
from app.douyin.room import RoomInfo
from app.scheduler import Scheduler
from app.settings import Settings


class FakeRecorders:
    def __init__(self):
        self.starts = []
        self.sessions = {}

    def get(self, streamer_id):
        return self.sessions.get(streamer_id)

    async def start(self, streamer, room, *, stop_at=None):
        self.starts.append((streamer["id"], room.room_id, stop_at))


def make_scheduler(tmp_path, monkeypatch, box):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    sid = db.create_streamer(
        web_rid="1", sec_uid=None, unique_id="1", nickname="主播", avatar_url="", signature="",
        enabled=1, created_at=datetime.now().isoformat(timespec="seconds"),
    )
    recorders = FakeRecorders()
    scheduler = Scheduler(db, settings, client=None, recorders=recorders)
    scheduler.reload()

    async def fake_fetch(_client, _web_rid):
        return box["room"]

    monkeypatch.setattr(scheduler_mod, "fetch_room", fake_fetch)
    return scheduler, recorders, db.get_streamer(sid)


def live_room(room_id="777"):
    return RoomInfo(
        web_rid="1", room_id=room_id, status=2, title="直播中", nickname="主播",
        stream_url="http://example/x.flv", stream_urls={"flv": {}, "hls": {}},
    )


def test_check_is_read_only_but_scheduler_poll_can_auto_start(tmp_path, monkeypatch):
    box = {"room": live_room()}
    scheduler, recorders, streamer = make_scheduler(tmp_path, monkeypatch, box)
    asyncio.run(scheduler.check(streamer))  # 点击「检测」/ 添加后的检查
    assert recorders.starts == []
    assert scheduler.state_of(streamer["id"]).live_status == "live"
    asyncio.run(scheduler.check(streamer, auto_start=True))  # 调度器轮询
    assert len(recorders.starts) == 1


def test_newly_added_live_session_is_not_auto_recorded_until_next_session(tmp_path, monkeypatch):
    box = {"room": live_room("777")}
    scheduler, recorders, streamer = make_scheduler(tmp_path, monkeypatch, box)
    asyncio.run(scheduler.check(streamer, auto_start=False))
    scheduler.mark_added(streamer["id"])
    asyncio.run(scheduler.check(streamer, auto_start=True))  # 同一场直播，轮询也不开录
    assert recorders.starts == []
    box["room"] = live_room("888")  # 主播下播后再开新的一场
    asyncio.run(scheduler.check(streamer, auto_start=True))
    assert len(recorders.starts) == 1 and recorders.starts[0][1] == "888"


def test_manual_stop_suppresses_same_room_and_new_room_resumes(tmp_path, monkeypatch):
    box = {"room": live_room("777")}
    scheduler, recorders, streamer = make_scheduler(tmp_path, monkeypatch, box)
    asyncio.run(scheduler.check(streamer, auto_start=True))
    assert len(recorders.starts) == 1

    class Session:
        room_id = "777"

        async def stop(self):
            pass

    recorders.sessions[streamer["id"]] = Session()
    asyncio.run(scheduler.manual_stop(streamer["id"]))
    recorders.sessions.pop(streamer["id"], None)  # 真实录制收尾时会 forget 掉会话
    box["room"] = live_room("777")
    asyncio.run(scheduler.check(streamer, auto_start=True))
    assert len(recorders.starts) == 1  # 手动停止的这场不再自动续录
    box["room"] = live_room("999")
    asyncio.run(scheduler.check(streamer, auto_start=True))
    assert len(recorders.starts) == 2

def _make_multi_streamer(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    now = datetime.now().isoformat(timespec="seconds")
    sids = []
    for i in range(1, 6):
        sids.append(db.create_streamer(
            web_rid=str(i), sec_uid=None, unique_id=str(i), nickname=f"主播{i}", avatar_url="",
            signature="", enabled=1, created_at=now,
        ))
    recorders = FakeRecorders()
    scheduler = Scheduler(db, settings, client=None, recorders=recorders)
    scheduler.reload()
    return scheduler, recorders, db, [db.get_streamer(sid) for sid in sids]


def test_adaptive_interval_learns_history_and_window_start(tmp_path, monkeypatch):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    sid = db.create_streamer(
        web_rid="1", sec_uid=None, unique_id="1", nickname="主播", avatar_url="", signature="",
        enabled=1, created_at=datetime.now().isoformat(timespec="seconds"),
    )
    rid = db.create_recording(
        streamer_id=sid, streamer_name="主播", room_id="1", title="历史直播",
        started_at="2026-12-16T13:00:00",
    )
    db.update_recording(rid, status="stopped")
    scheduler = Scheduler(db, settings, client=None, recorders=FakeRecorders())
    scheduler.reload()
    streamer = scheduler.streamer(sid)
    assert scheduler._base_interval() == 300

    # 历史 13:00 开播：开播前 40 分钟到开播后 20 分钟自动加快到 2 分钟
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 12, 25)) == 120
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 13, 15)) == 120
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 12, 0)) == 300
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 14, 0)) == 300

    # 监控时段刚开始的前 20 分钟也加快
    day = datetime(2026, 12, 17, 14, 10).weekday()
    db.replace_schedules(sid, [{"days": [day], "start": "14:00", "end": "18:00", "hard_stop": False}])
    scheduler.reload()
    streamer = scheduler.streamer(sid)
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 14, 10)) == 120
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 15, 0)) == 300

    # 用户自定义更慢的基础间隔时，常开播时段仍会加快
    settings.update({"poll_interval_sec": 600})
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 14, 10)) == 120
    assert scheduler._next_interval(streamer, datetime(2026, 12, 17, 15, 0)) == 600


def test_global_concurrency_is_limited_to_two(tmp_path, monkeypatch):
    scheduler, recorders, db, streamers = _make_multi_streamer(tmp_path)
    active = 0
    peak = 0

    async def fake_fetch(_client, _rid):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return live_room("777")

    monkeypatch.setattr(scheduler_mod, "fetch_room", fake_fetch)
    async def run():
        await asyncio.gather(*[scheduler.check(s, manual=True) for s in streamers])
    asyncio.run(run())
    assert peak == 2


def test_auto_checks_respect_global_budget(tmp_path, monkeypatch):
    scheduler, recorders, db, streamers = _make_multi_streamer(tmp_path)
    async def fast_fetch(_c, _r):
        return live_room("777")
    monkeypatch.setattr(scheduler_mod, "fetch_room", fast_fetch)
    monkeypatch.setattr(scheduler_mod, "GLOBAL_BUDGET_REQUESTS", 2)
    monkeypatch.setattr(scheduler_mod, "GLOBAL_BUDGET_WINDOW_SEC", 0.08)
    scheduler._request_times.clear()

    async def run():
        start = time.monotonic()
        await asyncio.gather(*[
            scheduler.check(streamers[0], auto_start=False, manual=False),
            scheduler.check(streamers[1], auto_start=False, manual=False),
            scheduler.check(streamers[2], auto_start=False, manual=False),
        ])
        return time.monotonic() - start

    elapsed = asyncio.run(run())
    assert elapsed >= 0.07


def test_limited_error_sets_friendly_state_backoff_and_cooldown(tmp_path, monkeypatch):
    from app.douyin.errors import RoomUnavailable
    from app.scheduler import LIMITED_MESSAGE

    scheduler, recorders, db, streamers = _make_multi_streamer(tmp_path)
    calls = []

    async def limited_fetch(_client, _rid):
        calls.append(1)
        raise RoomUnavailable("直播间页面里没有房间数据")

    monkeypatch.setattr(scheduler_mod, "fetch_room", limited_fetch)
    class _R:
        @staticmethod
        def uniform(a, b):
            return a
    monkeypatch.setattr(scheduler_mod, "random", _R)

    st = asyncio.run(scheduler.check(streamers[0], manual=True))
    assert st.live_status == "limited" and st.last_error == LIMITED_MESSAGE
    assert st.error_streak == 1
    delta1 = (st.next_check_at - datetime.fromisoformat(st.last_checked_at)).total_seconds()
    assert 299 <= delta1 <= 302
    assert len(calls) == 1
    assert scheduler._cooldown_remaining() > 0

    # 冷却期内即使手动再点，也不再发请求，不继续刺激抖音
    st2 = asyncio.run(scheduler.check(streamers[0], manual=True))
    assert len(calls) == 1
    assert st2.live_status == "limited" and st2.error_streak == 2
    delta2 = (st2.next_check_at - datetime.fromisoformat(st2.last_checked_at)).total_seconds()
    assert 899 <= delta2 <= 902

    # 冷却结束后成功一次：状态恢复并清零错误计数
    scheduler._cooldown_until = 0
    async def ok_fetch(_client, _rid):
        return live_room("777")
    monkeypatch.setattr(scheduler_mod, "fetch_room", ok_fetch)
    st3 = asyncio.run(scheduler.check(streamers[0], manual=True))
    assert st3.live_status == "live" and st3.error_streak == 0 and st3.last_error is None
    assert 299 <= (st3.next_check_at - datetime.fromisoformat(st3.last_checked_at)).total_seconds() <= 302


def test_generic_fetch_error_keeps_error_status(tmp_path, monkeypatch):
    scheduler, recorders, db, streamers = _make_multi_streamer(tmp_path)

    async def broken(_client, _rid):
        raise RuntimeError("连接超时")

    monkeypatch.setattr(scheduler_mod, "fetch_room", broken)
    st = asyncio.run(scheduler.check(streamers[0], manual=True))
    assert st.live_status == "error" and "连接超时" in st.last_error

