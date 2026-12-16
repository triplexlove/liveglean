import json

import pytest

from app.ai_analysis import (
    AnalysisError,
    AnalysisManager,
    build_merge_prompt,
    build_prompt,
    chunk_windows,
    clean_chat_messages,
    fallback_notes,
    merge_qa,
    normalize_report,
    parse_llm_json,
)
from app.db import Database
from app.settings import Settings


def test_clean_chat_filters_spam_and_merges_duplicates():
    raw = [
        {"t_sec": 3, "nickname": "A", "text": "点点关注，左上角福袋抽钻石"},
        {"t_sec": 5, "nickname": "B", "text": "[赞][赞][赞]"},
        {"t_sec": 10, "nickname": "甲", "text": "西葫芦要先焯水吗？"},
        {"t_sec": 20, "nickname": "乙", "text": "西葫芦要先焯水吗"},
        {"t_sec": 30, "nickname": "甲", "text": "可以放点香油吗？"},
        {"t_sec": 40, "nickname": "丙", "text": "西蓝花"},
    ]
    kept = clean_chat_messages(raw)
    questions = [c for c in kept if "焯水" in c["text"]]
    assert len(questions) == 1
    assert questions[0]["count"] == 2
    assert questions[0]["askers"] == ["甲", "乙"]
    assert all("福袋" not in c["text"] and "赞" not in c["text"] for c in kept)


def test_build_prompt_includes_materials_and_handles_no_chat():
    rec = {"title": "测试直播", "duration_sec": 120}
    segs = [{"start": 0, "end": 4, "text": "大家好"}, {"start": 5, "end": 9, "text": "先放油"}]
    prompt = build_prompt(rec, segs, [{"t_sec": 12, "nickname": "甲", "text": "要放盐吗？"}])
    assert "测试直播" in prompt and "[T0-4] 大家好" in prompt and "[C12] 甲: 要放盐吗？" in prompt
    no_chat = build_prompt(rec, segs, [])
    assert "没有采集到有效弹幕" in no_chat and "不要编造观众问题" in no_chat


@pytest.mark.parametrize(
    "raw",
    [
        '{"summary": "ok"}',
        '```json\n{"summary": "ok"}\n```',
        '这是结果：{"summary": "ok"} 希望有帮助',
    ],
)
def test_parse_llm_json_accepts_common_wrappers(raw):
    assert parse_llm_json(raw)["summary"] == "ok"


def test_parse_llm_json_rejects_garbage():
    with pytest.raises(AnalysisError):
        parse_llm_json("not json at all")


def test_normalize_report_dedupes_verifies_and_fixes_timestamps():
    segs = [{"start": 0, "end": 5, "text": "西葫芦没有焯水，直接生炒。"}, {"start": 10, "end": 15, "text": "木耳下锅。"}]
    obj = {
        "summary": "教做菜",
        "topics": ["做菜"],
        "key_points": [{"text": "西葫芦不用焯水", "at": 3}, "多余的字符串"],
        "qa": [
            {
                "question": "西葫芦要先焯水吗？", "askers": ["甲"], "asked_at": 12,
                "answer": "不用焯水", "answer_quote": "西葫芦 没有焯水，直接生炒",
                "answered_at": 5, "answered_at_end": 8, "status": "answered", "confidence": 0.9,
            },
            {
                "question": "西葫芦要先焯水吗", "askers": ["乙"], "asked_at": 20,
                "answer": "", "answer_quote": "", "answered_at": 0, "status": "unanswered", "confidence": 0.8,
            },
            {
                "question": "可以放香油吗？", "askers": ["丙"], "asked_at": 30,
                "answer": "可以", "answer_quote": "随便编的原话", "answered_at": 30, "status": "answered", "confidence": 0.7,
            },
        ],
    }
    report = normalize_report(obj, segs, 60)
    assert report["summary"] == "教做菜"
    assert len(report["qa"]) == 2
    pour = report["qa"][0]
    assert pour["askers"] == ["甲", "乙"]
    assert pour["verified"] is True
    assert pour["answered_at"] == 12  # 回答时间不会早于提问时间
    oil = report["qa"][1]
    assert oil["verified"] is False  # 原话在转写里找不到，标记待核对


def test_db_ai_report_queue_and_knowledge(tmp_path):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    rid = db.create_recording(streamer_id=None, streamer_name="主播", room_id="1", title="标题",
                              started_at="2026-01-01T00:00:00")
    db.update_recording(rid, status="stopped", file_path="/tmp/x.mp4", duration_sec=60)
    assert db.queue_ai(rid) is True
    queued = db.next_queued_ai()
    assert queued["id"] == rid and queued["ai_progress"] == 0 and queued["ai_stage"] == "排队中"
    db.set_ai_status(rid, "transcribing", progress=10, stage="正在转写语音…")
    db.set_ai_progress(rid, 33, "正在转写语音… 50%")
    rec = db.get_recording(rid)
    assert rec["ai_status"] == "transcribing" and rec["ai_progress"] == 33 and rec["ai_stage"].endswith("50%")
    db.set_ai_status(rid, "analyzing", progress=50, stage="正在生成学习笔记和问答…")
    assert db.reset_interrupted_ai() == 1
    rec = db.get_recording(rid)
    assert rec["ai_status"] == "queued" and rec["ai_progress"] == 0 and rec["ai_stage"] == "排队中"
    db.save_transcript(rid, "apple-speech", "zh", 60, [{"start": 0, "end": 1, "text": "你好"}])
    assert db.get_transcript(rid)["segments"][0]["text"] == "你好"
    db.save_ai_report(rid, None, "摘要", ["主题"], [{"text": "知识点", "at": 1}], "model", "apple-speech", {},
                      [{"question": "要焯水吗？", "answer": "不用", "answer_quote": "不用焯水", "asked_at": 5,
                        "answered_at": 8, "status": "answered", "confidence": 0.9, "askers": ["甲"], "verified": True}])
    rep = db.get_ai_report(rid)
    assert rep["summary"] == "摘要" and rep["topics"] == ["主题"]
    assert rep["qa"][0]["question"] == "要焯水吗？" and rep["qa"][0]["verified"] is True
    rows = db.knowledge("焯水")
    assert len(rows) == 1 and rows[0]["recording_title"] == "标题"
    assert db.knowledge("不存在") == []


def test_ai_settings_validation(tmp_path):
    settings = Settings(Database(tmp_path / "app.db"))
    assert settings.get("ai_auto_analyze") is False  # 默认不自动分析
    assert settings.get("update_manifest_url").endswith("/update/latest.json")
    settings.update({"ai_base_url": "http://127.0.0.1:8123/v1/", "ai_model": "m", "ai_api_key": "test"})
    assert settings.get("ai_base_url") == "http://127.0.0.1:8123/v1"
    settings.update({"update_manifest_url": "https://example.com/latest.json"})
    assert settings.get("update_manifest_url") == "https://example.com/latest.json"
    for bad in ({"ai_base_url": "ftp://x"}, {"ai_transcribe_engine": "whisper"}, {"update_manifest_url": "ftp://x"}):
        with pytest.raises(ValueError):
            settings.update(bad)


def test_recording_questions_roundtrip(tmp_path):
    db = Database(tmp_path / "app.db")
    rid = db.create_recording(streamer_id=None, streamer_name="主播", room_id="1", title="标题",
                              started_at="2026-01-01T00:00:00")
    qid = db.save_recording_question(rid, "要焯水吗？", "不用焯水。", [{"start": 12, "end": 18, "quote": "不用焯水", "verified": True}], 0.9, True)
    rows = db.list_recording_questions(rid)
    assert rows[0]["id"] == qid and rows[0]["found"] is True
    assert rows[0]["citations"][0]["quote"] == "不用焯水"


def test_chunk_windows_has_overlap_and_covers_duration():
    assert chunk_windows(300) == [(0.0, 300)]
    assert chunk_windows(900) == [(0.0, 900)]  # 15 分钟以内不分块
    windows = chunk_windows(1800)
    assert windows[0] == (0.0, 600.0)
    assert windows[1] == (480.0, 1080.0)  # 重叠 120 秒
    assert windows[-1][1] == 1800.0
    assert all(b > a for a, b in windows)


def test_build_prompt_chunk_scope_and_merge_prompt():
    rec = {"title": "长直播", "duration_sec": 3600}
    chunk = build_prompt(rec, [{"start": 0, "end": 3, "text": "你好"}], [], chunk_label="第 1/6 段（0–600 秒）")
    assert "本次材料范围" in chunk and "第 1/6 段" in chunk
    merge = build_merge_prompt(rec, [{"summary": "第一段讲了A", "topics": ["A"], "key_points": [{"text": "要点", "at": 12}]}])
    assert "合并成整场" in merge and "第一段讲了A" in merge and "[12s] 要点" in merge


def test_merge_qa_prefers_answered_and_merges_askers():
    reports = [
        {"qa": [{"question": "要焯水吗？", "askers": ["甲"], "asked_at": 120, "answer": "", "answer_quote": "",
                 "answered_at": 0, "answered_at_end": 0, "status": "unanswered", "confidence": 0.9, "verified": False}]},
        {"qa": [{"question": "要焯水吗", "askers": ["乙"], "asked_at": 115, "answer": "不用焯水", "answer_quote": "不用焯水",
                 "answered_at": 130, "answered_at_end": 133, "status": "answered", "confidence": 0.95, "verified": True}]},
        {"qa": [{"question": "可以放香油吗？", "askers": ["丙"], "asked_at": 200, "answer": "", "answer_quote": "",
                 "answered_at": 0, "answered_at_end": 0, "status": "unanswered", "confidence": 0.8, "verified": False}]},
    ]
    merged = merge_qa(reports)
    assert len(merged) == 2
    brine = merged[0]
    assert brine["question"] in ("要焯水吗？", "要焯水吗")
    assert brine["status"] == "answered" and brine["verified"] is True
    assert brine["askers"] == ["甲", "乙"]
    assert brine["asked_at"] == 115


def test_fallback_notes_dedupes_and_clamps():
    reports = [
        {"summary": "第一段", "topics": ["A"], "key_points": [{"text": "要点1", "at": 10}]},
        {"summary": "第二段", "topics": ["A", "B"], "key_points": [{"text": "要点1", "at": 10}, {"text": "要点2", "at": 999}]},
    ]
    summary, topics, kps = fallback_notes(reports, 300)
    assert "第一段" in summary and "第二段" in summary
    assert topics == ["A", "B"]
    assert [k["text"] for k in kps] == ["要点1", "要点2"]
    assert kps[1]["at"] == 300


def test_long_analysis_chunks_and_merges_with_fake_llm(tmp_path, monkeypatch):
    db = Database(tmp_path / "app.db")
    settings = Settings(db)
    rid = db.create_recording(streamer_id=None, streamer_name="主播", room_id="1", title="长直播",
                              started_at="2026-01-01T00:00:00")
    # 构造 30 分钟、足够长的转写（避免触发单次分析）
    segments = []
    for i in range(0, 1800, 30):
        segments.append({"start": i, "end": i + 30,
                         "text": "这是一段较长的课程讲解内容，用来测试分块分析流程是否正常工作。" * 5})
    assert sum(len(x["text"]) for x in segments) > 8000
    manager = AnalysisManager(db, settings)
    calls = []
    async def fake_call(prompt):
        calls.append(prompt)
        if "合并成整场" in prompt:
            return {"summary": "整场总结", "topics": ["整体"], "key_points": [{"text": "整体要点", "at": 0}]}, {"total_tokens": 1}
        return {
            "summary": "分段总结", "topics": ["分段"], "key_points": [{"text": "分段要点", "at": 30}],
            "qa": [{"question": "这段讲了什么？", "askers": ["甲"], "asked_at": 60, "answer": "讲课程",
                    "answer_quote": "这是一段较长的课程讲解内容", "answered_at": 90, "answered_at_end": 93,
                    "status": "answered", "confidence": 0.9}],
        }, {"total_tokens": 1}
    monkeypatch.setattr(manager, "_call_llm", fake_call)
    import asyncio
    report, usage = asyncio.run(manager._analyze_segments(rid, {"title": "长直播", "duration_sec": 1800}, segments, [], 1800))
    windows = chunk_windows(1800)
    assert len(calls) == len(windows) + 1  # 每个时间窗一次 + 最后一次汇总
    assert any("本次材料范围" in c and "第 1/" in c for c in calls)
    assert report["summary"] == "整场总结" and report["topics"] == ["整体"]
    assert len(report["qa"]) == 1 and report["qa"][0]["question"] == "这段讲了什么？"
    rec = db.get_recording(rid)
    assert rec["ai_progress"] >= 92  # 分块进度推进到汇总阶段
