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
