"""直播弹幕采集：启动 MIT 的 douyinLive 服务，通过它的 WebSocket 读取聊天消息。"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
from pathlib import Path

import websockets

from .db import Database
from .settings import Settings, app_home, find_live_binary

log = logging.getLogger("douyin.chat")


def _free_port(start: int = 10890) -> int:
    for port in range(start, start + 30):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    return start


async def _port_open(port: int, timeout: float = 0.3) -> bool:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False


class ChatCaptureManager:
    """管理 douyinLive sidecar 和每个录制场次的弹幕连接。"""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._process: asyncio.subprocess.Process | None = None
        self._port: int | None = None
        self._log_file = None
        self._lock = asyncio.Lock()

    async def _ensure_sidecar(self) -> int | None:
        async with self._lock:
            if self._process is not None and self._process.returncode is None and self._port:
                return self._port
            binary = find_live_binary()
            if not binary or not Path(binary).exists():
                log.warning("找不到弹幕采集服务 douyinLive，跳过弹幕采集")
                return None
            port = _free_port()
            log_dir = app_home() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            self._log_file = open(log_dir / "chat-sidecar.log", "ab")
            self._process = await asyncio.create_subprocess_exec(
                binary, "--port", str(port), "--log-level", "warn",
                stdout=self._log_file, stderr=self._log_file,
            )
            self._port = port
            for _ in range(80):
                if await _port_open(port):
                    log.info("弹幕采集服务已启动：%s 端口 %s", binary, port)
                    return port
                if self._process.returncode is not None:
                    log.warning("弹幕采集服务启动失败，退出码 %s", self._process.returncode)
                    return None
                await asyncio.sleep(0.1)
            log.warning("弹幕采集服务启动超时")
            return None

    async def begin(self, recording_id: int, streamer_id: int | None, web_rid: str, session) -> asyncio.Task | None:
        if not self.settings.get("ai_chat_capture"):
            return None
        port = await self._ensure_sidecar()
        if port is None:
            return None
        return asyncio.create_task(self._run(port, recording_id, streamer_id, web_rid, session))

    async def _run(self, port: int, recording_id: int, streamer_id: int | None, web_rid: str, session) -> None:
        url = f"ws://127.0.0.1:{port}/ws/{web_rid}"
        while not session.stop_requested:
            try:
                async with websockets.connect(url, open_timeout=15, ping_interval=20, ping_timeout=20) as ws:
                    log.info("开始采集弹幕：房间 %s", web_rid)
                    async for raw in ws:
                        if session.stop_requested:
                            break
                        try:
                            msg = json.loads(raw)
                        except (TypeError, ValueError):
                            continue
                        if msg.get("method") != "WebcastChatMessage":
                            continue
                        content = str(msg.get("content") or "").strip()
                        if not content:
                            continue
                        user = msg.get("user") or {}
                        nickname = str(user.get("nickname") or "").strip()
                        t_sec = session.current_video_seconds() if hasattr(session, "current_video_seconds") else 0.0
                        self.db.add_chat_message(recording_id, streamer_id, t_sec, nickname, content, "chat")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("弹幕连接中断（%s），稍后重连：%s", web_rid, e)
            if session.stop_requested:
                break
            await asyncio.sleep(2)

    async def stop(self) -> None:
        proc = self._process
        self._process = None
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except asyncio.TimeoutError:
                proc.kill()
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None
        self._port = None
