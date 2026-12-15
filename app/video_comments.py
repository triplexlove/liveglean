"""视频作品评论：通过公开评论接口读取热门评论（免登录，当前每个视频约前 10 条）。"""
from __future__ import annotations

import re

from .douyin.client import MOBILE_USER_AGENT, DouyinClient

COMMENT_API = "https://www.iesdouyin.com/web/api/v2/comment/list/"
_ID_PATTERNS = (
    re.compile(r"/video/(\d{8,})"),
    re.compile(r"[?&]modal_id=(\d{8,})"),
    re.compile(r"[?&]aweme_id=(\d{8,})"),
    re.compile(r"^\s*(\d{8,})\s*$"),
)


def parse_aweme_id(text: str) -> str | None:
    for pattern in _ID_PATTERNS:
        m = pattern.search(text or "")
        if m:
            return m.group(1)
    return None


async def resolve_aweme_id(client: DouyinClient, text: str) -> str:
    aweme_id = parse_aweme_id(text)
    if aweme_id:
        return aweme_id
    raw = (text or "").strip()
    if not raw:
        raise ValueError("请输入抖音视频链接或视频 ID")
    url = raw if raw.startswith(("http://", "https://")) else f"https://{raw}"
    try:
        resp = await client.get(url, headers={"User-Agent": MOBILE_USER_AGENT})
    except Exception as e:
        raise ValueError(f"打不开这个链接：{e.__class__.__name__}") from e
    aweme_id = parse_aweme_id(str(resp.url))
    if not aweme_id:
        raise ValueError("链接里没有找到视频 ID，请粘贴抖音视频的完整链接")
    return aweme_id


async def fetch_video_comments(client: DouyinClient, aweme_id: str) -> list[dict]:
    url = f"{COMMENT_API}?aweme_id={aweme_id}&count=20&cursor=0&aid=1128"
    resp = await client.get(
        url,
        headers={"User-Agent": MOBILE_USER_AGENT, "Referer": "https://www.iesdouyin.com/"},
    )
    if resp.status_code != 200:
        raise ValueError(f"评论接口返回 HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise ValueError("评论接口返回的不是 JSON") from e
    raw = data.get("comments") or []
    out = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        user = c.get("user") or {}
        out.append({
            "cid": str(c.get("cid") or ""),
            "nickname": str(user.get("nickname") or ""),
            "text": str(c.get("text") or ""),
            "digg_count": int(c.get("digg_count") or 0),
            "ip_label": str(c.get("ip_label") or ""),
            "create_time": int(c.get("createTime") or c.get("create_time") or 0),
        })
    return out
