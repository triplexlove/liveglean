"""带浏览器请求头、可选代理的 HTTP 客户端。整个应用共用一个实例，Cookie 随响应自动留存。"""
from __future__ import annotations

import asyncio
import os

import httpx

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}

PROXY_ENV_KEYS = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")


class DouyinClient:
    """按需创建 httpx 客户端；代理配置变化后自动重建。"""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._config_key: tuple | None = None
        self.proxy_mode = "direct"
        self.proxy_url = ""

    def configure(self, proxy_mode: str, proxy_url: str = "") -> None:
        """proxy_mode: direct（直连，忽略环境变量里的代理）| system（跟随环境变量）| custom。"""
        self.proxy_mode = proxy_mode
        self.proxy_url = proxy_url.strip() if proxy_mode == "custom" else ""

    def _build(self, read_timeout: float = 15.0) -> httpx.AsyncClient:
        timeout = httpx.Timeout(read_timeout, connect=10.0)
        if self.proxy_mode == "custom" and self.proxy_url:
            return httpx.AsyncClient(proxy=self.proxy_url, follow_redirects=True, timeout=timeout)
        return httpx.AsyncClient(follow_redirects=True, timeout=timeout, trust_env=self.proxy_mode == "system")

    def stream_client(self) -> httpx.AsyncClient:
        """给直播预览用的客户端：读超时更长，避免直播流中途断档时立刻报错。"""
        return self._build(read_timeout=30.0)

    def _ensure(self) -> httpx.AsyncClient:
        key = (self.proxy_mode, self.proxy_url)
        if self._client is None or self._config_key != key:
            if self._client is not None:
                # 旧客户端已关闭不了的异常不影响新请求，交给事件循环收尾
                try:
                    asyncio.get_running_loop().create_task(self._client.aclose())
                except RuntimeError:
                    pass
            self._client = self._build()
            self._config_key = key
        return self._client

    async def get(self, url: str, *, headers: dict | None = None) -> httpx.Response:
        merged = dict(BROWSER_HEADERS)
        if headers:
            merged.update(headers)
        return await self._ensure().get(url, headers=merged)

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()


def child_env(proxy_mode: str, proxy_url: str = "") -> dict:
    """给 ffmpeg 之类子进程用的环境变量：直连时去掉代理变量，自定义代理时写入 http(s)_proxy。"""
    env = dict(os.environ)
    if proxy_mode == "custom" and proxy_url.strip():
        env["http_proxy"] = env["https_proxy"] = proxy_url.strip()
    elif proxy_mode == "direct":
        for key in PROXY_ENV_KEYS:
            env.pop(key, None)
    return env
