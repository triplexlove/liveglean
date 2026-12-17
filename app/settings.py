"""应用设置：持久化在 SQLite 里，带类型校验。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .db import Database

PROJECT_ROOT = Path(__file__).resolve().parent.parent

LEGACY_UPDATE_MANIFEST_URL = "https://raw.githubusercontent.com/triplexlove/liveglean/main/update/latest.json"
DEFAULT_UPDATE_MANIFEST_URL = "https://gh-proxy.com/" + LEGACY_UPDATE_MANIFEST_URL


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
    "video_quality": "standard",  # original（原画不转码）| standard（H.264 720p）| compact（H.265 720p）
    "keep_original": False,  # 转封装后是否保留原始 ts 分片
    "poll_interval_sec": 300,  # 基础检测间隔（秒）；常见开播时段会自动加快到 2 分钟
    "poll_interval_migrated": False,  # 内部标记：已把旧版默认 60 秒迁移到 300 秒
    "stall_timeout_sec": 45,  # 多久没有新数据判定为卡死并重连
    "min_free_gb": 2,  # 磁盘剩余低于这个值就不再开始新录制
    "proxy_mode": "direct",  # direct（直连）| system（跟随环境变量）| custom
    "proxy_url": "",  # proxy_mode = custom 时使用，例如 http://127.0.0.1:7897
    "notify": True,  # 开播 / 录制结束时发 macOS 通知
    "ffmpeg_path": "",  # 留空 → 自动查找
    "update_manifest_url": DEFAULT_UPDATE_MANIFEST_URL,  # 更新检查地址（默认走 gh-proxy 镜像，失败自动回退）
    "retention_enabled": True,  # 默认开启：自动清理到期视频文件释放磁盘（保留笔记/转写文字）
    "retention_days": 30,  # 保留最近 N 天的视频文件
    "retention_last_at": "",  # 内部记录：上次清理时间
    "retention_last_freed_bytes": 0,  # 内部记录：上次释放字节数
    "retention_last_cleaned_count": 0,  # 内部记录：上次清理条数
    # AI 学习笔记
    "ai_enabled": True,
    "ai_auto_analyze": False,  # 默认关闭：录制结束后不自动分析，需要时手动点「AI 笔记」
    "ai_chat_capture": True,  # 录制时采集直播弹幕
    "ai_base_url": "",  # OpenAI 兼容接口，例如 http://127.0.0.1:8000/v1 或云端
    "ai_model": "",  # 例如 opencode-go/deepseek-v4.1-flash
    "ai_api_key": "",  # 本地服务可随便填；云端填真实 Key
    "ai_transcribe_engine": "apple",  # apple（系统离线语音，macOS 26+）
}

_FORMATS = ("mp4", "ts", "flv")
_QUALITIES = ("original", "standard", "compact")
_PROXY_MODES = ("direct", "system", "custom")
_TRANSCRIBE_ENGINES = ("apple",)
_BOOL_KEYS = ("keep_original", "notify", "ai_enabled", "ai_auto_analyze", "ai_chat_capture", "retention_enabled")
_INT_KEYS = ("poll_interval_sec", "stall_timeout_sec", "min_free_gb")


def find_ffmpeg(explicit: str = "") -> str:
    if explicit:
        return str(Path(explicit).expanduser())
    env_path = os.environ.get("DOUYIN_RECORDER_FFMPEG", "").strip()
    if env_path and Path(env_path).expanduser().exists():
        return str(Path(env_path).expanduser())
    return shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def _existing_path(candidates: list[str | None]) -> str:
    for raw in candidates:
        if not raw:
            continue
        path = Path(raw).expanduser()
        if path.exists():
            return str(path)
    return ""


def find_speech_helper() -> str:
    """Apple 语音转写助手：打包 App 里在 Resources/，开发时在 bin/。"""
    return _existing_path([
        os.environ.get("DOUYIN_SPEECH_HELPER"),
        str(PROJECT_ROOT / "bin" / "speech_transcribe"),
        str(PROJECT_ROOT.parent / "speech_transcribe"),
    ])


def find_live_binary() -> str:
    """MIT 的 douyinLive 弹幕采集服务。"""
    return _existing_path([
        os.environ.get("DOUYIN_LIVE_BINARY"),
        str(PROJECT_ROOT / "bin" / "douyinLive"),
        str(PROJECT_ROOT.parent / "douyinLive"),
    ])


class Settings:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._data = {**DEFAULT_SETTINGS, **db.get_settings()}
        # 旧版本保存过的 GitHub 直连默认地址自动迁移到默认镜像，避免继续超时
        if self._data.get("update_manifest_url") == LEGACY_UPDATE_MANIFEST_URL:
            self._data["update_manifest_url"] = DEFAULT_UPDATE_MANIFEST_URL
        # 旧版默认 60 秒轮询太频繁，一次性迁移到新的智能检测基础间隔（300 秒）；用户之后仍可手动修改
        if not self._data.get("poll_interval_migrated"):
            migrated_interval = self._data.get("poll_interval_sec")
            if migrated_interval == 60:
                migrated_interval = DEFAULT_SETTINGS["poll_interval_sec"]
            self._data["poll_interval_sec"] = migrated_interval
            self._data["poll_interval_migrated"] = True
            self._db.save_settings({
                "poll_interval_sec": self._data["poll_interval_sec"],
                "poll_interval_migrated": True,
            })

    def all(self) -> dict:
        return dict(self._data)

    def set_internal(self, changes: dict) -> None:
        """只更新内部维护的状态字段（如清理记录），不经过表单校验。"""
        allowed = {"retention_last_at", "retention_last_freed_bytes", "retention_last_cleaned_count"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"未知的内部设置项：{sorted(unknown)}")
        self._data = {**self._data, **changes}
        self._db.save_settings(self._data)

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
            elif key == "retention_days":
                merged[key] = self._int(value, key, lo=1, hi=3650)
            elif key == "retention_last_at":
                merged[key] = str(value or "").strip()
            elif key in ("retention_last_freed_bytes", "retention_last_cleaned_count"):
                merged[key] = self._int(value, key, lo=0, hi=10**15)
            elif key in _BOOL_KEYS:
                merged[key] = self._bool(value)
            elif key == "poll_interval_migrated":
                merged[key] = bool(value)
            elif key == "record_format":
                if value not in _FORMATS:
                    raise ValueError("保存格式只能是 mp4、ts 或 flv")
                merged[key] = value
            elif key == "video_quality":
                if value not in _QUALITIES:
                    raise ValueError("录制画质只能是原画、标准或省空间")
                merged[key] = value
            elif key == "proxy_mode":
                if value not in _PROXY_MODES:
                    raise ValueError("代理模式只能是 direct、system 或 custom")
                merged[key] = value
            elif key == "ai_transcribe_engine":
                if value not in _TRANSCRIBE_ENGINES:
                    raise ValueError("转写引擎目前只支持 apple")
                merged[key] = value
            elif key == "ai_base_url":
                url = str(value or "").strip().rstrip("/")
                if url and not url.startswith(("http://", "https://")):
                    raise ValueError("AI 接口地址需要以 http:// 或 https:// 开头")
                merged[key] = url
            elif key == "update_manifest_url":
                url = str(value or "").strip()
                if url and not url.startswith(("http://", "https://")):
                    raise ValueError("更新检查地址需要以 http:// 或 https:// 开头")
                merged[key] = url
            else:
                merged[key] = str(value or "").strip()
        if merged["proxy_mode"] == "custom" and not merged["proxy_url"]:
            raise ValueError("自定义代理需要填写代理地址")
        if merged["proxy_mode"] != "custom":
            merged["proxy_url"] = ""
        if merged["video_quality"] != "original" and merged["record_format"] == "flv":
            raise ValueError("FLV 格式不支持压缩画质，请把保存格式改成 MP4 或 TS")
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
