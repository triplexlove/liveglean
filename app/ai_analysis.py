"""AI 学习笔记：录完自动转写、提取问答、生成摘要。

流程：提取音频 → Apple 系统离线语音转写（macOS 26+）→ 大模型整理笔记和 QA → 写入数据库。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

import httpx

from .db import Database
from .settings import Settings, app_home, find_speech_helper
from .util import normalize_question

log = logging.getLogger("douyin.ai")

_SPAM_WORDS = (
    "点点关注", "点个关注", "左上角", "福袋", "抽钻石", "求赞", "点赞", "666", "免费领",
    "加微", "加微信", "进群", "vx", "v信", "刷屏", "互关",
)
_EMOJI_ONLY = re.compile(r"^(?:\[[^\]]+\]|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\s])+$")


class AnalysisError(Exception):
    pass


def clean_chat_messages(messages: list[dict], limit: int = 300) -> list[dict]:
    """过滤进房/点赞/福袋等噪声，合并重复文本，保留问题候选。"""
    kept: list[dict] = []
    seen: dict[str, dict] = {}
    for m in sorted(messages, key=lambda x: (x.get("t_sec") or 0, x.get("id") or 0)):
        text = str(m.get("text") or "").strip()
        if len(text) < 2 or _EMOJI_ONLY.match(text):
            continue
        if len(text) <= 20 and any(word in text for word in _SPAM_WORDS):
            continue
        key = normalize_question(text)
        if not key:
            continue
        if key in seen:
            askers = seen[key]["askers"]
            nick = str(m.get("nickname") or "").strip()
            if nick and nick not in askers:
                askers.append(nick)
            seen[key]["count"] += 1
            continue
        item = {
            "t": float(m.get("t_sec") or 0),
            "nickname": str(m.get("nickname") or "").strip() or "观众",
            "text": text,
            "askers": [str(m.get("nickname") or "").strip()] if m.get("nickname") else [],
            "count": 1,
        }
        seen[key] = item
        kept.append(item)
    # 问题优先，其次按时间；限制数量避免 prompt 过长
    kept.sort(key=lambda x: (0 if ("?" in x["text"] or "？" in x["text"] or _question_like(x["text"])) else 1, x["t"]))
    return kept[:limit]


def _question_like(text: str) -> bool:
    return bool(re.search(r"吗|怎么|多少|什么|哪|能不能|可以|是不是|有没有|为啥|为什么|如何|请问", text))


def _ts(seconds: float) -> str:
    return f"{seconds:.0f}"


def build_prompt(recording: dict, segments: list[dict], chat_messages: list[dict]) -> str:
    title = recording.get("title") or "未命名直播"
    transcript_lines = [
        f"[T{s.get('start', 0):.0f}-{s.get('end', 0):.0f}] {str(s.get('text') or '').strip()}"
        for s in segments
        if str(s.get("text") or "").strip()
    ]
    transcript_text = "\n".join(transcript_lines) or "（没有转写内容）"
    cleaned = clean_chat_messages(chat_messages)
    if cleaned:
        chat_lines = [
            f"[C{_ts(c['t'])}] {c['nickname']}: {c['text']}" + (f"（共{c['count']}次）" if c.get("count", 1) > 1 else "")
            for c in cleaned
        ]
        chat_text = "\n".join(chat_lines)
    else:
        chat_text = "（本场没有采集到有效弹幕。不要编造观众问题；qa 可以为空数组，把重点放在学习笔记上。）"

    return f"""你是直播学习助手。请根据下面的直播口播转写（T 开头，单位秒）和弹幕（C 开头，单位秒），整理学习笔记和观众问答。

直播标题：{title}
直播时长：约 {float(recording.get('duration_sec') or 0):.0f} 秒

【口播转写】
{transcript_text}

【弹幕（已做初步去噪）】
{chat_text}

要求：
1. 只依据材料，不要补充材料外的知识，不要编造。
2. 观众问题要合并重复提问，保留问题原意；忽略“点点关注/福袋/点赞/打招呼/表情”等非问题。
3. 回答必须在口播转写里找到依据：answer_quote 摘录主播原话（不要改写），并给出回答开始/结束的秒数。找不到依据就标 status="unanswered"，answer 留空，时间填 0。
4. 主播可能没有逐字复述问题，按语义匹配；通常问题提出后 3 分钟内回答。
5. key_points 是这场直播的核心知识点（3~8 条），每条带一个口播时间点（秒）。
6. 只输出一个 JSON 对象，不要 markdown 代码块，不要解释。结构：
{{
  "summary": "本场内容的一句话总结（不超过 120 字）",
  "topics": ["主题1", "主题2"],
  "key_points": [{{"text": "知识点", "at": 120}}],
  "qa": [{{
    "question": "观众问题",
    "askers": ["弹幕昵称"],
    "asked_at": 130,
    "answer": "主播回答的简明摘要",
    "answer_quote": "主播原话摘录",
    "answered_at": 161,
    "answered_at_end": 168,
    "status": "answered",
    "confidence": 0.9
  }}],
  "unanswered": ["没有回答的问题"]
}}
status 只能是 answered、partial、unanswered；confidence 是 0~1 的小数。"""


def parse_llm_json(content: str) -> dict:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise AnalysisError("AI 返回的内容不是 JSON")
        try:
            obj = json.loads(text[start : end + 1])
        except ValueError as e:
            raise AnalysisError(f"AI 返回的 JSON 解析失败：{e}") from e
    if not isinstance(obj, dict):
        raise AnalysisError("AI 返回的 JSON 不是对象")
    return obj


def _normalize_for_match(text: str) -> str:
    return re.sub(r"[\s，。！？、；：,.!?;:\"'“”‘’（）()\[\]【】…~～-]+", "", (text or "").lower())


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_report(obj: dict, segments: list[dict], duration: float) -> dict:
    """把模型输出整理成入库结构，合并重复问题并标记原话是否能在转写中核对到。"""
    transcript_text = "".join(str(s.get("text") or "") for s in segments)
    transcript_norm = _normalize_for_match(transcript_text)
    summary = str(obj.get("summary") or "").strip()
    topics = [str(x).strip() for x in (obj.get("topics") or []) if str(x).strip()][:12]
    key_points = []
    for item in obj.get("key_points") or []:
        if isinstance(item, str) and item.strip():
            key_points.append({"text": item.strip(), "at": 0.0})
        elif isinstance(item, dict) and str(item.get("text") or "").strip():
            at = max(0.0, min(_num(item.get("at")), duration or _num(item.get("at"))))
            key_points.append({"text": str(item["text"]).strip(), "at": at})

    qa_out: list[dict] = []
    seen: dict[str, dict] = {}
    for item in obj.get("qa") or []:
        if not isinstance(item, dict):
            continue
        question = str(item.get("question") or "").strip()
        if not question:
            continue
        status = str(item.get("status") or "").strip().lower()
        if status not in ("answered", "partial", "unanswered"):
            status = "answered" if str(item.get("answer") or item.get("answer_summary") or "").strip() else "unanswered"
        answer = str(item.get("answer") or item.get("answer_summary") or "").strip()
        quote = str(item.get("answer_quote") or "").strip()
        if status == "unanswered":
            answer, quote = "", ""
        asked_at = max(0.0, _num(item.get("asked_at")))
        answered_at = max(0.0, _num(item.get("answered_at") or item.get("answered_at_start")))
        answered_end = max(0.0, _num(item.get("answered_at_end")))
        if answered_end < answered_at:
            answered_end = 0.0
        if answered_at and asked_at and answered_at < asked_at:
            answered_at = asked_at
        askers = [str(x) for x in (item.get("askers") or []) if str(x).strip()]
        confidence = max(0.0, min(1.0, _num(item.get("confidence"), 0.5)))
        verified = bool(quote) and _normalize_for_match(quote) in transcript_norm
        row = {
            "question": question,
            "askers": askers,
            "asked_at": asked_at,
            "answer": answer,
            "answer_quote": quote,
            "answered_at": answered_at,
            "answered_at_end": answered_end,
            "status": status,
            "confidence": confidence,
            "verified": verified,
        }
        key = normalize_question(question)
        if key in seen:
            existing = seen[key]
            existing["askers"] = list(dict.fromkeys([*existing["askers"], *askers]))
            if existing["status"] == "unanswered" and status != "unanswered":
                existing.update(answer=answer, answer_quote=quote, answered_at=answered_at,
                                answered_at_end=answered_end, status=status, confidence=confidence, verified=verified)
            continue
        seen[key] = row
        qa_out.append(row)
    qa_out.sort(key=lambda x: (x["asked_at"] if x["asked_at"] else 1e12, x["question"]))
    return {"summary": summary, "topics": topics, "key_points": key_points, "qa": qa_out}


class AnalysisManager:
    """串行处理 recordings.ai_status = 'queued' 的任务。"""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                rec = self.db.next_queued_ai()
                if rec is not None:
                    await self._process(rec)
                else:
                    await asyncio.sleep(3)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("AI 任务循环异常")
                await asyncio.sleep(5)

    async def _process(self, rec: dict) -> None:
        rid = int(rec["id"])
        log.info("开始 AI 分析：录像 #%s 《%s》", rid, rec.get("title") or "")
        try:
            if not self.settings.get("ai_enabled"):
                raise AnalysisError("AI 功能已关闭")
            path = Path(rec.get("file_path") or "")
            if not rec.get("file_path") or not path.exists():
                raise AnalysisError("录像文件不存在")
            self.db.set_ai_status(rid, "transcribing")
            transcript = await self._transcribe(path)
            self.db.save_transcript(
                rid, transcript["engine"], "zh", transcript["duration"], transcript["segments"]
            )
            self.db.set_ai_status(rid, "analyzing")
            chat = self.db.list_chat_messages(rid)
            prompt = build_prompt(rec, transcript["segments"], chat)
            obj, usage = await self._call_llm(prompt)
            report = normalize_report(obj, transcript["segments"], float(rec.get("duration_sec") or transcript["duration"]))
            self.db.save_ai_report(
                rid, rec.get("streamer_id"), report["summary"], report["topics"], report["key_points"],
                str(self.settings.get("ai_model") or ""), transcript["engine"], usage, report["qa"],
            )
            self.db.set_ai_status(rid, "completed")
            log.info("AI 分析完成：录像 #%s，问答 %s 条，转写 %s 段", rid, len(report["qa"]), len(transcript["segments"]))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("AI 分析失败：录像 #%s：%s", rid, e)
            self.db.set_ai_status(rid, "failed", str(e)[:800])

    async def _transcribe(self, video_path: Path) -> dict:
        helper = find_speech_helper()
        if not helper or not Path(helper).exists():
            raise AnalysisError("找不到 Apple 语音转写助手（需要 macOS 26+ 和完整 App）")
        tmp = Path(tempfile.mkdtemp(prefix="ai-", dir=str(self._tmp_root())))
        audio = tmp / "audio.wav"
        out = tmp / "transcript.json"
        try:
            cmd = [
                self.settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(audio),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
            )
            _, err = await proc.communicate()
            if proc.returncode != 0 or not audio.exists():
                raise AnalysisError(f"提取音频失败：{err.decode('utf-8', 'replace')[-300:]}")
            proc = await asyncio.create_subprocess_exec(
                helper, str(audio), str(out),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 1800)
            except asyncio.TimeoutError:
                proc.kill()
                raise AnalysisError("语音转写超时")
            if proc.returncode != 0 or not out.exists():
                raise AnalysisError(f"语音转写失败：{err.decode('utf-8', 'replace')[-300:]}")
            try:
                data = json.loads(out.read_text(encoding="utf-8"))
            except ValueError as e:
                raise AnalysisError(f"转写结果解析失败：{e}") from e
            segments = data.get("segments") or []
            if not segments:
                raise AnalysisError("没有识别到语音内容")
            return {
                "engine": data.get("engine") or "apple-speech",
                "duration": float(data.get("duration") or 0),
                "segments": segments,
            }
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _tmp_root(self) -> Path:
        root = app_home() / "tmp"
        root.mkdir(parents=True, exist_ok=True)
        return root

    async def _call_llm(self, prompt: str) -> tuple[dict, dict]:
        base = str(self.settings.get("ai_base_url") or "").strip().rstrip("/")
        model = str(self.settings.get("ai_model") or "").strip()
        if not base or not model:
            raise AnalysisError("请先在设置里填写 AI 接口地址和模型")
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        key = str(self.settings.get("ai_api_key") or "").strip()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        payload = {
            "model": model,
            "temperature": 0.1,
            "reasoning_effort": "low",
            "messages": [{"role": "user", "content": prompt}],
        }
        timeout = httpx.Timeout(1800.0, connect=10.0)
        last_error: Exception | None = None
        async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
            for attempt in range(2):
                try:
                    resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code == 400 and "reasoning_effort" in payload:
                        # 有些 OpenAI 兼容服务不认识 reasoning_effort，去掉后重试一次
                        payload.pop("reasoning_effort", None)
                        resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code >= 400:
                        raise AnalysisError(f"AI 接口返回 HTTP {resp.status_code}：{resp.text[:300]}")
                    data = resp.json()
                    content = data["choices"][0]["message"].get("content") or ""
                    try:
                        return parse_llm_json(content), data.get("usage") or {}
                    except AnalysisError as e:
                        last_error = e
                        if attempt == 0:
                            payload["messages"] = [
                                {"role": "user", "content": prompt + "\n\n上次输出不是合法 JSON，请只返回一个 JSON 对象，不要任何解释或代码块。"}
                            ]
                            continue
                        raise
                except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                    last_error = AnalysisError(f"AI 接口调用失败：{e}")
                    if attempt == 0:
                        continue
                    raise last_error from e
        raise last_error or AnalysisError("AI 接口调用失败")
