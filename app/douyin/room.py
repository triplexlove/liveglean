"""直播间页面里内嵌的房间数据：开播状态、标题、流地址。

抖音直播间页面 live.douyin.com/<ID> 不需要签名，服务端渲染时会把房间信息写进页面里的
React 数据流（self.__pace_f.push 的片段）。这里把数据解析出来。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .client import DouyinClient
from .errors import AntiBotChallenge, DetectionLimited, DouyinError, RoomUnavailable

ROOM_URL = "https://live.douyin.com/{rid}"
LIVE_STATUS, OFFLINE_STATUS = 2, 4

# 优先级：FULL_HD1 是转码后的最高档，ORIGIN 是主播原始推流，其余依次
QUALITY_ORDER = ("FULL_HD1", "HD1", "ORIGIN", "SD1", "SD2", "LD1")

_PACE_PUSH = "self.__pace_f.push("
_CHALLENGE_MARK = "_$jsvmprt"


@dataclass
class RoomInfo:
    web_rid: str
    room_id: str | None = None
    status: int | None = None
    title: str = ""
    nickname: str = ""
    sec_uid: str | None = None
    user_count: str = ""
    stream_url: str | None = None
    stream_urls: dict = field(default_factory=dict)  # {"flv": {...}, "hls": {...}}

    @property
    def is_live(self) -> bool:
        return self.status == LIVE_STATUS

    @property
    def is_recordable(self) -> bool:
        return self.is_live and bool(self.stream_url)


def _rsc_payload(html: str) -> str:
    """拼接页面里所有 React 服务端数据片段。"""
    decoder = json.JSONDecoder()
    chunks: list[str] = []
    pos = 0
    while True:
        start = html.find(_PACE_PUSH, pos)
        if start < 0:
            break
        pos = start + len(_PACE_PUSH)
        try:
            value, _ = decoder.raw_decode(html, pos)
        except ValueError:
            continue
        if isinstance(value, list):
            chunks.extend(item for item in value if isinstance(item, str))
    return "".join(chunks)


def _object_after(text: str, key: str, start: int) -> tuple[dict | None, int]:
    """取出 text 中自 start 起第一个 `"key":{...}` 的完整对象，返回 (对象, 结束位置)。"""
    idx = text.find(f'"{key}":', start)
    if idx < 0:
        return None, start
    idx = text.find("{", idx + len(key) + 3)
    if idx < 0:
        return None, start
    depth = 0
    in_str = escaped = False
    for i in range(idx, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[idx : i + 1]), i + 1
                except ValueError:
                    return None, i + 1
    return None, start


def _first_room(text: str) -> dict | None:
    """页面里第一个带房间数据的 roomInfo（前面的空对象是页面的默认状态）。"""
    pos = 0
    while True:
        info, pos = _object_after(text, "roomInfo", pos)
        if info is None:
            return None
        room = info.get("room")
        if isinstance(room, dict) and room:
            return room


_JS_ESCAPES = {"\\": "\\", "/": "/", '"': '"', "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "'": "'"}


def _unescape_js(text: str) -> str:
    """还原 JS 字符串字面量里的转义（\\\" \\\\ \\u0026 等），中文等多字节字符保持原样。"""

    def repl(match: re.Match) -> str:
        hex_digits = match.group(1)
        if hex_digits is not None:
            try:
                return chr(int(hex_digits, 16))
            except ValueError:
                return match.group(0)
        return _JS_ESCAPES.get(match.group(2), match.group(0))

    return re.sub(r"\\(?:u([0-9a-fA-F]{4})|(.))", repl, text, flags=re.S)


def _room_from_regex(html: str) -> dict | None:
    """数据流片段不是合法 JSON 时的兜底：反转义一段原文后直接截取房间对象。"""
    match = re.search(r'\{\\"room\\":\{', html)
    if not match:
        return None
    text = _unescape_js(html[match.start() : match.start() + 400_000])
    room, _ = _object_after(text, "room", 0)
    return room


def extract_room(html: str) -> dict | None:
    room = _first_room(_rsc_payload(html))
    if room is None:
        room = _room_from_regex(html)
    return room


def _url_of(value) -> str | None:
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        return value.get("url") or None
    return None


def _origin_variants(stream_url: dict) -> tuple[str, str]:
    """有原始推流（ORIGIN）时返回它的 flv / hls 地址，需要带上编码参数。"""
    try:
        core = (stream_url.get("live_core_sdk_data") or {}).get("pull_data") or {}
        origin = ((json.loads(core.get("stream_data") or "{}").get("data") or {}).get("origin") or {}).get("main") or {}
        codec = (json.loads(origin.get("sdk_params") or "{}").get("VCodec") or "").strip()
        suffix = f"&codec={codec}" if codec else ""
        return (origin.get("flv") or "").replace("\\u0026", "&") + suffix, (
            origin.get("hls") or ""
        ).replace("\\u0026", "&") + suffix
    except (TypeError, ValueError, AttributeError):
        return "", ""


def pick_stream_url(room: dict) -> tuple[str | None, dict]:
    """挑选录制地址：优先 FLV，再 HLS；每类里按清晰度优先级取最高档。"""
    stream_url = room.get("stream_url") or {}
    flv = {k: u for k, v in (stream_url.get("flv_pull_url") or {}).items() if (u := _url_of(v))}
    hls = {k: u for k, v in (stream_url.get("hls_pull_url_map") or {}).items() if (u := _url_of(v))}
    origin_flv, origin_hls = _origin_variants(stream_url)
    if origin_flv:
        flv.setdefault("ORIGIN", origin_flv)
    if origin_hls:
        hls.setdefault("ORIGIN", origin_hls)

    for source in (flv, hls):
        for quality in QUALITY_ORDER:
            if source.get(quality):
                return source[quality], {"flv": flv, "hls": hls}
        if source:
            return next(iter(source.values())), {"flv": flv, "hls": hls}
    return None, {"flv": flv, "hls": hls}


def preview_stream_url(room: RoomInfo) -> str | None:
    """实时预览优先用低码率档，省带宽也不和录制抢带宽；没有低档再用当前选中的流。"""
    flv = room.stream_urls.get("flv") or {}
    for quality in ("SD1", "SD2", "LD1"):
        if flv.get(quality):
            return flv[quality]
    return room.stream_url or (next(iter(flv.values()), None) if flv else None)


async def fetch_room(client: DouyinClient, web_rid: str) -> RoomInfo:
    resp = await client.get(ROOM_URL.format(rid=web_rid), headers={"Referer": "https://live.douyin.com/"})
    html = resp.text
    if _CHALLENGE_MARK in html:
        raise AntiBotChallenge("抖音要求通过人机验证，稍后会自动重试")
    if resp.status_code in (403, 429, 444):
        raise DetectionLimited(f"抖音暂时限制了访问（HTTP {resp.status_code}），稍后会自动重试")
    if resp.status_code != 200:
        raise DouyinError(f"直播间页面返回 HTTP {resp.status_code}")
    room = extract_room(html)
    if room is None:
        raise RoomUnavailable("抖音暂时没有返回直播间数据，稍后会自动重试")

    stream_url, all_urls = pick_stream_url(room)
    owner = room.get("owner") or {}
    return RoomInfo(
        web_rid=web_rid,
        room_id=str(room.get("id_str") or "") or None,
        status=room.get("status"),
        title=str(room.get("title") or "").strip(),
        nickname=str(owner.get("nickname") or "").strip(),
        sec_uid=owner.get("sec_uid") or None,
        user_count=str(room.get("user_count_str") or ""),
        stream_url=stream_url,
        stream_urls=all_urls,
    )
