import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

import app.diagnostics as diagnostics_mod
from app import __version__
from app.api import create_app
from app.db import Database
from app.diagnostics import repair_environment, run_diagnostics
from app.runtime import Runtime
from app.settings import Settings


def test_diagnostics_report_and_repairs_missing_dir_and_temp_files(tmp_path, monkeypatch):
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(tmp_path / "recordings"))
    db = Database(tmp_path / "home" / "data" / "app.db")
    settings = Settings(db)
    out = tmp_path / "recordings"
    settings.update({"output_dir": str(out)})
    out.rmdir()  # 模拟保存目录被误删

    # 模拟上次 AI 分析遗留的临时音频目录（超过 6 小时）
    stale = tmp_path / "home" / "tmp" / "ai-old-task"
    stale.mkdir(parents=True)
    (stale / "audio.wav").write_bytes(b"x" * 100)
    old_time = time.time() - 12 * 3600
    os.utime(stale, (old_time, old_time))

    report = run_diagnostics(db, settings, port=8765)
    checks = {c["id"]: c for c in report["checks"]}
    assert report["environment"]["version"] == __version__
    assert checks["service"]["status"] == "ok" and "8765" in checks["service"]["detail"]
    assert checks["database"]["status"] == "ok"
    assert checks["output_dir"]["status"] == "error" and checks["output_dir"]["fixable"] is True
    assert checks["temp_files"]["status"] == "warning" and checks["temp_files"]["fixable"] is True
    assert report["fixable"] >= 2

    result = repair_environment(db, settings)
    assert out.exists()
    assert not stale.exists()
    assert any("保存目录" in a for a in result["actions"])
    assert any("临时目录" in a for a in result["actions"])
    assert result["errors"] == []

    after = run_diagnostics(db, settings, port=8765)
    checks2 = {c["id"]: c for c in after["checks"]}
    assert checks2["output_dir"]["status"] == "ok"
    assert checks2["temp_files"]["status"] == "ok"


def test_diagnostics_detects_and_repairs_missing_exec_permission(tmp_path, monkeypatch):
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(tmp_path / "recordings"))
    db = Database(tmp_path / "home" / "data" / "app.db")
    settings = Settings(db)
    settings.update({"output_dir": str(tmp_path / "recordings")})
    fake_helper = tmp_path / "speech_transcribe"
    fake_helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_helper.chmod(0o644)
    monkeypatch.setattr(diagnostics_mod, "find_speech_helper", lambda: str(fake_helper))
    # 让 macOS 版本检查通过（测试机通常是 macOS 26+，这里显式模拟）
    monkeypatch.setattr(diagnostics_mod.platform, "mac_ver", lambda: ("26.0", ("", "", ""), "arm64"))

    checks = {c["id"]: c for c in run_diagnostics(db, settings)["checks"]}
    assert checks["speech_helper"]["status"] == "error" and checks["speech_helper"]["fixable"] is True
    res = repair_environment(db, settings)
    assert os.access(fake_helper, os.X_OK)
    assert any("执行权限" in a for a in res["actions"])
    checks2 = {c["id"]: c for c in run_diagnostics(db, settings)["checks"]}
    assert checks2["speech_helper"]["status"] == "ok"


def test_diagnostics_api(tmp_path, monkeypatch):
    home = tmp_path / "home"
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir()
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(home))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(rec_dir))
    rt = Runtime()

    async def noop():
        return None

    for name in ("start", "stop"):
        monkeypatch.setattr(rt.scheduler, name, lambda: noop())
        monkeypatch.setattr(rt.analysis, name, lambda: noop())
        monkeypatch.setattr(rt.retention, name, lambda: noop())
    monkeypatch.setattr(rt.recorders, "stop_all", lambda: noop())
    import app.api as api_mod

    async def fake_update(_settings):
        return {"current_version": __version__, "latest_version": __version__, "update_available": False,
                "notes": "", "download_url": "", "release_url": ""}

    monkeypatch.setattr(api_mod, "check_for_update", fake_update)
    app = create_app(rt)
    with TestClient(app) as client:
        res = client.get("/api/diagnostics")
        assert res.status_code == 200
        data = res.json()
        ids = [c["id"] for c in data["checks"]]
        assert "service" in ids and "output_dir" in ids and "ffmpeg" in ids
        assert data["environment"]["version"] == __version__
        repaired = client.post("/api/diagnostics/repair")
        assert repaired.status_code == 200
        body = repaired.json()
        assert isinstance(body["repaired"], list) and isinstance(body["repair_errors"], list)
        assert "checks" in body
        upd = client.get("/api/update/check")
        assert upd.status_code == 200 and upd.json()["update_available"] is False
        assert client.get("/api/settings").json()["app_version"] == __version__
