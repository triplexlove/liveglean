import asyncio
from datetime import datetime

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
