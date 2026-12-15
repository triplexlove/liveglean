"""入口。

  python -m app                                启动本地服务（默认 http://127.0.0.1:8765）
  python -m app --open                         启动并自动打开浏览器
  python -m app --port 9000                    换一个端口
  python -m app check <链接或抖音号>             查询开播状态
  python -m app record <链接或抖音号> --seconds 60   不走界面，直接录一段
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .settings import app_home, find_ffmpeg
from .util import fmt_bytes, fmt_duration

DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 8765


def setup_logging() -> None:
    log_dir = app_home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    file_handler = RotatingFileHandler(log_dir / "app.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    root.addHandler(file_handler)
    root.addHandler(console)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def port_free(host: str, port: int) -> bool:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


# ---------- 命令行子功能 ----------


async def cli_check(url: str) -> int:
    from .douyin.client import DouyinClient
    from .douyin.resolve import resolve_target
    from .douyin.room import fetch_room

    client = DouyinClient()
    try:
        target = await resolve_target(client, url)
        print(f"主播：{target.nickname}   抖音号：{target.unique_id or '—'}   直播间：{target.live_url}")
        room = await fetch_room(client, target.web_rid)
        if room.is_live:
            print(f"状态：直播中   标题《{room.title}》   房间 {room.room_id}   观众 {room.user_count}")
        elif room.status == 4:
            print("状态：未开播")
        else:
            print(f"状态：未知（status={room.status}）")
        return 0
    except Exception as e:
        print(f"查询失败：{e}", file=sys.stderr)
        return 1
    finally:
        await client.aclose()


async def cli_record(url: str, seconds: int) -> int:
    from .douyin.resolve import resolve_target
    from .douyin.room import fetch_room
    from .runtime import Runtime

    rt = Runtime()
    try:
        target = await resolve_target(rt.client, url)
        room = await fetch_room(rt.client, target.web_rid)
        if not room.is_recordable:
            print("当前没有开播，没什么可录的")
            return 2
        print(f"开始录制：{target.nickname} 《{room.title}》" + (f"，录 {seconds} 秒" if seconds else "，录到下播"))
        session = await rt.recorders.start({"id": None, "web_rid": target.web_rid, "nickname": target.nickname}, room)
        try:
            await asyncio.wait_for(asyncio.shield(session.task), timeout=seconds or None)
        except asyncio.TimeoutError:
            await session.stop()
        rec = rt.db.get_recording(session.id)
        if rec and rec.get("file_path"):
            print(f"已保存：{rec['file_path']}")
            print(f"时长 {fmt_duration(rec['duration_sec'])}，大小 {fmt_bytes(rec['size_bytes'])}，状态 {rec['status']}")
            if rec.get("error"):
                print(f"备注：{rec['error']}")
            return 0 if rec["status"] in ("completed", "stopped") else 1
        print(f"没有录到内容：{rec.get('error') if rec else '未知错误'}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"录制失败：{e}", file=sys.stderr)
        return 1
    finally:
        await rt.shutdown()


def serve(host: str, port: int, open_browser: bool) -> int:
    import uvicorn

    from .api import create_app
    from .runtime import Runtime

    if not Path(find_ffmpeg("")).exists():
        print("找不到 ffmpeg，请先安装：brew install ffmpeg", file=sys.stderr)
        return 1
    if not port_free(host, port):
        print(f"{host}:{port} 已被占用。如果服务已经在运行，直接打开 http://{host}:{port} 即可；"
              f"换端口用 --port。", file=sys.stderr)
        return 1
    url = f"http://{host}:{port}"
    print(f"界面地址：{url}    （按 Ctrl+C 停止）")
    if open_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(Runtime()), host=host, port=port, log_config=None, log_level="info", access_log=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="douyin-recorder", description="本地定时录制抖音直播")
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口，默认 {DEFAULT_PORT}")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="启动本地服务（默认）")
    check = sub.add_parser("check", help="查询开播状态")
    check.add_argument("url", help="分享链接、直播间链接、抖音号或 sec_uid")
    record = sub.add_parser("record", help="直接录一段，不走界面")
    record.add_argument("url", help="分享链接、直播间链接、抖音号或 sec_uid")
    record.add_argument("--seconds", type=int, default=0, help="录多少秒，0 表示录到下播")
    args = parser.parse_args(argv)

    setup_logging()
    if args.command == "check":
        return asyncio.run(cli_check(args.url))
    if args.command == "record":
        return asyncio.run(cli_record(args.url, args.seconds))
    return serve(args.host, args.port, args.open)


if __name__ == "__main__":
    sys.exit(main())
