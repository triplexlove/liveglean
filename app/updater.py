"""应用更新检查（轻量版）：读取 latest.json，只提示新版本并引导下载，不自动覆盖 App。"""
from __future__ import annotations

import re
import time
from datetime import datetime

import httpx

from . import __version__
from .settings import (
    DEFAULT_UPDATE_MANIFEST_URL,
    LEGACY_UPDATE_MANIFEST_URL,
    Settings,
)

DEFAULT_UPDATE_MANIFEST_URL = DEFAULT_UPDATE_MANIFEST_URL
# 默认检查地址走国内可访问的 GitHub 镜像；按顺序回退，最后再尝试 GitHub 直连。
GITHUB_MIRRORS = ("https://gh-proxy.com/", "https://ghfast.top/")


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


def _strip_mirror(url: str) -> tuple[str, str | None]:
    for prefix in GITHUB_MIRRORS:
        if url.startswith(prefix):
            return url[len(prefix):], prefix
    return url, None


def manifest_candidates(url: str) -> list[str]:
    """默认 GitHub raw 清单会依次尝试镜像和直连；自定义地址则原样请求。"""
    inner, used_prefix = _strip_mirror(url)
    if url == LEGACY_UPDATE_MANIFEST_URL or url == DEFAULT_UPDATE_MANIFEST_URL or inner == LEGACY_UPDATE_MANIFEST_URL:
        order: list[str] = []
        primary_prefix = used_prefix or GITHUB_MIRRORS[0]
        for prefix in (primary_prefix, *GITHUB_MIRRORS):
            candidate = prefix + inner
            if candidate not in order:
                order.append(candidate)
        if inner not in order:
            order.append(inner)
        return order
    return [url]


def proxied_download_url(download_url: str, source_url: str) -> str:
    """如果清单是通过 GitHub 镜像拿到的，下载链接也走同一个镜像。"""
    if not download_url:
        return ""
    _, mirror_prefix = _strip_mirror(source_url)
    if mirror_prefix and download_url.startswith(("https://github.com/", "https://raw.githubusercontent.com/")):
        return mirror_prefix + download_url
    return download_url


def _client_kwargs(settings: Settings) -> dict:
    mode = settings.get("proxy_mode")
    if mode == "custom" and settings.get("proxy_url"):
        return {"proxy": str(settings.get("proxy_url")), "trust_env": False}
    if mode == "system":
        return {"trust_env": True}
    return {"trust_env": False}


async def check_for_update(settings: Settings) -> dict:
    url = str(settings.get("update_manifest_url") or "").strip()
    if not url:
        raise UpdateError("还没有配置更新检查地址")
    if not url.startswith(("http://", "https://")):
        raise UpdateError("更新检查地址需要以 http:// 或 https:// 开头")
    options = _client_kwargs(settings)
    candidates = manifest_candidates(url)
    deadline = time.monotonic() + 18.0
    resp: httpx.Response | None = None
    used_url = url
    last_error: UpdateError | None = None
    for candidate in candidates:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        timeout = httpx.Timeout(min(8.0, max(2.5, remaining)), connect=min(4.0, max(1.5, remaining)))
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, **options) as client:
                r = await client.get(candidate, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
        except httpx.TimeoutException:
            last_error = UpdateError("检查更新超时，请稍后再试，或检查网络/更新地址")
            continue
        except httpx.HTTPError as e:
            last_error = UpdateError(f"连不上更新服务器（{e.__class__.__name__}）")
            continue
        if r.status_code >= 400:
            last_error = UpdateError(f"更新服务器返回 HTTP {r.status_code}")
            continue
        resp = r
        used_url = candidate
        break
    if resp is None:
        raise last_error or UpdateError("连不上更新服务器，请稍后再试")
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
    download_url = _safe_url(data, "download_url")
    if download_url:
        download_url = proxied_download_url(download_url, used_url)
    return {
        "current_version": __version__,
        "latest_version": latest,
        "update_available": available,
        "notes": str(data.get("notes") or "").strip(),
        "published_at": str(data.get("published_at") or "").strip(),
        "download_url": download_url,
        "release_url": _safe_url(data, "release_url"),
        "sha256": str(data.get("sha256") or "").strip(),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "source": used_url,
    }
