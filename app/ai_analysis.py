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
from datetime import datetime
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

# 长录像分块：10 分钟一段、2 分钟重叠，避免问题在段边界漏掉回答
SINGLE_PASS_MAX_SEC = 900.0  # 15 分钟以内直接一次分析
SINGLE_PASS_MAX_CHARS = 8000
CHUNK_SECONDS = 600.0
CHUNK_OVERLAP_SEC = 120.0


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


def build_prompt(recording: dict, segments: list[dict], chat_messages: list[dict], chunk_label: str = "") -> str:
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

    scope_note = (
        f"\n本次材料范围：{chunk_label}。只整理这一段的内容，时间戳仍使用全片绝对秒数。\n"
        if chunk_label else ""
    )
    return f"""你是直播学习助手。请根据下面的直播口播转写（T 开头，单位秒）和弹幕（C 开头，单位秒），整理学习笔记和观众问答。

直播标题：{title}
直播时长：约 {float(recording.get('duration_sec') or 0):.0f} 秒{scope_note}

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


def chunk_windows(duration: float) -> list[tuple[float, float]]:
    """把长录像切成带重叠的时间窗，返回 [(start, end), ...]。"""
    if duration <= SINGLE_PASS_MAX_SEC or duration <= 0:
        return [(0.0, max(0.0, duration))]
    windows: list[tuple[float, float]] = []
    step = CHUNK_SECONDS - CHUNK_OVERLAP_SEC
    start = 0.0
    while start < duration:
        end = min(duration, start + CHUNK_SECONDS)
        windows.append((start, end))
        if end >= duration:
            break
        start += step
    return windows


def build_merge_prompt(recording: dict, chunk_reports: list[dict]) -> str:
    title = recording.get("title") or "未命名直播"
    sections = []
    for i, rep in enumerate(chunk_reports, 1):
        kps = "；".join(
            f"[{int(float(k.get('at') or 0))}s] {k.get('text')}"
            for k in (rep.get("key_points") or []) if isinstance(k, dict)
        )
        sections.append(
            f"第{i}段摘要：{rep.get('summary') or '（无）'}\n"
            f"第{i}段主题：{'、'.join(rep.get('topics') or []) or '（无）'}\n"
            f"第{i}段知识点：{kps or '（无）'}"
        )
    return f"""你是直播学习助手。下面是一场长直播分段分析后的摘要和知识点（时间戳是整场录屏的绝对秒数）。
请把它们合并成整场的最终学习笔记。

直播标题：{title}
直播时长：约 {float(recording.get('duration_sec') or 0):.0f} 秒

{chr(10).join(sections)}

要求：
1. summary 是整场直播的一句话总结（不超过 150 字）。
2. topics 是整场主题（5~10 个）。
3. key_points 是整场核心知识点（5~10 条），每条 {{"text": "...", "at": 绝对秒数}}；合并重复内容，保留重要时间点。
4. 只输出一个 JSON 对象，不要 markdown，不要解释：
{{"summary": "...", "topics": ["..."], "key_points": [{{"text": "...", "at": 0}}]}}"""


def merge_qa(reports: list[dict]) -> list[dict]:
    """合并各分块的 QA：同一问题合并提问者，回答状态优先取 answered > partial > unanswered。"""
    rank = {"unanswered": 0, "partial": 1, "answered": 2}
    merged: dict[str, dict] = {}
    order: list[str] = []
    for rep in reports:
        for q in rep.get("qa") or []:
            key = normalize_question(str(q.get("question") or ""))
            if not key:
                continue
            askers = [str(x) for x in (q.get("askers") or []) if str(x).strip()]
            if key not in merged:
                item = dict(q)
                item["askers"] = list(dict.fromkeys(askers))
                merged[key] = item
                order.append(key)
                continue
            cur = merged[key]
            cur["askers"] = list(dict.fromkeys([*(cur.get("askers") or []), *askers]))
            if q.get("asked_at") and (not cur.get("asked_at") or float(q["asked_at"]) < float(cur["asked_at"])):
                cur["asked_at"] = q["asked_at"]
            new_key = (rank.get(q.get("status"), 0), bool(q.get("verified")), float(q.get("confidence") or 0))
            old_key = (rank.get(cur.get("status"), 0), bool(cur.get("verified")), float(cur.get("confidence") or 0))
            if new_key > old_key:
                kept_askers, kept_asked = cur["askers"], cur.get("asked_at") or 0
                cur.update(q)
                cur["askers"] = kept_askers
                cur["asked_at"] = kept_asked
    out = [merged[k] for k in order]
    out.sort(key=lambda x: (x.get("asked_at") if x.get("asked_at") else 1e12, x.get("question") or ""))
    return out


def fallback_notes(reports: list[dict], duration: float) -> tuple[str, list[str], list[dict]]:
    """汇总模型失败时的兜底：直接用分段摘要和去重后的知识点拼出整场笔记。"""
    summaries = [str(r.get("summary") or "").strip() for r in reports if str(r.get("summary") or "").strip()]
    summary = "；".join(summaries)
    if len(summary) > 300:
        summary = summary[:300] + "…"
    topics: list[str] = []
    key_points: list[dict] = []
    seen_kp: set[str] = set()
    for rep in reports:
        for t in rep.get("topics") or []:
            if str(t).strip() and str(t).strip() not in topics:
                topics.append(str(t).strip())
        for k in rep.get("key_points") or []:
            if not isinstance(k, dict):
                continue
            text = str(k.get("text") or "").strip()
            if not text or text in seen_kp:
                continue
            seen_kp.add(text)
            at = max(0.0, min(duration, _num(k.get("at")))) if duration else _num(k.get("at"))
            key_points.append({"text": text, "at": at})
    return summary or "（没有生成摘要）", topics[:12], key_points[:12]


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


def normalize_ai_base_url(raw: str) -> str:
    base = str(raw or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    return base


def _friendly_ai_error(status: int, text: str, what: str = "AI 接口") -> str:
    snippet = re.sub(r"\s+", " ", (text or "").strip())[:200]
    if status in (401, 403):
        return "API Key 无效或没有访问权限，请检查 Key 是否填对（HTTP 401）"
    if status == 402:
        return "AI 账户余额不足或额度用完（HTTP 402）"
    if status == 429:
        return "AI 接口请求太频繁或额度受限（HTTP 429），请稍后再试"
    if status == 404:
        return "接口地址或模型不对，请检查接口地址（通常以 /v1 结尾）和模型名（HTTP 404）"
    if status == 400:
        return f"AI 接口拒绝了请求：{snippet or 'HTTP 400'}"
    if status >= 500:
        return f"AI 服务暂时不可用（HTTP {status}），请稍后再试"
    return f"{what}返回 HTTP {status}：{snippet}"


def _friendly_network_error(exc: Exception, base: str) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "连接 AI 接口超时，请检查接口地址和网络"
    return f"连不上 AI 接口（{base}）：{exc.__class__.__name__}"


async def fetch_ai_models(base_url: str, api_key: str = "", timeout: float = 15.0) -> list[str]:
    """通过 OpenAI 兼容的 GET /models 动态获取模型列表，不硬编码任何模型名。"""
    base = normalize_ai_base_url(base_url)
    if not base:
        raise AnalysisError("请先填写 AI 接口地址")
    if not base.startswith(("http://", "https://")):
        raise AnalysisError("AI 接口地址需要以 http:// 或 https:// 开头")
    if base.endswith("/models"):
        urls = [base]
    else:
        urls = [f"{base}/models"]
        if base.endswith("/v1"):
            urls.append(f"{base[:-3]}/models")  # DeepSeek 等也支持不带 /v1 的 /models
    headers = {"Accept": "application/json"}
    key = str(api_key or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    last_error = "获取模型列表失败"
    async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(timeout, connect=8.0)) as client:
        for url in urls:
            try:
                resp = await client.get(url, headers=headers)
            except httpx.HTTPError as e:
                raise AnalysisError(_friendly_network_error(e, base)) from e
            if resp.status_code in (401, 403):
                raise AnalysisError(_friendly_ai_error(resp.status_code, resp.text))
            if resp.status_code in (404, 405):
                if url != urls[-1]:
                    last_error = _friendly_ai_error(resp.status_code, resp.text)
                    continue
                raise AnalysisError("这个接口没有提供 /models 模型列表（或接口地址不对）；请检查接口地址，或直接手动填写模型名")
            if resp.status_code >= 400:
                raise AnalysisError(_friendly_ai_error(resp.status_code, resp.text))
            try:
                data = resp.json()
            except ValueError:
                raise AnalysisError("模型列表返回的不是 JSON，请检查接口地址")
            entries = data.get("data") if isinstance(data, dict) else data
            if isinstance(entries, dict):
                entries = entries.get("models") or entries.get("data") or []
            if not isinstance(entries, list):
                entries = []
            models: list[str] = []
            for item in entries:
                if isinstance(item, str):
                    name = item.strip()
                elif isinstance(item, dict):
                    name = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
                else:
                    name = ""
                if name and name not in models:
                    models.append(name)
            if not models:
                raise AnalysisError("接口没有返回可用模型列表，请手动填写模型名")
            return sorted(models)
    raise AnalysisError(last_error)


async def test_ai_connection(base_url: str, model: str, api_key: str = "", timeout: float = 45.0) -> dict:
    """用最小请求测试接口地址、Key 和模型是否真的可用。"""
    base = normalize_ai_base_url(base_url)
    model = str(model or "").strip()
    if not base:
        raise AnalysisError("请先填写 AI 接口地址")
    if not base.startswith(("http://", "https://")):
        raise AnalysisError("AI 接口地址需要以 http:// 或 https:// 开头")
    if not model:
        raise AnalysisError("请先选择或填写模型")
    key = str(api_key or "").strip()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "请只回复 OK"}],
        "stream": False,
    }
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(timeout, connect=10.0)) as client:
            resp = await client.post(f"{base}/chat/completions", headers=headers, json=payload)
    except httpx.HTTPError as e:
        raise AnalysisError(_friendly_network_error(e, base)) from e
    if resp.status_code >= 400:
        raise AnalysisError(_friendly_ai_error(resp.status_code, resp.text))
    try:
        data = resp.json()
    except ValueError:
        raise AnalysisError("接口返回的不是 JSON，请检查接口地址")
    if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
        raise AnalysisError("接口返回格式不像 OpenAI 兼容接口，请检查地址")
    latency_ms = int((time.perf_counter() - started) * 1000)
    reply = ""
    try:
        reply = str(data["choices"][0]["message"].get("content") or "")[:80]
    except (KeyError, IndexError, TypeError):
        reply = ""
    return {"ok": True, "message": "连接成功，模型可用", "model": model, "latency_ms": latency_ms, "reply": reply}


# ---------- 跨场知识库检索与回答 ----------

_KB_STOP_PHRASES = (
    "这场直播", "这场录屏", "直播里", "录像里", "视频里", "有没有", "是不是", "能不能", "怎么样",
    "怎么看待", "怎么看", "怎么", "如何", "什么", "哪些", "哪个", "哪里", "多少", "为什么", "为何",
    "请问", "关于", "提到过", "提到", "说过", "讲过", "讲了", "说了", "回答过", "以及", "还有",
    "然后", "就是", "这个", "那个", "这些", "那些", "我们", "你们", "他们", "主播", "老师",
    "可以", "吗", "呢", "吧", "啊", "呀", "的", "了", "是", "在", "有", "和", "与", "对", "把",
    "被", "我", "你", "他", "她", "它", "这", "那", "里", "中", "上", "下", "个", "场", "次",
)


def _kb_query_terms(question: str) -> tuple[str, list[str]]:
    """从中文问题里提取可做子串匹配的实词/二元组/三元组，不依赖分词库。"""
    raw = (question or "").strip().lower()
    clean = re.sub(r"[^0-9a-z_\u4e00-\u9fff]+", "", raw)
    stripped = clean
    for word in sorted(_KB_STOP_PHRASES, key=len, reverse=True):
        stripped = stripped.replace(word, " ")
    terms: set[str] = set()
    if 2 <= len(clean) <= 16:
        terms.add(clean)
    for word in re.findall(r"[a-z0-9_]{2,}", raw):
        terms.add(word)
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", stripped):
        length = len(run)
        if length <= 6:
            terms.add(run)
        for n in (2, 3):
            if length >= n:
                for i in range(length - n + 1):
                    terms.add(run[i : i + n])
    if not terms:
        for i in range(max(0, len(clean) - 1)):
            terms.add(clean[i : i + 2])
    normed: list[str] = []
    for term in terms:
        nt = _normalize_for_match(term)
        if nt and nt not in normed:
            normed.append(nt)
    normed.sort(key=lambda x: (-len(x), x))
    return clean, normed[:32]


def make_knowledge_candidates(db: Database, recordings: list[dict]) -> list[dict]:
    """把录像的观众问答和转写切成可检索片段，每个片段保留来源录像与时间范围。"""
    candidates: list[dict] = []
    for rec in recordings:
        base = {
            "recording_id": int(rec["id"]),
            "title": rec.get("title") or "未命名直播",
            "streamer_name": rec.get("streamer_name") or "",
            "started_at": rec.get("started_at") or "",
            "streamer_id": rec.get("streamer_id"),
        }
        report = db.get_ai_report(int(rec["id"]))
        if report:
            for q in report.get("qa") or []:
                question = str(q.get("question") or "").strip()
                if not question:
                    continue
                parts = [f"观众问题：{question}"]
                if q.get("answer"):
                    parts.append(f"回答：{str(q.get('answer')).strip()}")
                if q.get("answer_quote"):
                    parts.append(f"主播原话：{str(q.get('answer_quote')).strip()}")
                start = float(q.get("answered_at") or q.get("asked_at") or 0)
                end = float(q.get("answered_at_end") or start)
                if end < start:
                    end = start
                candidates.append({**base, "kind": "qa", "start": start, "end": end, "text": "\n".join(parts)})
            note_parts = []
            if report.get("summary"):
                note_parts.append(f"本场摘要：{str(report['summary']).strip()}")
            topics = [str(t).strip() for t in (report.get("topics") or []) if str(t).strip()]
            if topics:
                note_parts.append("主题：" + "、".join(topics))
            for kp in report.get("key_points") or []:
                if isinstance(kp, dict) and str(kp.get("text") or "").strip():
                    note_parts.append(f"知识点：{str(kp.get('text')).strip()}")
            if note_parts:
                candidates.append({
                    **base, "kind": "note", "start": 0.0,
                    "end": float(rec.get("duration_sec") or 0),
                    "text": "\n".join(note_parts),
                })
        transcript = db.get_transcript(int(rec["id"]))
        if transcript and transcript.get("segments"):
            segs = [
                {
                    "start": float(s.get("start") or 0),
                    "end": float(s.get("end") or 0),
                    "text": str(s.get("text") or "").strip(),
                }
                for s in transcript["segments"]
                if str(s.get("text") or "").strip()
            ]
            i = 0
            while i < len(segs):
                window = []
                chars = 0
                j = i
                while j < len(segs) and len(window) < 4 and (chars < 160 or not window):
                    window.append(segs[j])
                    chars += len(segs[j]["text"])
                    j += 1
                if not window:
                    break
                text = " ".join(seg["text"] for seg in window)
                candidates.append({
                    **base, "kind": "transcript",
                    "start": float(window[0]["start"]),
                    "end": float(window[-1]["end"] or window[-1]["start"]),
                    "text": text,
                })
                if j >= len(segs):
                    break
                i = max(i + 1, j - 1)  # 相邻窗口重叠一个片段，避免答案跨边界丢失
    return candidates


def score_kb_candidate(text: str, clean_query: str, terms: list[str]) -> tuple[float, int]:
    norm = _normalize_for_match(text)
    if not norm:
        return 0.0, 0
    score = 0.0
    matched = 0
    if len(clean_query) >= 2 and clean_query in norm:
        score += 10.0
        matched += 1
    for term in terms:
        if not term:
            continue
        count = norm.count(term)
        if count:
            matched += 1
            score += (1.2 + 0.8 * max(0, len(term) - 2)) * min(count, 3)
    return score, matched


def _kb_is_broad_question(question: str) -> bool:
    """「这些直播讲了什么」这类没有具体实词的宽泛问题，允许用最近录像的笔记兜底。"""
    raw = (question or "").strip().lower()
    clean = re.sub(r"[^0-9a-z_\u4e00-\u9fff]+", "", raw)
    stripped = clean
    for word in sorted(_KB_STOP_PHRASES, key=len, reverse=True):
        stripped = stripped.replace(word, " ")
    return not (re.search(r"[\u4e00-\u9fff]{2,}", stripped) or re.search(r"[a-z0-9_]{2,}", stripped))


def retrieve_knowledge_candidates(db: Database, question: str, *, recordings: list[dict] | None = None,
                                  streamer_id: int | None = None, date_from: str = "", date_to: str = "",
                                  max_candidates: int = 10, max_chars: int = 7000,
                                  filter_active: bool | None = None) -> tuple[list[dict], dict]:
    if recordings is None:
        recordings = db.knowledge_recordings(streamer_id=streamer_id, date_from=date_from, date_to=date_to)
    if filter_active is None:
        filter_active = bool(streamer_id is not None or date_from or date_to)
    clean, terms = _kb_query_terms(question)
    scope = {
        "recordings_searched": len(recordings),
        "matched_recordings": 0,
        "matched_sources": 0,
        "streamer_id": streamer_id,
        "date_from": date_from,
        "date_to": date_to,
    }
    if not recordings:
        return [], scope
    all_candidates = make_knowledge_candidates(db, recordings)
    scored: list[tuple[float, dict]] = []
    for cand in all_candidates:
        if cand.get("kind") == "note":
            continue  # 本场笔记只用于宽泛问题兜底；精确问答优先引用转写/QA 原文
        score, _matched = score_kb_candidate(cand["text"], clean, terms)
        if score > 0:
            if cand.get("kind") == "qa":
                score += 0.5
            scored.append((score, cand))
    if not scored and _kb_is_broad_question(question):
        # 宽泛问题（如“这些直播讲了什么”）：用最近几场录像的本场笔记兜底，而不是空手而归
        seen_rec: set[int] = set()
        for cand in all_candidates:
            if cand.get("kind") != "note" or cand["recording_id"] in seen_rec:
                continue
            seen_rec.add(cand["recording_id"])
            scored.append((0.0, cand))
            if len(scored) >= 4:
                break
        if scored:
            scope["fallback"] = True
    scope["matched_sources"] = len(scored)
    scope["matched_recordings"] = len({c["recording_id"] for _, c in scored})
    scored.sort(key=lambda x: (-x[0], -float(x[1].get("start") or 0)))
    selected: list[dict] = []
    total_chars = 0
    for score, cand in scored:
        text = cand["text"]
        if len(text) > 1200:
            text = text[:1200]
        if selected and total_chars + len(text) > max_chars:
            break
        item = {**cand, "text": text, "score": round(float(score), 2)}
        selected.append(item)
        total_chars += len(text)
        if len(selected) >= max_candidates:
            break
    for idx, item in enumerate(selected, 1):
        item["source_id"] = f"S{idx}"
    return selected, scope


def build_knowledge_prompt(question: str, candidates: list[dict]) -> str:
    lines = []
    for c in candidates:
        kind_label = {"qa": "观众问答", "note": "本场笔记"}.get(c.get("kind"), "口播转写")
        lines.append(
            f"[{c['source_id']}] 录像《{c.get('title') or '未命名直播'}》｜主播：{c.get('streamer_name') or '未知'}"
            f"｜{c.get('started_at') or ''}｜{kind_label} T{float(c.get('start') or 0):.0f}-{float(c.get('end') or 0):.0f}s\n{c['text']}"
        )
    materials = "\n\n".join(lines)
    return f"""你是个人学习助手。请只根据下面从用户历史直播录像中检索到的材料回答问题，不能补充材料之外的知识，也不要编造。

【用户问题】
{question}

【材料】
{materials}

要求：
1. 如果材料不足以回答，found 必须为 false，answer 写“这些录像里没有找到相关内容”，citations 为空数组。
2. 回答简洁准确，优先引用材料中的原话。
3. citations 只能引用材料编号 source_id；每条 quote 必须从对应材料原文中逐字摘录，不要改写。
4. 最多给 4 条 citations。
5. 只输出一个 JSON 对象，不要 markdown 代码块，不要解释：
{{"answer": "回答内容", "found": true, "confidence": 0.0, "citations": [{{"source_id": "S1", "quote": "材料原文摘录"}}]}}
confidence 是 0~1 的小数。"""


def normalize_knowledge_answer(obj: dict, candidates: list[dict]) -> dict:
    by_id = {str(c.get("source_id") or "").upper(): c for c in candidates}
    parsed_found_raw = obj.get("found")
    if isinstance(parsed_found_raw, str):
        parsed_found = parsed_found_raw.strip().lower() not in ("false", "0", "no", "否", "")
    else:
        parsed_found = bool(parsed_found_raw) if parsed_found_raw is not None else bool(obj.get("answer"))
    answer = str(obj.get("answer") or "").strip()
    citations: list[dict] = []
    seen: set[tuple] = set()
    if parsed_found:
        for raw in obj.get("citations") or []:
            if not isinstance(raw, dict):
                continue
            sid = str(raw.get("source_id") or raw.get("id") or "").strip().strip("[]").upper()
            cand = by_id.get(sid)
            if cand is None:
                continue
            quote = str(raw.get("quote") or "").strip().strip("“”\"'")
            if not quote:
                continue
            verified = bool(_normalize_for_match(quote)) and _normalize_for_match(quote) in _normalize_for_match(cand.get("text") or "")
            key = (cand["recording_id"], round(float(cand.get("start") or 0), 1), quote)
            if key in seen:
                continue
            seen.add(key)
            citations.append({
                "recording_id": cand["recording_id"],
                "recording_title": cand.get("title") or "",
                "streamer_name": cand.get("streamer_name") or "",
                "started_at": cand.get("started_at") or "",
                "kind": cand.get("kind") or "",
                "start": float(cand.get("start") or 0),
                "end": float(cand.get("end") or 0),
                "quote": quote,
                "verified": verified,
            })
            if len(citations) >= 4:
                break
    found = bool(parsed_found and citations)
    if parsed_found and not citations:
        answer = "这些录像里没有找到相关内容"
    if not found:
        citations = []
        if not answer:
            answer = "这些录像里没有找到相关内容"
    if not answer:
        answer = "（没有返回答案）" if found else "这些录像里没有找到相关内容"
    confidence = max(0.0, min(1.0, _num(obj.get("confidence"), 0.5)))
    return {"answer": answer, "found": found, "confidence": confidence, "citations": citations}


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
        if not self.settings.get("ai_enabled"):
            log.info("AI 学习笔记已关闭，取消排队任务：录像 #%s", rid)
            self.db.set_ai_status(rid, "none", None, progress=0, stage="")
            return
        log.info("开始 AI 分析：录像 #%s 《%s》", rid, rec.get("title") or "")
        try:
            path = Path(rec.get("file_path") or "")
            if not rec.get("file_path") or not path.exists():
                raise AnalysisError("录像文件不存在")
            self.db.set_ai_status(rid, "transcribing", progress=2, stage="提取音频…")
            transcript = await self._transcribe(path, rid)
            self.db.save_transcript(
                rid, transcript["engine"], "zh", transcript["duration"], transcript["segments"]
            )
            duration = float(rec.get("duration_sec") or transcript["duration"] or 0)
            self.db.set_ai_status(rid, "analyzing", progress=50, stage="正在生成学习笔记和问答…")
            chat = self.db.list_chat_messages(rid)
            report, usage = await self._analyze_segments(rid, rec, transcript["segments"], chat, duration)
            self.db.save_ai_report(
                rid, rec.get("streamer_id"), report["summary"], report["topics"], report["key_points"],
                str(self.settings.get("ai_model") or ""), transcript["engine"], usage, report["qa"],
            )
            self.db.set_ai_status(rid, "completed", progress=100, stage="完成")
            log.info("AI 分析完成：录像 #%s，问答 %s 条，转写 %s 段", rid, len(report["qa"]), len(transcript["segments"]))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("AI 分析失败：录像 #%s：%s", rid, e)
            self.db.set_ai_status(rid, "failed", str(e)[:800], stage="分析失败")

    async def _analyze_segments(self, rid: int, rec: dict, segments: list[dict],
                                 chat: list[dict], duration: float) -> tuple[dict, dict]:
        """短录像一次分析；长录像按时间窗分块抽取 QA/要点，再汇总整场笔记。"""
        chars = sum(len(str(s.get("text") or "")) for s in segments)
        if duration <= SINGLE_PASS_MAX_SEC or chars <= SINGLE_PASS_MAX_CHARS:
            prompt = build_prompt(rec, segments, chat)
            obj, usage = await self._call_llm(prompt)
            return normalize_report(obj, segments, duration), usage

        windows = chunk_windows(duration)
        total = len(windows)
        chunk_reports: list[dict] = []
        last_usage: dict = {}
        log.info("长录像分块分析：录像 #%s，%d 段，共 %d 个时间窗", rid, len(segments), total)
        for idx, (start, end) in enumerate(windows):
            chunk_segments = [
                s for s in segments
                if float(s.get("end") or 0) > start and float(s.get("start") or 0) < end
            ]
            if not chunk_segments:
                continue
            chunk_chat = [m for m in chat if start <= float(m.get("t_sec") or 0) < end]
            self.db.set_ai_status(rid, "analyzing", progress=50 + int(38 * idx / total),
                                  stage=f"正在分析第 {idx + 1}/{total} 段…")
            label = f"第 {idx + 1}/{total} 段（{start:.0f}–{end:.0f} 秒）"
            prompt = build_prompt(rec, chunk_segments, chunk_chat, chunk_label=label)
            obj, usage = await self._call_llm(prompt)
            last_usage = usage or last_usage
            chunk_reports.append(normalize_report(obj, chunk_segments, duration))
            self.db.set_ai_status(rid, "analyzing", progress=50 + int(38 * (idx + 1) / total),
                                  stage=f"已分析 {idx + 1}/{total} 段")
        if not chunk_reports:
            raise AnalysisError("没有可分析的口播内容")
        self.db.set_ai_status(rid, "analyzing", progress=92, stage="正在汇总整场笔记…")
        try:
            merge_obj, merge_usage = await self._call_llm(build_merge_prompt(rec, chunk_reports))
            notes = normalize_report(merge_obj, segments, duration)
            summary, topics, key_points = notes["summary"], notes["topics"], notes["key_points"]
            usage = merge_usage or last_usage
        except Exception as e:
            log.warning("合并整场笔记失败，使用分段结果兜底：%s", e)
            summary, topics, key_points = fallback_notes(chunk_reports, duration)
            usage = last_usage
        return {
            "summary": summary, "topics": topics, "key_points": key_points,
            "qa": merge_qa(chunk_reports),
        }, usage

    async def ask(self, recording_id: int, question: str) -> dict:
        """向一场已经转写好的录屏提问，回答只引用该场转写并附带时间戳。"""
        question = (question or "").strip()
        if not question:
            raise AnalysisError("问题不能为空")
        rec = self.db.get_recording(recording_id)
        if rec is None:
            raise AnalysisError("录像记录不存在")
        transcript = self.db.get_transcript(recording_id)
        if not transcript or not transcript.get("segments"):
            raise AnalysisError("这场录像还没有转写内容，请先完成 AI 笔记")
        segments = transcript["segments"]
        transcript_text = "\n".join(
            f"[T{s.get('start', 0):.0f}-{s.get('end', 0):.0f}] {str(s.get('text') or '').strip()}"
            for s in segments if str(s.get("text") or "").strip()
        )
        report = self.db.get_ai_report(recording_id) or {}
        prompt = f"""你是学习助手，只能根据下面这场直播录屏的口播转写回答用户问题，不能补充转写之外的知识。

录屏标题：{rec.get('title') or '未命名直播'}
录屏摘要：{report.get('summary') or '（无）'}

【口播转写（T 为秒）】
{transcript_text}

【用户问题】
{question}

要求：
1. 只依据上面的转写回答；找不到依据就明确说没有找到，不要编造。
2. 回答后给出 citations，每个引用包含 start、end（秒）和 quote（从转写中摘录的原话，不要改写）。
3. start/end 要对应引用原话所在的大致时间范围，便于点击跳到录像。
4. 只输出一个 JSON 对象，不要 markdown，不要解释：
{{"answer": "回答内容", "citations": [{{"start": 0, "end": 0, "quote": "转写原话"}}], "confidence": 0.0, "found": true}}
如果转写里没有答案，found 为 false，citations 为空数组。"""
        obj, _usage = await self._call_llm(prompt)
        answer = str(obj.get("answer") or "").strip()
        found_raw = obj.get("found")
        if isinstance(found_raw, str):
            found = found_raw.strip().lower() not in ("false", "0", "no", "否")
        else:
            found = bool(found_raw) if found_raw is not None else bool(answer)
        if not answer:
            answer = "这场录屏里没有找到相关内容" if not found else "（没有返回答案）"
        transcript_norm = _normalize_for_match("".join(str(s.get("text") or "") for s in segments))
        citations: list[dict] = []
        if found:
            for c in obj.get("citations") or []:
                if not isinstance(c, dict):
                    continue
                quote = str(c.get("quote") or "").strip()
                if not quote:
                    continue
                start = max(0.0, _num(c.get("start")))
                end = max(start, _num(c.get("end")))
                citations.append({
                    "start": start, "end": end, "quote": quote,
                    "verified": _normalize_for_match(quote) in transcript_norm,
                })
        confidence = max(0.0, min(1.0, _num(obj.get("confidence"), 0.5)))
        qid = self.db.save_recording_question(recording_id, question, answer, citations, confidence, found)
        return {
            "id": qid, "recording_id": recording_id, "question": question, "answer": answer,
            "citations": citations, "confidence": confidence, "found": found,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

    async def _transcribe(self, video_path: Path, recording_id: int) -> dict:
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
            self.db.set_ai_progress(recording_id, 8, "正在转写语音…")
            proc = await asyncio.create_subprocess_exec(
                helper, str(audio), str(out),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )

            async def pump_progress() -> None:
                assert proc.stdout is not None
                async for raw in proc.stdout:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("PROGRESS "):
                        continue
                    parts = line.split()
                    if len(parts) < 3:
                        continue
                    try:
                        done, total = float(parts[1]), float(parts[2])
                    except ValueError:
                        continue
                    frac = min(1.0, done / total) if total > 0 else 0.0
                    self.db.set_ai_progress(
                        recording_id, 10 + int(40 * frac), f"正在转写语音… {int(frac * 100)}%"
                    )

            async def read_stderr() -> bytes:
                assert proc.stderr is not None
                return await proc.stderr.read()

            stdout_task = asyncio.create_task(pump_progress())
            stderr_task = asyncio.create_task(read_stderr())
            try:
                await asyncio.wait_for(proc.wait(), 1800)
                await asyncio.gather(stdout_task, stderr_task)
            except asyncio.TimeoutError:
                proc.kill()
                stdout_task.cancel()
                stderr_task.cancel()
                raise AnalysisError("语音转写超时")
            err = stderr_task.result()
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

    async def ask_knowledge(self, question: str, *, streamer_id: int | None = None,
                            date_from: str = "", date_to: str = "") -> dict:
        """跨场知识库提问：默认检索全部已完成录像，先本地召回再由模型归纳并给出可核对来源。"""
        question = (question or "").strip()
        if not question:
            raise AnalysisError("问题不能为空")
        if not self.settings.get("ai_enabled"):
            raise AnalysisError("AI 功能已关闭")
        filter_active = bool(streamer_id is not None or date_from or date_to)
        recordings = self.db.knowledge_recordings(streamer_id=streamer_id, date_from=date_from, date_to=date_to)
        if not recordings:
            if filter_active:
                raise AnalysisError("当前筛选范围内没有可检索的录像，请调整筛选条件或先完成 AI 笔记")
            raise AnalysisError("还没有可检索的录像内容，请先完成至少一场录像的 AI 笔记")
        candidates, scope = retrieve_knowledge_candidates(
            self.db, question, recordings=recordings, streamer_id=streamer_id,
            date_from=date_from, date_to=date_to, filter_active=filter_active,
        )
        if not candidates:
            return {
                "question": question, "answer": "这些录像里没有找到相关内容", "found": False,
                "confidence": 0.0, "citations": [], "scope": scope,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        prompt = build_knowledge_prompt(question, candidates)
        obj, _usage = await self._call_llm(prompt)
        normalized = normalize_knowledge_answer(obj, candidates)
        return {
            "question": question,
            **normalized,
            "scope": scope,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

    async def _call_llm(self, prompt: str) -> tuple[dict, dict]:
        base = normalize_ai_base_url(self.settings.get("ai_base_url"))
        model = str(self.settings.get("ai_model") or "").strip()
        if not base or not model:
            raise AnalysisError("请先在设置里填写 AI 接口地址和模型")
        url = f"{base}/chat/completions"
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
                    # 不同模型/兼容服务的可选参数不同：遇到 400 时依次去掉可选参数重试
                    for _ in range(2):
                        if resp.status_code != 400:
                            break
                        removed = False
                        for field in ("reasoning_effort", "temperature"):
                            if field in payload:
                                payload.pop(field, None)
                                removed = True
                                break
                        if not removed:
                            break
                        resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code >= 400:
                        raise AnalysisError(_friendly_ai_error(resp.status_code, resp.text))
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
