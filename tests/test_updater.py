import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.db import Database
from app.settings import DEFAULT_UPDATE_MANIFEST_URL, LEGACY_UPDATE_MANIFEST_URL, Settings
from app.updater import (
    UpdateError,
    check_for_update,
    is_newer,
    manifest_candidates,
    parse_version,
    proxied_download_url,
)


class _ManifestHandler(BaseHTTPRequestHandler):
    payload = b"{}"
    status = 200

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.payload
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(payload: dict, status: int = 200):
    _ManifestHandler.payload = json.dumps(payload).encode("utf-8")
    _ManifestHandler.status = status
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ManifestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/latest.json"


def test_version_parsing_and_comparison():
    assert parse_version("v0.9.1") == (0, 9, 1)
    assert is_newer("0.9.1", "0.9.0") is True
    assert is_newer("0.10.0", "0.9.9") is True
    assert is_newer("0.9.0", "0.9.0") is False
    assert is_newer("0.8.9", "0.9.0") is False
    with pytest.raises(UpdateError):
        parse_version("abc")


def test_check_for_update_reads_manifest_and_validates_urls(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    manifest = {
        "version": "0.10.0",
        "notes": "修复若干问题",
        "published_at": "2026-12-20",
        "download_url": "https://example.com/LiveGlean-0.10.0-arm64.dmg",
        "release_url": "https://example.com/releases/v0.10.0",
        "sha256": "abc",
    }
    server, url = _serve(manifest)
    try:
        settings.update({"update_manifest_url": url})
        info = asyncio.run(check_for_update(settings))
        assert info["update_available"] is True
        assert info["latest_version"] == "0.10.0" and info["download_url"].endswith(".dmg")
        assert info["notes"] == "修复若干问题"
    finally:
        server.shutdown()
        server.server_close()


def test_check_for_update_handles_same_old_invalid_and_http_errors(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    from app import __version__

    server, url = _serve({"version": __version__, "notes": ""})
    try:
        settings.update({"update_manifest_url": url})
        assert asyncio.run(check_for_update(settings))["update_available"] is False
    finally:
        server.shutdown()
        server.server_close()

    server, url = _serve({"version": "0.9.1", "download_url": "javascript:alert(1)"})
    try:
        settings.update({"update_manifest_url": url})
        info = asyncio.run(check_for_update(settings))
        assert info["download_url"] == ""  # 只接受 http/https 下载地址
    finally:
        server.shutdown()
        server.server_close()

    server, url = _serve({"error": "not found"}, status=404)
    try:
        settings.update({"update_manifest_url": url})
        with pytest.raises(UpdateError, match="HTTP 404"):
            asyncio.run(check_for_update(settings))
    finally:
        server.shutdown()
        server.server_close()

    settings.update({"update_manifest_url": "https://example.invalid/latest.json", "proxy_mode": "direct"})
    with pytest.raises(UpdateError):
        asyncio.run(check_for_update(settings))


def test_default_manifest_uses_mirror_with_fallbacks_and_migrates_legacy(tmp_path):
    assert DEFAULT_UPDATE_MANIFEST_URL.startswith("https://gh-proxy.com/https://raw.githubusercontent.com/")
    candidates = manifest_candidates(DEFAULT_UPDATE_MANIFEST_URL)
    assert candidates[0] == DEFAULT_UPDATE_MANIFEST_URL
    assert any(c.startswith("https://ghfast.top/") for c in candidates)
    assert candidates[-1] == LEGACY_UPDATE_MANIFEST_URL
    # 旧版保存的直连默认地址会自动迁移到镜像默认地址
    db = Database(tmp_path / "app.db")
    db.save_settings({"update_manifest_url": LEGACY_UPDATE_MANIFEST_URL})
    assert Settings(db).get("update_manifest_url") == DEFAULT_UPDATE_MANIFEST_URL
    # 自定义地址原样请求，不做镜像改写
    assert manifest_candidates("https://example.com/latest.json") == ["https://example.com/latest.json"]
    # 通过镜像获取清单时，GitHub 下载链接也走同一镜像
    dl = "https://github.com/triplexlove/liveglean/releases/download/v1.0.0/LiveGlean-1.0.0-arm64.dmg"
    assert proxied_download_url(dl, DEFAULT_UPDATE_MANIFEST_URL) == "https://gh-proxy.com/" + dl
    assert proxied_download_url(dl, LEGACY_UPDATE_MANIFEST_URL) == dl
