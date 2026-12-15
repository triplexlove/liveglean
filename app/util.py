"""共享的小工具：时段判断、文件名清洗、时间格式化。所有时间都是本地时间。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta

WEEKDAY_LABELS = ["一", "二", "三", "四", "五", "六", "日"]
ALL_DAYS = frozenset(range(7))


def parse_hhmm(value: str) -> dtime:
    parts = str(value).strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"时间格式应为 HH:MM：{value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围：{value!r}")
    return dtime(hour=hour, minute=minute)


@dataclass(frozen=True)
class Window:
    """一个监控时段。end 早于 start 表示跨零点（例如 22:00–01:00）。"""

    days: frozenset[int]  # 0 = 周一 … 6 = 周日
    start: dtime
    end: dtime
    hard_stop: bool = False


def windows_from_rows(rows) -> list[Window]:
    return [
        Window(
            days=frozenset(int(d) for d in (row["days_of_week"] or "").split(",") if d.strip()),
            start=parse_hhmm(row["start_time"]),
            end=parse_hhmm(row["end_time"]),
            hard_stop=bool(row["hard_stop"]),
        )
        for row in rows
    ]


def active_window(windows: list[Window], now: datetime) -> Window | None:
    """返回包含 `now` 的时段；没有配置时段视为全天候，返回 None。"""
    t = now.time()
    today = now.weekday()
    for w in windows:
        if w.start <= w.end:
            if today in w.days and w.start <= t < w.end:
                return w
        elif (today in w.days and t >= w.start) or ((today - 1) % 7 in w.days and t < w.end):
            return w
    return None


def in_window(windows: list[Window], now: datetime) -> bool:
    return not windows or active_window(windows, now) is not None


def window_end(w: Window, now: datetime) -> datetime:
    """时段 `w` 在 `now` 这一轮的绝对结束时间。"""
    end_today = datetime.combine(now.date(), w.end)
    if w.start <= w.end or now.time() < w.end:
        return end_today
    return end_today + timedelta(days=1)


def next_window_start(windows: list[Window], now: datetime) -> datetime | None:
    best: datetime | None = None
    for w in windows:
        for offset in range(8):
            day: date = now.date() + timedelta(days=offset)
            if day.weekday() not in w.days:
                continue
            cand = datetime.combine(day, w.start)
            if cand > now and (best is None or cand < best):
                best = cand
    return best


def describe_days(days: set[int] | frozenset[int]) -> str:
    """把星期集合压缩成 '周一至周五' / '周一、周三、周五' 这样的短文本。"""
    if not days:
        return "未选择"
    if days == ALL_DAYS:
        return "每天"
    ordered = sorted(days)
    if ordered == [0, 1, 2, 3, 4]:
        return "工作日"
    if ordered == [5, 6]:
        return "周末"
    if len(ordered) >= 3 and ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"周{WEEKDAY_LABELS[ordered[0]]}至周{WEEKDAY_LABELS[ordered[-1]]}"
    return "、".join(f"周{WEEKDAY_LABELS[d]}" for d in ordered)


def describe_windows(windows: list[Window]) -> str:
    if not windows:
        return "全天候监控"
    parts = []
    for w in windows:
        text = f"{w.start:%H:%M}–{w.end:%H:%M}"
        if w.hard_stop:
            text += "（到点停）"
        parts.append(f"{describe_days(w.days)} {text}")
    return "；".join(parts)


_FILENAME_BAD = set('\\/:*?"<>|\r\n\t')


def sanitize_filename(name: str, max_len: int = 40) -> str:
    """去掉路径分隔符、控制字符、零宽字符和表情符号，适合做文件名。"""
    name = unicodedata.normalize("NFKC", name or "")
    kept = []
    for ch in name:
        if ch in _FILENAME_BAD:
            continue
        if unicodedata.category(ch).startswith(("C", "M", "So")):
            continue
        kept.append(ch)
    name = re.sub(r"\s+", " ", "".join(kept)).strip(" .")
    return name[:max_len] or "直播"


def parse_out_time(value: str) -> float | None:
    """把 ffmpeg 的 out_time（HH:MM:SS.micro 或 N/A）转成秒。"""
    value = value.strip()
    if value in ("", "N/A"):
        return None
    try:
        h, m, s = value.split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except ValueError:
        return None


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_bytes(n: int | None) -> str:
    if not n:
        return "0 B"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def fmt_dt(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value).strftime("%m-%d %H:%M:%S")
    except ValueError:
        return value


def normalize_question(text: str) -> str:
    """把问题归一化后用于跨场次聚合：去空白、标点和常见语气词。"""
    text = re.sub(r"\s+", "", text or "")
    text = re.sub(r"[，。！？、；：,.!?;:\"'“”‘’（）()【】\[\]…~～]+", "", text)
    return text.lower()
