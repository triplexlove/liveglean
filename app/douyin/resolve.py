"""把用户输入的任意形式（分享短链、主页链接、直播间链接、抖音号、sec_uid）解析成一个主播。"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from .client import MOBILE_USER_AGENT, DouyinClient
from .errors import DouyinError, ProfileNotFound
from .profile import SEC_UID_PATTERN, fetch_profile
from .room import ROOM_URL

_LIVE_ROOM_RE = re.compile(r"live\.douyin\.com/([A-Za-z0-9_-]+)")
_REFLOW_RE = re.compile(r"webcast\.amemv\.com/webcast/reflow/(\d+)")
_SEC_UID_RE = re.compile(SEC_UID_PATTERN)
_UNIQUE_ID_RE = re.compile(r"[A-Za-z0-9_.-]{3,64}")


@dataclass
class Target:
    web_rid: str  # 用在 live.douyin.com/<web_rid> 里的 ID
    sec_uid: str | None
    nickname: str
    avatar_url: str = ""
    signature: str = ""
    unique_id: str = ""  # 抖音号，可能和 web_rid 不同

    @property
    def live_url(self) -> str:
        return ROOM_URL.format(rid=self.web_rid)


async def _follow_share(client: DouyinClient, text: str) -> str:
    url = text if text.startswith(("http://", "https://")) else f"https://{text}"
    try:
        resp = await client.get(url, headers={"User-Agent": MOBILE_USER_AGENT})
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        raise DouyinError("打不开这个链接，请检查链接是否完整") from e
    return str(resp.url)


async def resolve_target(client: DouyinClient, text: str) -> Target:
    text = (text or "").strip()
    if not text:
        raise ValueError("请输入主播的分享链接、抖音号或直播间链接")

    is_url = "://" in text or text.startswith(("v.douyin.com/", "www.douyin.com/", "live.douyin.com/"))
    if is_url and "live.douyin.com/" not in text:
        # 分享短链或主页链接：跟随跳转拿到 sec_uid
        final = await _follow_share(client, text)
        if "live.douyin.com/" in final:
            text = final
        else:
            sec_uid = _SEC_UID_RE.search(final) or re.search(r"sec_user_id=([\w-]+)", final)
            if not sec_uid:
                raise DouyinError("这个链接里没有找到用户信息，请确认是主播主页的分享链接")
            profile = await fetch_profile(client, sec_uid.group(0))
            if not profile.unique_id:
                raise ProfileNotFound("这个账号没有可用的抖音号，请直接填写直播间链接")
            return Target(
                web_rid=profile.unique_id,
                sec_uid=profile.sec_uid,
                nickname=profile.nickname,
                avatar_url=profile.avatar_url,
                signature=profile.signature,
                unique_id=profile.unique_id,
            )

    room = _LIVE_ROOM_RE.search(text)
    if room:
        web_rid = room.group(1)
        profile = None
        reflow = _REFLOW_RE.search(text)
        sec_uid = None
        if reflow:
            m = re.search(r"sec_user_id=([\w-]+)", text)
            sec_uid = m.group(1) if m else None
        elif _SEC_UID_RE.search(text):
            sec_uid = _SEC_UID_RE.search(text).group(0)
        if sec_uid:
            try:
                profile = await fetch_profile(client, sec_uid)
            except ProfileNotFound:
                profile = None
        return Target(
            web_rid=web_rid,
            sec_uid=profile.sec_uid if profile else sec_uid,
            nickname=profile.nickname if profile else web_rid,
            avatar_url=profile.avatar_url if profile else "",
            signature=profile.signature if profile else "",
            unique_id=profile.unique_id if profile else "",
        )

    sec_uid = _SEC_UID_RE.search(text)
    if sec_uid:
        profile = await fetch_profile(client, sec_uid.group(0))
        if not profile.unique_id:
            raise ProfileNotFound("这个账号没有可用的抖音号，请直接填写直播间链接")
        return Target(
            web_rid=profile.unique_id,
            sec_uid=profile.sec_uid,
            nickname=profile.nickname,
            avatar_url=profile.avatar_url,
            signature=profile.signature,
            unique_id=profile.unique_id,
        )

    if _UNIQUE_ID_RE.fullmatch(text):
        # 裸抖音号：默认抖音号即直播间 ID，资料等开播后从直播间页面补全
        return Target(web_rid=text, sec_uid=None, nickname=text, unique_id=text)

    raise ValueError("无法识别这个输入，请粘贴主播主页分享链接或直播间链接")
