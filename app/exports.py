"""导出学习笔记为 Markdown（单场文件或批量 zip）。不导出 API Key 等设置。"""
from __future__ import annotations

import io
import zipfile
from datetime import datetime

from .db import Database
from .util import sanitize_filename


def _ts(seconds: float | None) -> str:
    sec = max(0, int(float(seconds or 0)))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _quote_block(text: str) -> list[str]:
    return ["> " + line for line in str(text or "").splitlines()] or [">"]


def _qa_status(status: str) -> str:
    return {"answered": "已回答", "partial": "部分回答", "unanswered": "未回答"}.get(status or "", status or "未回答")


def build_recording_markdown(db: Database, recording: dict) -> str | None:
    """把一场录像的 AI 笔记、观众问答、向录屏提问历史和转写全文拼成 Markdown。"""
    rec_id = int(recording["id"])
    report = db.get_ai_report(rec_id)
    transcript = db.get_transcript(rec_id)
    questions = db.list_recording_questions(rec_id)
    if not report and not transcript and not questions:
        return None

    title = recording.get("title") or "未命名直播"
    lines: list[str] = [f"# {title}", ""]
    if recording.get("streamer_name"):
        lines.append(f"- **主播**：{recording['streamer_name']}")
    if recording.get("started_at"):
        lines.append(f"- **开始时间**：{str(recording['started_at']).replace('T', ' ')}")
    if recording.get("duration_sec"):
        lines.append(f"- **时长**：{_ts(recording.get('duration_sec'))}")
    if recording.get("video_cleaned_at"):
        lines.append("- **视频文件**：已按保留策略清理（文字笔记与转写仍保留）")
    elif recording.get("file_path"):
        lines.append(f"- **录像文件**：`{recording['file_path']}`")
    if report:
        if report.get("engine"):
            lines.append(f"- **转写引擎**：{report['engine']}")
        if report.get("model"):
            lines.append(f"- **分析模型**：{report['model']}")
    lines.append(f"- **导出时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    if report:
        if report.get("summary"):
            lines += ["## 一句话总结", "", str(report["summary"]).strip(), ""]
        topics = report.get("topics") or []
        if topics:
            lines += ["## 主题", "", *[f"- {str(t).strip()}" for t in topics if str(t).strip()], ""]
        key_points = [k for k in (report.get("key_points") or []) if isinstance(k, dict) or str(k).strip()]
        if key_points:
            lines += ["## 核心知识点", ""]
            for k in key_points:
                if isinstance(k, dict):
                    text = str(k.get("text") or "").strip()
                    at = float(k.get("at") or 0)
                    prefix = f"[{_ts(at)}] " if at else ""
                    if text:
                        lines.append(f"- {prefix}{text}")
                elif str(k).strip():
                    lines.append(f"- {str(k).strip()}")
            lines.append("")
        qa = report.get("qa") or []
        lines += [f"## 观众问答（{len(qa)}）", ""]
        if not qa:
            lines += ["这场没有识别到观众问题。", ""]
        for idx, q in enumerate(qa, 1):
            lines += [f"### {idx}. {str(q.get('question') or '').strip()}（{_qa_status(str(q.get('status') or ''))}）", ""]
            askers = "、".join(str(a) for a in (q.get("askers") or []) if str(a).strip())
            meta = []
            if q.get("asked_at"):
                meta.append(f"提问时间 {_ts(q.get('asked_at'))}")
            if askers:
                meta.append(f"提问者：{askers}")
            if q.get("status") != "unanswered" and q.get("answered_at"):
                meta.append(f"回答时间 {_ts(q.get('answered_at'))}")
            if q.get("status") != "unanswered" and q.get("confidence"):
                meta.append(f"置信度 {round(float(q.get('confidence') or 0) * 100)}%")
            if q.get("status") != "unanswered" and q.get("verified") is False:
                meta.append("原话待核对")
            if meta:
                lines += ["- " + " · ".join(meta)]
            if q.get("answer"):
                lines += ["", f"**回答**：{str(q.get('answer')).strip()}"]
            if q.get("answer_quote"):
                lines += ["", "**主播原话**：", "", *_quote_block(str(q.get("answer_quote")))]
            lines.append("")
        unanswered = [q for q in qa if q.get("status") == "unanswered"]
        if unanswered:
            lines += [f"## 没有回答的问题（{len(unanswered)}）", ""]
            lines += [f"- {str(q.get('question') or '').strip()}" for q in unanswered]
            lines.append("")

    if questions:
        lines += ["## 向这场录屏提问", ""]
        for item in questions:
            lines += [f"### 问：{str(item.get('question') or '').strip()}", ""]
            lines += [str(item.get("answer") or "（没有回答）").strip(), ""]
            for c in item.get("citations") or []:
                quote = str(c.get("quote") or "").strip()
                if quote:
                    flag = "" if c.get("verified") is not False else "（待核对）"
                    lines.append(f"- [{_ts(c.get('start'))}] {quote}{flag}")
            if item.get("citations"):
                lines.append("")

    if transcript and transcript.get("segments"):
        lines += [f"## 转写全文（{len(transcript['segments'])} 段）", ""]
        for seg in transcript["segments"]:
            text = str(seg.get("text") or "").strip()
            if text:
                lines.append(f"- [{_ts(seg.get('start'))}] {text}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def export_recording_filename(recording: dict) -> str:
    date = str(recording.get("started_at") or "")[:10] or "recording"
    title = sanitize_filename(str(recording.get("title") or "未命名直播"), 32)
    return f"{date}_{int(recording['id'])}_{title}.md"


def build_batch_zip(db: Database, recording_ids: list[int] | None = None) -> tuple[bytes, int]:
    """批量导出为 zip：默认导出所有已有转写或 AI 笔记的录像；返回 (zip 字节, 文件数)。"""
    if recording_ids:
        recs = []
        seen: set[int] = set()
        for rid in recording_ids:
            rid = int(rid)
            if rid in seen:
                continue
            seen.add(rid)
            rec = db.get_recording(rid)
            if rec and rec.get("status") != "recording":
                recs.append(rec)
    else:
        recs = sorted(
            db.knowledge_recordings(),
            key=lambda r: (str(r.get("started_at") or ""), int(r.get("id") or 0)),
        )
    out = io.BytesIO()
    count = 0
    used_names: set[str] = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for rec in recs:
            md = build_recording_markdown(db, rec)
            if md is None:
                continue
            name = export_recording_filename(rec)
            if name in used_names:
                name = name[:-3] + f"-{rec['id']}.md"
            used_names.add(name)
            zf.writestr(name, md.encode("utf-8"))
            count += 1
    if count == 0:
        raise ValueError("还没有可导出的 AI 笔记或转写")
    return out.getvalue(), count
