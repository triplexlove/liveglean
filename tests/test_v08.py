import asyncio
import io
import json
import threading
import zipfile
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai_analysis import (
    AnalysisError,
    AnalysisManager,
    fetch_ai_models,
    normalize_ai_base_url,
    normalize_knowledge_answer,
    retrieve_knowledge_candidates,
    test_ai_connection as check_ai_connection,
)
from app.api import create_app
from app.db import Database
from app.exports import build_batch_zip, build_recording_markdown
from app.maintenance import RetentionManager
from app.runtime import Runtime
from app.settings import Settings


# ---------- 测试用最小 OpenAI 兼容服务 ----------

class _MockAIHandler(BaseHTTPRequestHandler):
    reject_reasoning_effort = False

    def log_message(self, *args):
        pass

    def _send(self, code: int, obj: dict):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/v1/models", "/models", "/api/coding/paas/v4/models"):
            if self.headers.get("Authorization") != "Bearer good":  # noqa: S105
                self._send(401, {"error": "invalid key"})
                return
            self._send(200, {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}, {"id": "custom-model"}]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if self.path not in ("/v1/chat/completions", "/api/coding/paas/v4/chat/completions"):
            self._send(404, {"error": "not found"})
            return
        if self.headers.get("Authorization") != "Bearer good":  # noqa: S105
            self._send(401, {"error": "invalid key"})
            return
        payload = json.loads(raw.decode("utf-8") or "{}")
        if self.reject_reasoning_effort and "reasoning_effort" in payload:
            self._send(400, {"error": "unknown field reasoning_effort"})
            return
        content = "OK"
        prompt = ""
        try:
            prompt = payload["messages"][0]["content"]
        except (KeyError, IndexError, TypeError):
            pass
        if "只输出一个 JSON 对象" in prompt:
            content = json.dumps({"summary": "测试摘要", "topics": ["测试"], "key_points": [{"text": "要点", "at": 1}], "qa": []})
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": content}}], "usage": {"total_tokens": 1}})


@pytest.fixture()
def mock_ai():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAIHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}/v1"
    server.shutdown()
    server.server_close()


def add_rec(db: Database, *, title: str, streamer: str = "主播甲", started_at: str = "2026-12-10T10:00:00",
            status: str = "stopped", size: int = 100, duration: int = 60, file_path: str = "",
            ai_status: str = "completed", streamer_id=None) -> int:
    rid = db.create_recording(streamer_id=streamer_id, streamer_name=streamer, room_id="1", title=title, started_at=started_at)
    db.update_recording(rid, status=status, size_bytes=size, duration_sec=duration, file_path=file_path, ai_status=ai_status)
    return rid


# ---------- AI 配置：模型动态列表 / 测试连接 ----------

def test_ai_base_url_normalization():
    assert normalize_ai_base_url(" https://api.deepseek.com/v1/chat/completions/ ") == "https://api.deepseek.com/v1"
    assert normalize_ai_base_url("https://api.deepseek.com/v1/") == "https://api.deepseek.com/v1"


def test_fetch_ai_models_is_dynamic_and_friendly_errors(mock_ai):
    models = asyncio.run(fetch_ai_models(mock_ai, "good"))
    assert models == ["custom-model", "deepseek-chat", "deepseek-reasoner"]
    with pytest.raises(AnalysisError, match="API Key 无效"):
        asyncio.run(fetch_ai_models(mock_ai, "bad"))
    with pytest.raises(AnalysisError, match="请先填写 AI 接口地址"):
        asyncio.run(fetch_ai_models("", "good"))


def test_glm_coding_plan_preset_endpoint_dynamic_models_and_test(mock_ai):
    root = mock_ai[: -len("/v1")]
    glm_base = f"{root}/api/coding/paas/v4"
    assert normalize_ai_base_url(glm_base + "/chat/completions") == glm_base
    models = asyncio.run(fetch_ai_models(glm_base, "good"))
    assert "custom-model" in models and "deepseek-chat" in models
    res = asyncio.run(check_ai_connection(glm_base, "custom-model", "good"))
    assert res["ok"] is True and res["model"] == "custom-model"
    with pytest.raises(AnalysisError, match="API Key 无效"):
        asyncio.run(check_ai_connection(glm_base, "custom-model", "bad"))


def test_ai_connection_success_and_failure(mock_ai):
    res = asyncio.run(check_ai_connection(mock_ai, "deepseek-chat", "good"))
    assert res["ok"] is True and res["model"] == "deepseek-chat" and res["latency_ms"] >= 0
    with pytest.raises(AnalysisError, match="API Key 无效"):
        asyncio.run(check_ai_connection(mock_ai, "deepseek-chat", "bad"))
    with pytest.raises(AnalysisError, match="请先选择或填写模型"):
        asyncio.run(check_ai_connection(mock_ai, "", "good"))


def test_call_llm_drops_optional_params_for_compat(mock_ai, tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    settings.update({"ai_base_url": mock_ai, "ai_model": "custom-model", "ai_api_key": "good"})
    manager = AnalysisManager(db, settings)
    old = _MockAIHandler.reject_reasoning_effort
    _MockAIHandler.reject_reasoning_effort = True
    try:
        obj, usage = asyncio.run(manager._call_llm("只输出一个 JSON 对象：{\"summary\": \"ok\"}"))
        assert obj["summary"] == "测试摘要" and usage["total_tokens"] == 1
    finally:
        _MockAIHandler.reject_reasoning_effort = old


# ---------- 自动清理：默认开启、删视频留文字 ----------

def test_retention_defaults_and_cleanup(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    assert settings.get("retention_enabled") is True
    assert settings.get("retention_days") == 30
    out = tmp_path / "recordings"
    settings.update({"output_dir": str(out)})
    now = datetime.now()
    old_date = (now - timedelta(days=40)).isoformat(timespec="seconds")
    recent_date = (now - timedelta(days=2)).isoformat(timespec="seconds")

    old_file = out / "old.mp4"
    old_file.write_bytes(b"x" * 123)
    rid_old = add_rec(db, title="旧录像", started_at=old_date, size=123, file_path=str(old_file))
    db.save_transcript(rid_old, "apple-speech", "zh", 60, [{"start": 0, "end": 2, "text": "旧录像的转写内容"}])
    db.save_ai_report(rid_old, None, "旧录像摘要", ["主题"], [{"text": "要点", "at": 1}], "m", "apple-speech", {}, [])

    keep_file = out / "keep.mp4"
    keep_file.write_bytes(b"k" * 10)
    rid_keep = add_rec(db, title="最近录像", started_at=recent_date, size=10, file_path=str(keep_file))

    active_file = out / "active.ts"
    active_file.write_bytes(b"a" * 10)
    rid_active = add_rec(db, title="录制中", started_at=old_date, status="recording", size=10, file_path=str(active_file))

    queued_file = out / "queued.mp4"
    queued_file.write_bytes(b"q" * 10)
    rid_queued = add_rec(db, title="AI 处理中", started_at=old_date, size=10, file_path=str(queued_file), ai_status="queued")

    manager = RetentionManager(db, settings)
    preview = manager.preview()
    assert preview["pending_count"] == 1 and preview["pending_bytes"] == 123

    res = manager.run(force=True)
    assert res["cleaned"] == 1 and res["freed_bytes"] == 123 and res["files_removed"] == 1
    assert not old_file.exists()
    rec = db.get_recording(rid_old)
    assert rec["video_cleaned_at"] and rec["file_path"] is None and rec["size_bytes"] == 0
    assert rec["original_size_bytes"] == 123
    # 文字内容仍保留：转写、报告、搜索
    assert db.get_transcript(rid_old)["segments"][0]["text"] == "旧录像的转写内容"
    assert db.get_ai_report(rid_old)["summary"] == "旧录像摘要"
    assert [r["id"] for r in db.query_recordings(q="旧录像的转写")[0]] == [rid_old]
    # 最近、录制中、AI 排队中不清理
    assert keep_file.exists() and active_file.exists() and queued_file.exists()
    summary = db.storage_summary()
    assert summary["cleaned_count"] == 1 and summary["cleaned_bytes"] == 123 and summary["missing_count"] == 0
    assert settings.get("retention_last_cleaned_count") == 1 and settings.get("retention_last_freed_bytes") == 123
    # 同一天不重复自动执行
    assert manager.run(force=False)["skipped"] is True

    # 关闭后自动不执行；手动 ignore_enabled 仍可清理
    old2 = out / "old2.mp4"
    old2.write_bytes(b"y" * 50)
    rid_old2 = add_rec(db, title="旧录像2", started_at=old_date, size=50, file_path=str(old2))
    settings.update({"retention_enabled": False})
    assert manager.run(force=False, now=now + timedelta(days=1))["skipped"] is True
    assert old2.exists()
    res2 = manager.run(force=True, ignore_enabled=True, now=now + timedelta(days=1))
    assert res2["cleaned"] == 1 and not old2.exists() and db.get_recording(rid_old2)["video_cleaned_at"]


# ---------- Markdown 导出 ----------

def make_rich_recording(db: Database, tmp_path) -> int:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"video")
    rid = add_rec(db, title="教育政策直播", started_at="2026-12-10T10:00:00", size=5, duration=120, file_path=str(video))
    db.save_transcript(rid, "apple-speech", "zh", 120, [
        {"start": 0, "end": 5, "text": "大家好，今天讲生育政策。"},
        {"start": 60, "end": 70, "text": "一对夫妻可以生育三个子女，这是法律规定。"},
    ])
    db.save_ai_report(rid, None, "讲解生育政策", ["政策", "法律"], [{"text": "一对夫妻可生育三个子女", "at": 60}],
                      "deepseek-chat", "apple-speech", {},
                      [{"question": "可以生几个？", "answer": "三个", "answer_quote": "一对夫妻可以生育三个子女",
                        "asked_at": 50, "answered_at": 60, "answered_at_end": 70, "status": "answered",
                        "confidence": 0.9, "askers": ["甲"], "verified": True}])
    db.save_recording_question(rid, "生育政策怎么说？", "一对夫妻可以生育三个子女。",
                               [{"start": 60, "end": 70, "quote": "一对夫妻可以生育三个子女", "verified": True}], 0.9, True)
    return rid


def test_markdown_single_and_batch_export(tmp_path):
    db = Database(tmp_path / "app.db")
    rid = make_rich_recording(db, tmp_path)
    rec = db.get_recording(rid)
    md = build_recording_markdown(db, rec)
    assert "# 教育政策直播" in md and "## 一句话总结" in md and "讲解生育政策" in md
    assert "[01:00] 一对夫妻可生育三个子女" in md
    assert "主播原话" in md and "一对夫妻可以生育三个子女" in md
    assert "## 向这场录屏提问" in md and "00:00" in md
    assert "## 转写全文" in md and "大家好，今天讲生育政策。" in md
    data, count = build_batch_zip(db)
    assert count == 1
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        assert len(names) == 1 and names[0].endswith(".md")
        assert "教育政策直播" in zf.read(names[0]).decode("utf-8")

    # 视频被自动清理后仍可导出，并标注视频已清理
    db.mark_video_cleaned(rid, "2026-12-16T10:00:00", 5)
    md2 = build_recording_markdown(db, db.get_recording(rid))
    assert "已按保留策略清理" in md2 and "一对夫妻可以生育三个子女" in md2


# ---------- 跨场知识库检索与提问 ----------

def make_knowledge_db(tmp_path):
    db = Database(tmp_path / "app.db")
    rid1 = add_rec(db, title="教育政策直播", streamer="主播甲", started_at="2026-12-10T10:00:00")
    db.save_transcript(rid1, "apple-speech", "zh", 120, [
        {"start": 0, "end": 4, "text": "大家好，今天讲生育政策。"},
        {"start": 10, "end": 16, "text": "一对夫妻可以生育三个子女，这是法律规定。"},
        {"start": 80, "end": 85, "text": "西葫芦不用焯水，直接生炒。"},
    ])
    db.save_ai_report(rid1, None, "教育政策讲解", ["政策"], [{"text": "生育政策", "at": 10}], "m", "apple-speech", {},
                      [{"question": "事业编可以看吗？", "answer": "可以", "answer_quote": "大家好，今天讲生育政策",
                        "asked_at": 5, "answered_at": 10, "answered_at_end": 16, "status": "answered",
                        "confidence": 0.9, "askers": ["甲"], "verified": True}])
    rid2 = add_rec(db, title="做饭直播", streamer="主播乙", started_at="2026-12-01T10:00:00")
    db.save_transcript(rid2, "apple-speech", "zh", 60, [{"start": 0, "end": 4, "text": "西葫芦不用焯水，直接生炒。"}])
    db.save_ai_report(rid2, None, "做饭", ["做菜"], [], "m", "apple-speech", {}, [])
    return db, rid1, rid2


def test_retrieve_knowledge_candidates_and_filters(tmp_path):
    db, rid1, rid2 = make_knowledge_db(tmp_path)
    cands, scope = retrieve_knowledge_candidates(db, "生育政策怎么规定的？")
    assert cands and all(c["recording_id"] == rid1 for c in cands)
    assert scope["recordings_searched"] == 2 and scope["matched_recordings"] == 1 and scope["matched_sources"] >= 1
    first = cands[0]
    assert first["source_id"] == "S1" and first["kind"] in ("qa", "transcript")
    assert first["start"] >= 0 and first["end"] >= first["start"]
    # 按主播/日期筛选
    cands2, scope2 = retrieve_knowledge_candidates(db, "西葫芦怎么炒？", streamer_id=999)
    assert cands2 == [] and scope2["recordings_searched"] == 0
    cands3, _ = retrieve_knowledge_candidates(db, "西葫芦怎么炒？", date_from="2026-12-05")
    assert cands3 and all(c["recording_id"] == rid1 for c in cands3)
    # 无匹配词
    cands4, scope4 = retrieve_knowledge_candidates(db, "量子力学怎么解释")
    assert cands4 == [] and scope4["matched_sources"] == 0
    # 宽泛问题（没有具体实词）用最近几场录像的本场笔记兜底
    broad, bscope = retrieve_knowledge_candidates(db, "这些直播里讲了哪些题？")
    assert broad and broad[0]["kind"] == "note" and bscope.get("fallback") is True


def test_normalize_knowledge_answer_requires_verified_citation():
    candidates = [{"source_id": "S1", "recording_id": 7, "title": "T", "streamer_name": "S", "started_at": "2026-12-10T10:00:00",
                   "kind": "transcript", "start": 10.0, "end": 16.0, "text": "一对夫妻可以生育三个子女，这是法律规定。"}]
    ok = normalize_knowledge_answer(
        {"answer": "可以生三个", "found": True, "confidence": 0.8,
         "citations": [{"source_id": "s1", "quote": "一对夫妻可以生育三个子女"}]}, candidates)
    assert ok["found"] is True and ok["citations"][0]["recording_id"] == 7
    assert ok["citations"][0]["verified"] is True and ok["citations"][0]["start"] == 10.0
    bad_quote = normalize_knowledge_answer(
        {"answer": "编的", "found": True, "citations": [{"source_id": "S1", "quote": "完全不存在的话"}]}, candidates)
    assert bad_quote["found"] is True and bad_quote["citations"][0]["verified"] is False
    no_cite = normalize_knowledge_answer({"answer": "我猜的", "found": True, "citations": []}, candidates)
    assert no_cite["found"] is False and "没有找到" in no_cite["answer"] and no_cite["citations"] == []
    no_found = normalize_knowledge_answer({"answer": "没有提到", "found": False,
                                           "citations": [{"source_id": "S1", "quote": "一对夫妻"}]}, candidates)
    assert no_found["found"] is False and no_found["citations"] == []


def test_ask_knowledge_with_fake_llm_and_no_match(tmp_path, monkeypatch):
    db, rid1, _rid2 = make_knowledge_db(tmp_path)
    settings = Settings(db)
    manager = AnalysisManager(db, settings)
    calls = []

    async def fake_call(prompt):
        calls.append(prompt)
        return ({
            "answer": "一对夫妻可以生育三个子女。", "found": True, "confidence": 0.9,
            "citations": [{"source_id": "S1", "quote": "一对夫妻可以生育三个子女"}],
        }, {"total_tokens": 1})

    monkeypatch.setattr(manager, "_call_llm", fake_call)
    res = asyncio.run(manager.ask_knowledge("生育政策怎么规定？"))
    assert res["found"] is True and res["citations"][0]["recording_id"] == rid1
    assert res["citations"][0]["verified"] is True
    assert res["scope"]["recordings_searched"] == 2
    assert "一对夫妻可以生育三个子女" in calls[0] and "source_id" in calls[0]

    calls.clear()
    miss = asyncio.run(manager.ask_knowledge("量子力学怎么解释"))
    assert miss["found"] is False and miss["citations"] == [] and "没有找到" in miss["answer"]
    assert calls == []  # 本地没召回就不调用 LLM

    with pytest.raises(AnalysisError, match="筛选范围内没有可检索"):
        asyncio.run(manager.ask_knowledge("西葫芦", streamer_id=999))


# ---------- API 集成 ----------

def _noop():
    async def run():
        return None
    return run()


def make_runtime(tmp_path, monkeypatch):
    home = tmp_path / "home"
    rec_dir = tmp_path / "recordings"
    rec_dir.mkdir()
    monkeypatch.setenv("DOUYIN_RECORDER_HOME", str(home))
    monkeypatch.setenv("DOUYIN_RECORDER_RECORDINGS", str(rec_dir))
    rt = Runtime()
    for name in ("start", "stop"):
        monkeypatch.setattr(rt.scheduler, name, lambda: _noop())
        monkeypatch.setattr(rt.analysis, name, lambda: _noop())
        monkeypatch.setattr(rt.retention, name, lambda: _noop())
    monkeypatch.setattr(rt.recorders, "stop_all", lambda: _noop())
    monkeypatch.setattr(rt.db, "fail_stale_recordings", lambda *a, **k: 0)
    return rt, rec_dir


def test_v08_api_endpoints(tmp_path, monkeypatch, mock_ai):
    rt, rec_dir = make_runtime(tmp_path, monkeypatch)
    rid = make_rich_recording(rt.db, rec_dir)
    old_file = rec_dir / "old_v08.mp4"
    old_file.write_bytes(b"z" * 77)
    old_date = (datetime.now() - timedelta(days=45)).isoformat(timespec="seconds")
    rid_old = add_rec(rt.db, title="旧录像", started_at=old_date, size=77, file_path=str(old_file), ai_status="none")
    rt.db.update_recording(rid_old, ai_status="completed")
    rt.db.save_transcript(rid_old, "apple-speech", "zh", 60, [{"start": 0, "end": 2, "text": "旧录像保留的文字"}])
    rt.settings.update({"ai_base_url": mock_ai, "ai_model": "custom-model", "ai_api_key": "good"})

    async def fake_call(prompt):
        return ({"answer": "可以生三个", "found": True, "confidence": 0.9,
                 "citations": [{"source_id": "S1", "quote": "一对夫妻可以生育三个子女"}]}, {})
    monkeypatch.setattr(rt.analysis, "_call_llm", fake_call)

    app = create_app(rt)
    with TestClient(app) as client:
        # AI 动态模型列表 + 测试连接
        models = client.post("/api/ai/models", json={"base_url": mock_ai, "api_key": "good"}).json()
        assert any(m["id"] if isinstance(m, dict) else m == "deepseek-reasoner" for m in models["models"])
        assert "custom-model" in models["models"]
        tested = client.post("/api/ai/test", json={"base_url": mock_ai, "model": "custom-model", "api_key": "good"}).json()
        assert tested["ok"] is True and tested["model"] == "custom-model"
        assert client.post("/api/ai/models", json={"base_url": mock_ai, "api_key": "bad"}).status_code == 400

        # 单场 Markdown 导出
        exp = client.get(f"/api/recordings/{rid}/export.md")
        assert exp.status_code == 200 and "text/markdown" in exp.headers["content-type"]
        assert "attachment" in exp.headers["content-disposition"]
        assert "教育政策直播" in exp.text and "一对夫妻可以生育三个子女" in exp.text

        # 批量导出 zip
        cnt = client.get("/api/library/export-count").json()
        assert cnt["count"] == 2
        batch = client.get("/api/library/export.md")
        assert batch.status_code == 200 and batch.headers["content-type"].startswith("application/zip")
        with zipfile.ZipFile(io.BytesIO(batch.content)) as zf:
            assert len(zf.namelist()) == 2

        # 跨场提问
        ask = client.post("/api/knowledge/ask", json={"question": "生育政策怎么规定？"})
        assert ask.status_code == 200
        data = ask.json()
        assert data["found"] is True and data["citations"][0]["recording_id"] == rid
        assert data["scope"]["recordings_searched"] == 2

        # 存储与自动清理 API
        storage0 = client.get("/api/storage").json()
        assert storage0["retention"]["enabled"] is True and storage0["retention"]["days"] == 30
        assert storage0["retention"]["pending_count"] == 1
        cleaned = client.post("/api/maintenance/retention/run").json()
        assert cleaned["cleaned"] == 1 and cleaned["freed_bytes"] == 77 and not old_file.exists()
        rec = rt.db.get_recording(rid_old)
        assert rec["video_cleaned_at"] and rec["file_path"] is None
        assert rt.db.get_transcript(rid_old)["segments"][0]["text"] == "旧录像保留的文字"
        detail = client.get(f"/api/recordings/{rid_old}/ai").json()
        assert detail["recording"]["video_cleaned"]
        assert detail["report"] is None  # 未生成 AI 笔记但转写仍在
        # 清理后的旧录像仍可搜索、仍可导出
        assert client.get("/api/library/recordings?q=保留的文字").json()["total"] == 1
        exp_old = client.get(f"/api/recordings/{rid_old}/export.md")
        assert exp_old.status_code == 200 and "旧录像保留的文字" in exp_old.text
        storage1 = client.get("/api/storage").json()
        assert storage1["retention"]["pending_count"] == 0
        assert storage1["cleaned_count"] == 1 and storage1["cleaned_bytes"] == 77 and storage1["missing_count"] == 0


# ---------- 访达中打开 ----------

def test_finder_helper_builds_open_commands(monkeypatch):
    from app import finder

    calls = []
    monkeypatch.setattr(finder.sys, "platform", "darwin")
    monkeypatch.setattr(finder.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    finder.reveal_path("/tmp/video.mp4", select=True)
    finder.reveal_path("/tmp/recordings", select=False)
    assert calls == [["open", "-R", "/tmp/video.mp4"], ["open", "/tmp/recordings"]]
    monkeypatch.setattr(finder.sys, "platform", "linux")
    with pytest.raises(RuntimeError, match="不支持"):
        finder.reveal_path("/tmp/video.mp4")


def test_reveal_endpoints(tmp_path, monkeypatch):
    import app.api as api_mod

    rt, rec_dir = make_runtime(tmp_path, monkeypatch)
    video = rec_dir / "video.mp4"
    video.write_bytes(b"x")
    rid = add_rec(rt.db, title="访达测试", file_path=str(video))
    calls = []

    def fake_reveal(path, select=False):
        calls.append((str(path), bool(select)))

    monkeypatch.setattr(api_mod, "reveal_path", fake_reveal)
    app = create_app(rt)
    with TestClient(app) as client:
        res = client.post(f"/api/recordings/{rid}/reveal")
        assert res.status_code == 200 and res.json()["ok"] is True
        assert calls[-1] == (str(video), True)

        res2 = client.post("/api/library/reveal")
        assert res2.status_code == 200 and res2.json()["ok"] is True
        assert calls[-1] == (str(rec_dir), False)

        rid_missing = add_rec(rt.db, title="无文件", file_path="")
        assert client.post(f"/api/recordings/{rid_missing}/reveal").status_code == 404

        rt.db.mark_video_cleaned(rid_missing, "2026-12-16T10:00:00", 0)
        r3 = client.post(f"/api/recordings/{rid_missing}/reveal")
        assert r3.status_code == 404 and "清理" in r3.json()["detail"]


# ---------- AI 未启用时的分析保护 ----------

def test_analyze_api_guard_when_ai_disabled_or_unconfigured(tmp_path, monkeypatch):
    rt, rec_dir = make_runtime(tmp_path, monkeypatch)
    video = rec_dir / "guard.mp4"
    video.write_bytes(b"video")
    rid = add_rec(rt.db, title="AI 保护测试", file_path=str(video), ai_status="none")
    app = create_app(rt)
    with TestClient(app) as client:
        rt.settings.update({"ai_enabled": False})
        res = client.post(f"/api/recordings/{rid}/analyze")
        assert res.status_code == 409 and "启用" in res.json()["detail"]
        rec = rt.db.get_recording(rid)
        assert rec["ai_status"] == "none" and rec["ai_error"] is None

        rt.settings.update({"ai_enabled": True, "ai_base_url": "", "ai_model": ""})
        res = client.post(f"/api/recordings/{rid}/analyze")
        assert res.status_code == 409 and "配置" in res.json()["detail"]
        rec = rt.db.get_recording(rid)
        assert rec["ai_status"] == "none" and rec["ai_error"] is None

        rt.settings.update({"ai_base_url": "https://example.com/v1", "ai_model": "some-model"})
        res = client.post(f"/api/recordings/{rid}/analyze")
        assert res.status_code == 200
        assert res.json()["ai_status"] == "queued"
        assert rt.db.get_recording(rid)["ai_status"] == "queued"


def test_analysis_manager_cancels_queued_job_when_ai_disabled(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    video = tmp_path / "queued.mp4"
    video.write_bytes(b"video")
    rid = add_rec(db, title="排队中任务", file_path=str(video), ai_status="none")
    assert db.queue_ai(rid) is True
    settings.update({"ai_enabled": False})
    rec = db.next_queued_ai()
    assert rec["id"] == rid
    asyncio.run(AnalysisManager(db, settings)._process(rec))
    row = db.get_recording(rid)
    assert row["ai_status"] == "none" and row["ai_error"] is None
    assert row["ai_progress"] == 0 and row["ai_stage"] == ""


def test_recording_error_shown_in_api_is_user_friendly(tmp_path, monkeypatch):
    rt, rec_dir = make_runtime(tmp_path, monkeypatch)
    video = rec_dir / "failed.mp4"
    video.write_bytes(b"video")
    rid = add_rec(rt.db, title="拉流失败记录", file_path=str(video), status="failed")
    raw = ("反复无法拉流：[tcp @ 0x600002d6e6d0] Connection to tcp://"
           "pull-cold-f5.douyincdn.com:80 failed: Operation timed out")
    rt.db.update_recording(rid, error=raw)
    app = create_app(rt)
    with TestClient(app) as client:
        row = client.get("/api/library/recordings").json()["items"][0]
        assert "直播画面连接超时" in row["error"] and "已保存已录内容" in row["error"]
        assert "pull-cold-f5" not in row["error"] and "tcp @" not in row["error"]
