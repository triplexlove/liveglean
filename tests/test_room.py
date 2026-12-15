import json

from app.douyin.room import RoomInfo, extract_room, pick_stream_url, preview_stream_url, _unescape_js

OWNER = {"nickname": "李老师", "sec_uid": "MS4wLjABAAAAabcdefghijklmnopqrstuv"}


def _page(*payloads) -> str:
    """模拟直播间页面：每个 payload 是一段 React 数据流（可为字符串或对象）。"""
    chunks = []
    for p in payloads:
        text = p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)
        chunks.append(f"<script>self.__pace_f.push([1,{json.dumps(text, ensure_ascii=False)}])</script>")
    return f"<html><head></head><body>{''.join(chunks)}</body></html>"


def _room(status=2, **extra) -> dict:
    room = {"id_str": "777", "status": status, "title": "期末复习", "owner": OWNER}
    room.update(extra)
    return {"state": {"roomStore": {"roomInfo": {"room": room}}}}


DEFAULT_STORE = {"state": {"roomStore": {"roomInfo": {}, "liveStatus": "normal"}}}


def test_extract_room_skips_empty_default_store():
    html = _page(DEFAULT_STORE, _room())
    room = extract_room(html)
    assert room["title"] == "期末复习"
    assert room["owner"]["nickname"] == "李老师"


def test_extract_room_returns_none_without_room():
    assert extract_room(_page(DEFAULT_STORE)) is None
    assert extract_room("<html></html>") is None


def test_extract_room_falls_back_when_chunk_is_not_json():
    # 真实页面偶尔会出现非 JSON 的转义，走正则兜底；标题里有转义引号、中文和 &
    raw = r'x{\"room\":{\"id_str\":\"9\",\"status\":4,\"title\":\"a\\\"b \u4e2d\",\"note\":\"x\\u0026y\"}} y'
    room = extract_room(f"<html>{raw}</html>")
    assert room == {"id_str": "9", "status": 4, "title": 'a"b 中', "note": "x&y"}


def test_unescape_js_keeps_multibyte_characters():
    assert _unescape_js("中文 \\u4e2d \\\"q\\\" \\\\ \\n") == '中文 中 "q" \\ \n'


def test_pick_stream_url_prefers_highest_transcoded_flv():
    room = {
        "stream_url": {
            "flv_pull_url": {"SD1": "http://cdn/sd.flv", "FULL_HD1": "http://cdn/hd.flv"},
            "hls_pull_url_map": {"FULL_HD1": "http://cdn/hd/index.m3u8"},
        }
    }
    url, _ = pick_stream_url(room)
    assert url == "http://cdn/hd.flv"


def test_pick_stream_url_uses_origin_when_present():
    origin = {"flv": "http://cdn/origin.flv?x=1", "sdk_params": json.dumps({"VCodec": "h265"})}
    stream_data = json.dumps({"data": {"origin": {"main": origin}}})
    room = {"stream_url": {"flv_pull_url": {"SD1": "http://cdn/sd.flv"},
                           "live_core_sdk_data": {"pull_data": {"stream_data": stream_data}}}}
    url, all_urls = pick_stream_url(room)
    assert url == "http://cdn/origin.flv?x=1&codec=h265"  # ORIGIN 优先于 SD1，并带上编码参数
    assert all_urls["flv"]["ORIGIN"] == "http://cdn/origin.flv?x=1&codec=h265"


def test_pick_stream_url_falls_back_to_hls_then_none():
    url, _ = pick_stream_url({"stream_url": {"hls_pull_url_map": {"SD1": "http://cdn/sd/index.m3u8"}}})
    assert url == "http://cdn/sd/index.m3u8"
    assert pick_stream_url({"stream_url": {}})[0] is None


def test_preview_prefers_low_bitrate_then_falls_back():
    room = RoomInfo(web_rid="1", stream_url="http://best.flv",
                    stream_urls={"flv": {"FULL_HD1": "http://fhd.flv", "SD1": "http://sd.flv"}, "hls": {}})
    assert preview_stream_url(room) == "http://sd.flv"
    fallback = RoomInfo(web_rid="1", stream_url="http://best.flv",
                        stream_urls={"flv": {"FULL_HD1": "http://fhd.flv"}, "hls": {}})
    assert preview_stream_url(fallback) == "http://best.flv"
