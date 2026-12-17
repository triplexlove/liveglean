from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.api import create_app
from app.db import Database
from app.runtime import Runtime


def add_recording(db: Database, *, title: str, streamer: str = "主播甲", started_at: str = "2026-12-01T10:00:00",
                  status: str = "stopped", size: int = 1000, duration: int = 60, file_path: str = "",
                  ai_status: str = "none", streamer_id=None) -> int:
    rid = db.create_recording(streamer_id=streamer_id, streamer_name=streamer, room_id="1", title=title, started_at=started_at)
    db.update_recording(rid, status=status, size_bytes=size, duration_sec=duration, file_path=file_path, ai_status=ai_status)
    return rid


def test_query_recordings_search_filters_sort_and_pagination(tmp_path):
    db = Database(tmp_path / "app.db")
    sid = db.create_streamer(web_rid="1", sec_uid=None, unique_id="1", nickname="主播甲", avatar_url="", signature="",
                             enabled=1, created_at=datetime.now().isoformat(timespec="seconds"))
    r1 = add_recording(db, title="公务员刷题直播", streamer="主播甲", started_at="2026-12-01T10:00:00", size=100, duration=300, streamer_id=sid)
    r2 = add_recording(db, title="做饭教程", streamer="主播乙", started_at="2026-12-05T10:00:00", size=900, duration=60)
    r3 = add_recording(db, title="长直播", streamer="主播乙", started_at="2026-12-10T10:00:00", size=500, duration=900, status="recording")
    # 转写里出现「西葫芦」，AI 摘要里出现「生育」，问答和提问也各有可搜内容
    db.save_transcript(r2, "apple-speech", "zh", 60, [{"start": 0, "end": 2, "text": "西葫芦不用焯水"}])
    db.save_ai_report(r1, None, "讲解一对夫妻可以生育几个子女", ["法律"], [{"text": "点", "at": 1}], "m", "apple-speech", {},
                      [{"question": "事业编可以看吗？", "answer": "可以", "answer_quote": "", "asked_at": 1, "answered_at": 2,
                        "status": "answered", "confidence": 0.9, "askers": [], "verified": True}])
    db.save_recording_question(r2, "要放香油吗？", "可以放一点。", [], 0.9, True)

    items, total = db.query_recordings(limit=2, offset=0)
    assert total == 3 and [x["id"] for x in items] == [r3, r2]
    items, total = db.query_recordings(limit=2, offset=2)
    assert total == 3 and [x["id"] for x in items] == [r1]

    # 关键词覆盖标题、AI 摘要、转写、QA、向录屏提问
    assert [x["id"] for x in db.query_recordings(q="公务员")[0]] == [r1]
    assert [x["id"] for x in db.query_recordings(q="生育")[0]] == [r1]
    assert [x["id"] for x in db.query_recordings(q="西葫芦")[0]] == [r2]
    assert [x["id"] for x in db.query_recordings(q="事业编")[0]] == [r1]
    assert [x["id"] for x in db.query_recordings(q="香油")[0]] == [r2]

    assert [x["id"] for x in db.query_recordings(streamer_id=sid)[0]] == [r1]
    assert [x["id"] for x in db.query_recordings(rec_status="recording")[0]] == [r3]
    assert {x["id"] for x in db.query_recordings(rec_status="finished")[0]} == {r1, r2}
    assert [x["id"] for x in db.query_recordings(date_from="2026-12-04", date_to="2026-12-08")[0]] == [r2]
    db.update_recording(r1, ai_status="completed")
    db.update_recording(r2, ai_status="failed")
    assert [x["id"] for x in db.query_recordings(ai_status="completed")[0]] == [r1]
    assert [x["id"] for x in db.query_recordings(ai_status="failed")[0]] == [r2]
    assert [x["id"] for x in db.query_recordings(sort="size")[0]] == [r2, r3, r1]
    assert [x["id"] for x in db.query_recordings(sort="duration")[0]] == [r3, r1, r2]
    assert [x["id"] for x in db.query_recordings(sort="oldest")[0]] == [r1, r2, r3]


def test_library_storage_and_cleanup_api(tmp_path, monkeypatch):
    home = tmp_path / "home"
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir()
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(home))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(rec_dir))

    rt = Runtime()
    monkeypatch.setattr(rt.scheduler, "start", lambda: _noop())
    monkeypatch.setattr(rt.scheduler, "stop", lambda: _noop())
    monkeypatch.setattr(rt.analysis, "start", lambda: _noop())
    monkeypatch.setattr(rt.analysis, "stop", lambda: _noop())
    monkeypatch.setattr(rt.retention, "start", lambda: _noop())
    monkeypatch.setattr(rt.retention, "stop", lambda: _noop())
    monkeypatch.setattr(rt.recorders, "stop_all", lambda: _noop())
    monkeypatch.setattr(rt.db, "fail_stale_recordings", lambda *a, **k: 0)

    old_file = rec_dir / "old.mp4"
    keep_file = rec_dir / "keep.mp4"
    failed_file = rec_dir / "failed.mp4"
    active_file = rec_dir / "active.ts"
    for f in (old_file, keep_file, failed_file, active_file):
        f.write_bytes(b"x" * 100)

    old_date = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%dT10:00:00")
    recent_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%dT10:00:00")
    rid_old = add_recording(rt.db, title="40 天前旧录像", streamer="主播甲", started_at=old_date, size=100, file_path=str(old_file))
    rid_keep = add_recording(rt.db, title="最近录像", streamer="主播甲", started_at=recent_date, size=100, file_path=str(keep_file), ai_status="completed")
    rid_failed = add_recording(rt.db, title="失败录像", streamer="主播乙", started_at=recent_date, status="failed", size=100, file_path=str(failed_file))
    rid_active = add_recording(rt.db, title="录制中", streamer="主播乙", started_at=old_date, status="recording", size=100, file_path=str(active_file))
    rt.db.save_transcript(rid_keep, "apple-speech", "zh", 60, [{"start": 0, "end": 1, "text": "这是转写内容"}])

    app = create_app(rt)
    with TestClient(app) as client:
        page = client.get("/api/library/recordings?limit=2").json()
        assert page["total"] == 4 and len(page["items"]) == 2 and page["has_more"] is True
        assert client.get("/api/library/recordings?q=转写").json()["total"] == 1

        detail = client.get(f"/api/recordings/{rid_keep}/ai").json()
        assert detail["recording"]["id"] == rid_keep and detail["recording"]["file_exists"] is True
        tr = client.get(f"/api/recordings/{rid_keep}/transcript").json()
        assert tr["segments"][0]["text"] == "这是转写内容"

        storage = client.get("/api/storage").json()
        assert storage["count"] == 3 and storage["total_bytes"] == 300
        assert storage["failed_count"] == 1 and storage["disk_free_bytes"] > 0
        assert {x["streamer_name"] for x in storage["by_streamer"]} == {"主播甲", "主播乙"}

        cleaned = client.post("/api/maintenance/cleanup-failed").json()
        assert cleaned["removed"] == 1 and not failed_file.exists()
        assert rt.db.get_recording(rid_failed) is None

        pruned = client.post("/api/maintenance/prune", json={"days": 30}).json()
        assert pruned["removed"] == 1 and not old_file.exists()
        assert rt.db.get_recording(rid_old) is None
        # 录制中的老记录不会被清理，最近的录像也保留
        assert rt.db.get_recording(rid_active) is not None
        assert keep_file.exists() and rt.db.get_recording(rid_keep) is not None

    # 补回被 monkeypatch 掉的关闭流程所需的清理（TestClient 退出时已调用上面的 noop）


async def _noop():
    return None


def test_check_all_checks_every_streamer_and_never_auto_records(tmp_path, monkeypatch):
    home = tmp_path / "home"
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir()
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(home))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(rec_dir))
    rt = Runtime()
    for name in ("start", "stop"):
        monkeypatch.setattr(rt.scheduler, name, lambda: _noop())
        monkeypatch.setattr(rt.analysis, name, lambda: _noop())
    monkeypatch.setattr(rt.retention, "start", lambda: _noop())
    monkeypatch.setattr(rt.retention, "stop", lambda: _noop())
    monkeypatch.setattr(rt.recorders, "stop_all", lambda: _noop())
    now = datetime.now().isoformat(timespec="seconds")
    id1 = rt.db.create_streamer(web_rid="1", sec_uid=None, unique_id="1", nickname="主播一", avatar_url="", signature="",
                                enabled=1, created_at=now)
    id2 = rt.db.create_streamer(web_rid="2", sec_uid=None, unique_id="2", nickname="主播二", avatar_url="", signature="",
                                enabled=1, created_at=now)
    id3 = rt.db.create_streamer(web_rid="3", sec_uid=None, unique_id="3", nickname="已停用", avatar_url="", signature="",
                                enabled=0, created_at=now)
    rt.scheduler.reload()
    calls = []

    async def fake_check(streamer, *, auto_start=False):
        calls.append((streamer["id"], auto_start))
        st = rt.scheduler.state_of(streamer["id"])
        st.live_status = "live" if streamer["id"] == id1 else "offline"
        return st

    monkeypatch.setattr(rt.scheduler, "check", fake_check)
    app = create_app(rt)
    with TestClient(app) as client:
        res = client.post("/api/streamers/check-all").json()
        assert res == {"checked": 3, "live": 1, "errors": 0, "limited": 0}
        assert sorted(calls) == [(id1, False), (id2, False), (id3, False)]
        assert all(auto is False for _, auto in calls)
        assert client.get("/api/recordings").json() == []  # 一键检测不会产生录制
