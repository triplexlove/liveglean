"""应用设置：持久化在 SQLite 里，带类型校验。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .db import Database

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def app_home() -> Path:
    """运行数据目录：默认是项目目录；打包后的 App 用 DOUYIN_RECORDER_HOME 指到用户的应用数据目录。"""
    raw = os.environ.get("DOUYIN_RECORDER_HOME", "").strip()
    return Path(raw).expanduser() if raw else PROJECT_ROOT


def default_output_dir() -> Path:
    """录像保存目录的默认值（设置里没填时使用）。"""
    raw = os.environ.get("DOUYIN_RECORDER_RECORDINGS", "").strip()
    return Path(raw).expanduser() if raw else PROJECT_ROOT / "recordings"

DEFAULT_SETTINGS: dict = {
    "output_dir": "",  # 留空 → 项目目录下的 recordings
    "record_format": "mp4",  # mp4（录完转封装）| ts（原始分片）| flv
    "keep_original": False,  # 转封装后是否保留原始 ts 分片
    "poll_interval_sec": 60,  # 时段内检查开播状态的间隔
    "stall_timeout_sec": 45,  # 多久没有新数据判定为卡死并重连
    "min_free_gb": 2,  # 磁盘剩余低于这个值就不再开始新录制
    "proxy_mode": "direct",  # direct（直连）| system（跟随环境变量）| custom
    "proxy_url": "",  # proxy_mode = custom 时使用，例如 http://127.0.0.1:7897
    "notify": True,  # 开播 / 录制结束时发 macOS 通知
    "ffmpeg_path": "",  # 留空 → 自动查找
}

_FORMATS = ("mp4", "ts", "flv")
_PROXY_MODES = ("direct", "system", "custom")
_INT_KEYS = ("poll_interval_sec", "stall_timeout_sec", "min_free_gb")


def find_ffmpeg(explicit: str = "") -> str:
    if explicit:
        return str(Path(explicit).expanduser())
    env_path = os.environ.get("DOUYIN_RECORDER_FFMPEG", "").strip()
    if env_path and Path(env_path).expanduser().exists():
        return str(Path(env_path).expanduser())
    return shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


class Settings:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._data = {**DEFAULT_SETTINGS, **db.get_settings()}

    def all(self) -> dict:
        return dict(self._data)

    def get(self, key: str):
        return self._data[key]

    @property
    def ffmpeg(self) -> str:
        return find_ffmpeg(self._data["ffmpeg_path"])

    def output_dir(self) -> Path:
        raw = str(self._data["output_dir"] or "").strip()
        path = Path(raw).expanduser() if raw else default_output_dir()
        path.mkdir(parents=True, exist_ok=True)
        return path

    def update(self, changes: dict) -> dict:
        """校验并保存；任何一项不合法都整体不生效，抛 ValueError。"""
        merged = {**self._data}
        for key, value in changes.items():
            if key not in DEFAULT_SETTINGS:
                raise ValueError(f"未知的设置项：{key}")
            if key in ("poll_interval_sec", "stall_timeout_sec"):
                merged[key] = self._int(value, key, lo=10, hi=3600)
            elif key == "min_free_gb":
                merged[key] = self._int(value, key, lo=0, hi=1000)
            elif key in ("keep_original", "notify"):
                merged[key] = self._bool(value)
            elif key == "record_format":
                if value not in _FORMATS:
                    raise ValueError("保存格式只能是 mp4、ts 或 flv")
                merged[key] = value
            elif key == "proxy_mode":
                if value not in _PROXY_MODES:
                    raise ValueError("代理模式只能是 direct、system 或 custom")
                merged[key] = value
            else:
                merged[key] = str(value or "").strip()
        if merged["proxy_mode"] == "custom" and not merged["proxy_url"]:
            raise ValueError("自定义代理需要填写代理地址")
        if merged["proxy_mode"] != "custom":
            merged["proxy_url"] = ""
        if merged["output_dir"]:
            path = Path(merged["output_dir"]).expanduser()
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise ValueError(f"保存目录不可用：{e}") from e
        self._data = merged
        self._db.save_settings(merged)
        return self.all()

    @staticmethod
    def _int(value, key: str, lo: int, hi: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} 需要是整数") from None
        if not lo <= number <= hi:
            raise ValueError(f"{key} 需要在 {lo} 到 {hi} 之间")
        return number

    @staticmethod
    def _bool(value) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            if value.lower() in ("true", "1", "yes", "on", "是"):
                return True
            if value.lower() in ("false", "0", "no", "off", "否", ""):
                return False
        if isinstance(value, int):
            return bool(value)
        raise ValueError("需要是布尔值")
