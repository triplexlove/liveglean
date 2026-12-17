from pathlib import Path

import pytest

from app.db import Database
from app.recorder import SCALE_FILTER, RecorderManager
from app.settings import Settings


@pytest.fixture
def manager(tmp_path):
    db = Database(tmp_path / "app.db")
    return RecorderManager(db, Settings(db), client=None), db


def cmd_of(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


def test_original_copies_stream_without_reencoding(manager):
    mgr, _ = manager
    cmd = mgr.ffmpeg_cmd("http://example/a.flv", Path("/tmp/a.ts"), "original")
    assert cmd_of(cmd, "-c") == "copy"
    assert "-c:v" not in cmd and "-vf" not in cmd


def test_standard_encodes_h264_720p30(manager):
    mgr, _ = manager
    assert "force_divisible_by=2" in SCALE_FILTER  # 1088x1920 这类源缩放后可能是 720x1271，libx264 要求偶数
    cmd = mgr.ffmpeg_cmd("http://example/a.flv", Path("/tmp/a.ts"), "standard")
    assert cmd_of(cmd, "-c:v") == "libx264"
    assert cmd_of(cmd, "-preset") == "veryfast"
    assert cmd_of(cmd, "-crf") == "24"
    assert SCALE_FILTER in cmd
    assert cmd_of(cmd, "-c:a") == "copy"


def test_compact_encodes_hevc_with_hardware_encoder(manager):
    mgr, _ = manager
    cmd = mgr.ffmpeg_cmd("http://example/a.flv", Path("/tmp/a.ts"), "compact")
    assert cmd_of(cmd, "-c:v") == "hevc_videotoolbox"
    assert cmd_of(cmd, "-allow_sw") == "1"
    assert cmd_of(cmd, "-b:v") == "450k"
    assert SCALE_FILTER in cmd
    assert cmd_of(cmd, "-c:a") == "copy"


def test_friendly_recording_error_hides_technical_cdn_timeout():
    from app.recorder import friendly_recording_error

    raw = ("反复无法拉流：[tcp @ 0x600002d6e6d0] Connection to tcp://"
           "pull-cold-f5.douyincdn.com:80 failed: Operation timed out")
    saved = friendly_recording_error(raw, saved=True)
    assert "直播画面连接超时" in saved and "已保存已录内容" in saved
    assert "pull-cold-f5" not in saved and "tcp @" not in saved
    unsaved = friendly_recording_error(raw, saved=False)
    assert "直播画面连接超时" in unsaved and "暂未录到内容" in unsaved
    assert "已保存已录内容" not in unsaved
    # 已经是友好文案时保持不变，普通业务错误不被改写
    assert friendly_recording_error(saved, saved=True) == saved
    assert friendly_recording_error("录制异常：boom", saved=True) == "录制异常：boom"


def test_stream_url_candidates_rotate_away_from_failed_cdn_host():
    from app.douyin.room import RoomInfo
    from app.recorder import choose_stream_url, stream_url_candidates

    room = RoomInfo(
        web_rid="1",
        stream_url="http://pull-a.douyincdn.com/live/primary.flv",
        stream_urls={
            "flv": {
                "FULL_HD1": "http://pull-a.douyincdn.com/live/primary.flv",
                "HD1": "http://pull-b.douyincdn.com/live/hd.flv",
            },
            "hls": {"FULL_HD1": "http://pull-c.douyincdn.com/live/hd.m3u8"},
        },
    )
    candidates = stream_url_candidates(room)
    assert candidates == [
        "http://pull-a.douyincdn.com/live/primary.flv",
        "http://pull-b.douyincdn.com/live/hd.flv",
        "http://pull-c.douyincdn.com/live/hd.m3u8",
    ]
    assert choose_stream_url(room, {}) == candidates[0]
    assert choose_stream_url(room, {"pull-a.douyincdn.com": 1}) == candidates[1]
    assert choose_stream_url(room, {"pull-a.douyincdn.com": 1, "pull-b.douyincdn.com": 1}) == candidates[2]
    assert choose_stream_url(room, {"pull-a.douyincdn.com": 1, "pull-b.douyincdn.com": 1,
                                    "pull-c.douyincdn.com": 1}) == candidates[0]
