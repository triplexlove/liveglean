"""根据 sec_uid 读取用户资料（抖音号、昵称、头像、简介）。"""
from __future__ import annotations

from dataclasses import dataclass, field

from .client import DouyinClient
from .errors import ProfileNotFound

PROFILE_API = "https://www.iesdouyin.com/web/api/v2/user/info/"

# 抖音的 sec_uid 形如 MS4wLjABAAAA… ，出现在个人主页链接和分享链接里
SEC_UID_PATTERN = r"MS4wLjABAAAA[A-Za-z0-9_-]{20,}"


@dataclass
class Profile:
    sec_uid: str
    unique_id: str  # 抖音号；默认抖音号同时就是直播间地址里的数字 ID
    nickname: str
    avatar_url: str = ""
    signature: str = ""
    raw: dict = field(default_factory=dict, repr=False)


async def fetch_profile(client: DouyinClient, sec_uid: str) -> Profile:
    resp = await client.get(
        f"{PROFILE_API}?sec_uid={sec_uid}",
        headers={"Referer": "https://www.iesdouyin.com/"},
    )
    if resp.status_code != 200:
        raise ProfileNotFound(f"用户资料接口返回 HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise ProfileNotFound("用户资料接口返回的不是 JSON") from e
    info = (data or {}).get("user_info") or {}
    if not info.get("nickname") and not info.get("unique_id"):
        raise ProfileNotFound("查不到这个用户的资料，请试试直接填写直播间链接")
    avatars = (info.get("avatar_medium") or info.get("avatar_thumb") or {}).get("url_list") or [""]
    return Profile(
        sec_uid=info.get("sec_uid") or sec_uid,
        unique_id=str(info.get("unique_id") or "").strip(),
        nickname=str(info.get("nickname") or "").strip() or info.get("unique_id") or "未知主播",
        avatar_url=avatars[0] or "",
        signature=str(info.get("signature") or "").strip(),
        raw=info,
    )
