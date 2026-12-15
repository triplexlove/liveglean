"""macOS 通知。失败不影响主流程。"""
from __future__ import annotations

import asyncio
import json
import logging

log = logging.getLogger("douyin.notify")


async def notify(title: str, message: str = "") -> None:
    script = f"display notification {json.dumps(message, ensure_ascii=False)} with title {json.dumps(title, ensure_ascii=False)}"
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript", "-e", script, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await asyncio.wait_for(proc.wait(), timeout=5)
    except (OSError, asyncio.TimeoutError) as e:
        log.debug("通知发送失败：%s", e)
