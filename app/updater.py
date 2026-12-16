"""应用更新检查（轻量版）：读取 latest.json，只提示新版本并引导下载，不自动覆盖 App。"""
from __future__ import annotations

import re
from datetime import datetime

import httpx

from . import __version__
from .settings import Settings

DEFAULT_UPDATE_MANIFEST_URL = "https://raw.githubusercontent.com/triplexlove/liveglean/main/update/latest.json"


class UpdateError(Exception):
    pass


def parse_version(raw: str) -> tuple[int, ...]:
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", str(raw or ""))
    if not m:
        raise UpdateError("版本号格式不正确")
    return tuple(int(x) for x in m.group(1).split("."))


def is_newer(latest: str, current: str = __version__) -> bool:
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def _safe_url(data: dict, key: str) -> str:
    value = str(data.get(key) or "").strip()
    return value if value.startswith(("http://", "https://")) else ""


async def check_for_update(settings: Settings) -> dict:
    url = str(settings.get("update_manifest_url") or "").strip()
    if not url:
        raise UpdateError("还没有配置更新检查地址")
    if not url.startswith(("http://", "https://")):
        raise UpdateError("更新检查地址需要以 http:// 或 https:// 开头")
    mode = settings.get("proxy_mode")
    kwargs: dict = {"follow_redirects": True, "timeout": httpx.Timeout(10.0, connect=6.0)}
    if mode == "custom" and settings.get("proxy_url"):
        kwargs["proxy"] = str(settings.get("proxy_url"))
        kwargs["trust_env"] = False
    elif mode == "system":
        kwargs["trust_env"] = True
    else:
        kwargs["trust_env"] = False
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    except httpx.TimeoutException as e:
        raise UpdateError("检查更新超时，请稍后再试，或检查网络/更新地址") from e
    except httpx.HTTPError as e:
        raise UpdateError(f"连不上更新服务器（{e.__class__.__name__}）") from e
    if resp.status_code >= 400:
        raise UpdateError(f"更新服务器返回 HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise UpdateError("更新信息不是合法 JSON") from e
    if not isinstance(data, dict):
        raise UpdateError("更新信息格式不正确")
    latest = str(data.get("version") or data.get("latest_version") or "").strip()
    if not latest:
        raise UpdateError("更新信息缺少版本号")
    available = is_newer(latest)
    return {
        "current_version": __version__,
        "latest_version": latest,
        "update_available": available,
        "notes": str(data.get("notes") or "").strip(),
        "published_at": str(data.get("published_at") or "").strip(),
        "download_url": _safe_url(data, "download_url"),
        "release_url": _safe_url(data, "release_url"),
        "sha256": str(data.get("sha256") or "").strip(),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "source": url,
    }
