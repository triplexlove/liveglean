from datetime import datetime

import pytest

from app.db import Database
from app.settings import DEFAULT_SETTINGS, Settings, app_home, default_output_dir, find_ffmpeg


def test_env_overrides_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(tmp_path / "movies"))
    monkeypatch.setenv("DOUYIN_RECORDER_FFMPEG", str(tmp_path / "ffmpeg"))
    assert app_home() == tmp_path / "home"
    assert default_output_dir() == tmp_path / "movies"
    settings = Settings(Database(tmp_path / "app.db"))
    assert settings.output_dir() == tmp_path / "movies" and settings.output_dir().is_dir()
    # 不存在的环境变量路径不生效，回退到自动查找
    assert find_ffmpeg("").endswith("ffmpeg") and find_ffmpeg("") != str(tmp_path / "ffmpeg")
    (tmp_path / "ffmpeg").write_text("")
    assert find_ffmpeg("") == str(tmp_path / "ffmpeg")


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(Database(tmp_path / "app.db"))


def test_defaults_are_returned_and_persisted(settings, tmp_path):
    assert settings.get("record_format") == "mp4"
    assert settings.output_dir().name == "recordings"
    custom = tmp_path / "videos"
    settings.update({"output_dir": str(custom), "poll_interval_sec": 90})
    assert settings.output_dir() == custom
    again = Settings(settings._db)  # 重新加载
    assert again.get("poll_interval_sec") == 90
    assert again.output_dir() == custom


@pytest.mark.parametrize(
    "changes",
    [
        {"record_format": "avi"},
        {"video_quality": "4k"},
        {"video_quality": "compact", "record_format": "flv"},
        {"proxy_mode": "custom"},
        {"proxy_mode": "vpn"},
        {"poll_interval_sec": 5},
        {"poll_interval_sec": "abc"},
        {"min_free_gb": -1},
        {"keep_original": "maybe"},
        {"no_such_key": 1},
        {"output_dir": "/no/such/dir/anywhere"},
    ],
)
def test_invalid_changes_are_rejected_wholesale(settings, changes):
    before = settings.all()
    with pytest.raises(ValueError):
        settings.update(changes)
    assert settings.all() == before


def test_custom_proxy_requires_url_and_other_modes_clear_it(settings):
    settings.update({"proxy_mode": "custom", "proxy_url": " http://127.0.0.1:7897 "})
    assert settings.get("proxy_url") == "http://127.0.0.1:7897"
    settings.update({"proxy_mode": "direct"})
    assert settings.get("proxy_url") == ""
    assert set(settings.all()) == set(DEFAULT_SETTINGS)


def test_video_quality_defaults_and_switch(settings):
    assert settings.get("video_quality") == "standard"
    for quality in ("original", "compact", "standard"):
        settings.update({"video_quality": quality})
        assert settings.get("video_quality") == quality


def test_find_ffmpeg(settings):
    assert find_ffmpeg("/explicit/ffmpeg") == "/explicit/ffmpeg"
    assert find_ffmpeg("").endswith("ffmpeg")


def test_streamer_schedule_and_recording_roundtrip(tmp_path):
    db = Database(tmp_path / "app.db")
    sid = db.create_streamer(
        web_rid="123456789", sec_uid=None, unique_id="123456789", nickname="测试", avatar_url="",
        signature="", enabled=1, created_at=datetime.now().isoformat(timespec="seconds"),
    )
    assert db.find_streamer("123456789")["id"] == sid
    db.replace_schedules(sid, [{"days": [4, 0], "start": "09:55", "end": "12:00", "hard_stop": True}])
    assert db.list_schedules(sid) == [
        {"id": 1, "streamer_id": sid, "days_of_week": "0,4", "start_time": "09:55", "end_time": "12:00", "hard_stop": 1}
    ]
    assert db.all_schedules()[sid][0]["days_of_week"] == "0,4"

    rid = db.create_recording(
        streamer_id=sid, streamer_name="测试", room_id="1", title="标题",
        started_at=datetime.now().isoformat(timespec="seconds"),
    )
    assert db.fail_stale_recordings("服务重启，录制中断") == 1
    assert db.fail_stale_recordings("x") == 0
    db.update_recording(rid, status="completed", parts=["/a.ts", "/b.ts"], size_bytes=10, duration_sec=1.5)
    rec = db.get_recording(rid)
    assert rec["status"] == "completed" and rec["parts"] == ["/a.ts", "/b.ts"]
    assert db.list_recordings(status="completed")[0]["id"] == rid

    # 删除主播：时段和运行状态跟着删，录像记录保留
    db.save_state(sid, {"live_status": "offline", "title": ""})
    db.delete_streamer(sid)
    assert db.get_streamer(sid) is None
    assert db.list_schedules(sid) == []
    assert db.get_state(sid) is None
    assert db.get_recording(rid)["streamer_id"] is None

def test_poll_interval_default_and_legacy_migration(tmp_path):
    db = Database(tmp_path / "app.db")
    assert Settings(db).get("poll_interval_sec") == 300

    old_db = Database(tmp_path / "old.db")
    old_db.save_settings({"poll_interval_sec": 60})
    migrated = Settings(old_db)
    assert migrated.get("poll_interval_sec") == 300
    assert migrated.get("poll_interval_migrated") is True

    # 迁移完成后，用户再次手动改成 60 秒不会再被自动改回去
    migrated.update({"poll_interval_sec": 60})
    assert Settings(old_db).get("poll_interval_sec") == 60

