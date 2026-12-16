import plistlib
from pathlib import Path

from fastapi.testclient import TestClient

import app.legacy_app as legacy_mod
from app.api import create_app
from app.legacy_app import LEGACY_BUNDLE_ID, find_legacy_apps, remove_legacy_apps
from app.runtime import Runtime


def make_app_bundle(parent: Path, name: str, *, bundle_id: str, version: str = "0.9.1") -> Path:
    app = parent / name
    (app / "Contents").mkdir(parents=True)
    info = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleShortVersionString": version,
        "CFBundleName": Path(name).stem,
    }
    with (app / "Contents" / "Info.plist").open("wb") as fh:
        plistlib.dump(info, fh)
    return app


def test_find_legacy_apps_only_matches_known_old_bundle(tmp_path, monkeypatch):
    apps_dir = tmp_path / "Applications"
    apps_dir.mkdir()
    old_app = make_app_bundle(apps_dir, "直播录制.app", bundle_id=LEGACY_BUNDLE_ID, version="0.9.1")
    # 同名但 bundle ID 不同，不能误删
    make_app_bundle(apps_dir, "拾播.app", bundle_id=LEGACY_BUNDLE_ID, version="0.9.2")
    other_dir = tmp_path / "Other"
    other_dir.mkdir()
    make_app_bundle(other_dir, "直播录制.app", bundle_id="com.example.other", version="1.0")
    # 符号链接不能当作旧版 App
    link_dir = tmp_path / "Links"
    link_dir.mkdir()
    (link_dir / "直播录制.app").symlink_to(old_app, target_is_directory=True)

    monkeypatch.setattr(legacy_mod, "current_app_bundle", lambda: apps_dir / "拾播.app")
    found = find_legacy_apps([apps_dir, other_dir, link_dir])
    assert len(found) == 1
    assert found[0]["path"] == str(old_app)
    assert found[0]["name"] == "直播录制.app"
    assert found[0]["version"] == "0.9.1"
    assert found[0]["bundle_id"] == LEGACY_BUNDLE_ID


def test_remove_legacy_app_moves_to_trash_and_preserves_data(tmp_path, monkeypatch):
    apps_dir = tmp_path / "Applications"
    apps_dir.mkdir()
    old_app = make_app_bundle(apps_dir, "直播录制.app", bundle_id=LEGACY_BUNDLE_ID)
    (old_app / "Contents" / "MacOS").mkdir()
    (old_app / "Contents" / "MacOS" / "DouyinRecorder").write_bytes(b"binary")
    # 模拟用户数据：移除旧 App 后必须原样保留
    data_dir = tmp_path / "home" / "Library" / "Application Support" / "DouyinLiveRecorder"
    data_dir.mkdir(parents=True)
    db_file = data_dir / "data" / "app.db"
    db_file.parent.mkdir()
    db_file.write_bytes(b"settings-and-recordings")
    recordings_dir = tmp_path / "Movies" / "抖音直播录像"
    recordings_dir.mkdir(parents=True)
    video = recordings_dir / "video.mp4"
    video.write_bytes(b"video-bytes")
    trash = tmp_path / "Trash"
    monkeypatch.setattr(legacy_mod, "current_app_bundle", lambda: None)

    res = remove_legacy_apps([apps_dir], trash_dir=trash)
    assert len(res["removed"]) == 1 and res["errors"] == [] and res["remaining"] == []
    assert not old_app.exists()
    moved = Path(res["removed"][0]["trash_path"])
    assert moved.exists() and moved.parent == trash
    assert (moved / "Contents" / "MacOS" / "DouyinRecorder").read_bytes() == b"binary"
    # 数据目录、录像和数据库内容完全未动
    assert db_file.read_bytes() == b"settings-and-recordings"
    assert video.read_bytes() == b"video-bytes"

    # 废纸篓已有同名时自动加序号，不覆盖旧文件
    second = make_app_bundle(apps_dir, "直播录制.app", bundle_id=LEGACY_BUNDLE_ID)
    res2 = remove_legacy_apps([apps_dir], trash_dir=trash)
    assert len(res2["removed"]) == 1
    assert not second.exists()
    assert Path(res2["removed"][0]["trash_path"]).name == "直播录制 (2).app"
    assert moved.exists()


def test_legacy_app_api_detects_and_removes(tmp_path, monkeypatch):
    home = tmp_path / "home"
    rec_root = tmp_path / "recordings"
    rec_root.mkdir()
    apps_dir = tmp_path / "Applications"
    apps_dir.mkdir()
    old_app = make_app_bundle(apps_dir, "直播录制.app", bundle_id=LEGACY_BUNDLE_ID, version="0.9.1")
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(home))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(rec_root))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(legacy_mod, "candidate_roots", lambda: [apps_dir])
    monkeypatch.setattr(legacy_mod, "current_app_bundle", lambda: apps_dir / "拾播.app")
    import app.api as api_mod
    monkeypatch.setattr(api_mod, "current_app_bundle", lambda: apps_dir / "拾播.app")

    rt = Runtime()

    async def noop():
        return None

    for name in ("start", "stop"):
        monkeypatch.setattr(rt.scheduler, name, noop)
        monkeypatch.setattr(rt.analysis, name, noop)
        monkeypatch.setattr(rt.retention, name, noop)
    monkeypatch.setattr(rt.recorders, "stop_all", noop)

    app = create_app(rt)
    with TestClient(app) as client:
        status = client.get("/api/legacy-app")
        assert status.status_code == 200
        data = status.json()
        assert data["found"] is True
        assert data["apps"][0]["path"] == str(old_app)
        assert data["apps"][0]["version"] == "0.9.1"
        assert data["current_app"].endswith("拾播.app")

        removed = client.post("/api/legacy-app/remove")
        assert removed.status_code == 200
        result = removed.json()
        assert len(result["removed"]) == 1 and result["errors"] == [] and result["remaining"] == []
        assert not old_app.exists()
        assert (home / ".Trash" / "直播录制.app").is_dir()
        assert client.get("/api/legacy-app").json()["found"] is False
