"""环境检测与自动修复：检查录制组件、目录、权限、AI 配置和遗留临时文件。"""
from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .db import Database
from .settings import Settings, app_home, default_output_dir, find_live_binary, find_speech_helper


def _fmt_bytes(n: int | float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _fmt_gb(n: int | float) -> str:
    return f"{(float(n or 0) / 2**30):.1f} GB"


def _output_path(settings: Settings) -> Path:
    raw = str(settings.get("output_dir") or "").strip()
    return Path(raw).expanduser() if raw else default_output_dir()


def _check(check_id: str, label: str, status: str, detail: str, *, fixable: bool = False, hint: str = "") -> dict:
    return {
        "id": check_id,
        "label": label,
        "status": status,  # ok | warning | error
        "detail": detail,
        "fixable": bool(fixable),
        "hint": hint,
    }


def _stale_temp_dirs() -> list[Path]:
    """上次分析遗留的临时音频目录（超过 6 小时未修改，避免动正在运行的任务）。"""
    root = app_home() / "tmp"
    if not root.exists():
        return []
    cutoff = time.time() - 6 * 3600
    out: list[Path] = []
    try:
        for child in root.glob("ai-*"):
            try:
                if child.is_dir() and child.stat().st_mtime < cutoff:
                    out.append(child)
            except OSError:
                continue
    except OSError:
        return []
    return out


def _check_app_location() -> dict:
    exe = str(Path(sys.executable).resolve())
    if exe.startswith("/Volumes/"):
        return _check(
            "app_location", "应用运行位置", "error",
            "正在从 DMG 或外置磁盘运行；弹出磁盘后后台录制会中断。",
            hint="把「拾播」拖进「应用程序」文件夹，再从「应用程序」里重新打开。",
        )
    if ".app/Contents/" in exe:
        return _check("app_location", "应用运行位置", "ok", "已安装并从「应用程序」位置运行。")
    return _check("app_location", "应用运行位置", "ok", "开发环境（项目目录）。")


def _check_database(db: Database) -> dict:
    try:
        conn = sqlite3.connect(db.path, timeout=5)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
        if not result or str(result[0]).lower() != "ok":
            return _check("database", "本地数据库", "error", f"数据库完整性检查异常：{result[0] if result else '无返回'}",
                          hint="先不要删除数据；把日志和数据目录发给维护者排查。")
        return _check("database", "本地数据库", "ok", f"可读写，记录和设置都保存在本机。")
    except Exception as e:
        return _check("database", "本地数据库", "error", f"数据库无法打开：{e}",
                      hint="检查磁盘空间和数据目录权限；先不要删除 data 目录。")


def _check_output_dir(settings: Settings) -> dict:
    path = _output_path(settings)
    if not path.exists():
        return _check("output_dir", "录像保存目录", "error", f"目录不存在：{path}", fixable=True,
                      hint="点「一键修复」会自动创建保存目录。")
    if not path.is_dir():
        return _check("output_dir", "录像保存目录", "error", f"这个路径不是文件夹：{path}", hint="到设置里换一个保存目录。")
    if not os.access(path, os.W_OK):
        return _check("output_dir", "录像保存目录", "error", f"目录没有写入权限：{path}", fixable=True,
                      hint="点「一键修复」会尝试恢复当前用户的写权限。")
    try:
        usage = shutil.disk_usage(path)
    except OSError as e:
        return _check("output_dir", "录像保存目录", "warning", f"无法读取磁盘空间：{e}")
    free_gb = usage.free / 2**30
    min_gb = float(settings.get("min_free_gb") or 0)
    if free_gb < min_gb:
        return _check(
            "output_dir", "录像保存目录", "warning",
            f"目录可用，但磁盘只剩 {free_gb:.1f} GB，低于最低要求 {min_gb:.1f} GB；暂时不会开始新录制。",
            hint="打开「存储与清理」查看占用，清理旧视频或换一个空间更大的保存目录。",
        )
    return _check("output_dir", "录像保存目录", "ok", f"目录可写，磁盘剩余 {free_gb:.1f} GB（最低要求 {min_gb:.1f} GB）。")


def _check_ffmpeg(settings: Settings) -> dict:
    path = Path(settings.ffmpeg)
    if not path.exists():
        return _check("ffmpeg", "录像组件 ffmpeg", "error", "找不到 ffmpeg，无法录制。",
                      hint="请重新安装完整的「拾播」App；开发环境可执行 brew install ffmpeg。")
    if not os.access(path, os.X_OK):
        return _check("ffmpeg", "录像组件 ffmpeg", "error", "ffmpeg 存在但没有执行权限。", fixable=True,
                      hint="点「一键修复」会恢复执行权限。")
    try:
        proc = subprocess.run([str(path), "-version"], capture_output=True, text=True, timeout=5)
    except Exception as e:
        return _check("ffmpeg", "录像组件 ffmpeg", "error", f"ffmpeg 无法运行：{e}", hint="请重新安装完整的 App。")
    first = ((proc.stdout or proc.stderr or "").strip().splitlines() or [""])[0][:120]
    if proc.returncode != 0:
        return _check("ffmpeg", "录像组件 ffmpeg", "error", f"ffmpeg 运行失败（退出码 {proc.returncode}）。",
                      hint="请重新安装完整的 App。")
    return _check("ffmpeg", "录像组件 ffmpeg", "ok", f"可用（{first}）。")


def _check_speech_helper() -> dict:
    helper = find_speech_helper()
    if not helper:
        return _check("speech_helper", "Apple 语音转写组件", "error", "找不到 Apple 语音转写助手，无法生成 AI 笔记。",
                      hint="请重新安装完整的 App（需要 macOS 26 或更新）。")
    if not os.access(helper, os.X_OK):
        return _check("speech_helper", "Apple 语音转写组件", "error", "语音转写助手存在但没有执行权限。", fixable=True,
                      hint="点「一键修复」会恢复执行权限。")
    version = platform.mac_ver()[0] or ""
    try:
        major = int(version.split(".")[0]) if version else 0
    except ValueError:
        major = 0
    if not version:
        return _check("speech_helper", "Apple 语音转写组件", "warning", "无法确认当前 macOS 版本；AI 转写需要 macOS 26 或更新。")
    if major < 26:
        return _check("speech_helper", "Apple 语音转写组件", "error",
                      f"当前系统是 macOS {version}，Apple 离线语音转写需要 macOS 26 或更新。",
                      hint="升级系统后可用；不升级仍可以正常录制和回看。")
    return _check("speech_helper", "Apple 语音转写组件", "ok", "可用（Apple 系统离线语音，macOS 26+）。")


def _check_live_binary() -> dict:
    binary = find_live_binary()
    if not binary:
        return _check("live_binary", "直播弹幕采集组件", "warning", "找不到弹幕采集组件；直播弹幕无法采集，但不影响录制和转写。",
                      hint="请重新安装完整的 App。")
    if not os.access(binary, os.X_OK):
        return _check("live_binary", "直播弹幕采集组件", "warning", "弹幕采集组件存在但没有执行权限。", fixable=True,
                      hint="点「一键修复」会恢复执行权限。")
    return _check("live_binary", "直播弹幕采集组件", "ok", "可用（录制时免登录采集直播弹幕）。")


def _check_ai_config(settings: Settings) -> dict:
    if not settings.get("ai_enabled"):
        return _check("ai_config", "AI 学习笔记配置", "ok", "AI 学习笔记已关闭；录制和回看不受影响。")
    base = str(settings.get("ai_base_url") or "").strip()
    model = str(settings.get("ai_model") or "").strip()
    if not base or not model:
        return _check(
            "ai_config", "AI 学习笔记配置", "warning",
            "AI 接口还没配置完整；录制不受影响，但暂时不能生成 AI 笔记。",
            hint="打开「设置 → AI 学习笔记」，点「DeepSeek 预设」或「GLM Coding Plan 预设」，填写 API Key，点「获取模型」选择模型并「测试连接」。",
        )
    return _check("ai_config", "AI 学习笔记配置", "ok", f"已配置：{model}（{base}）。")


def _check_temp_files() -> dict:
    stale = _stale_temp_dirs()
    if not stale:
        return _check("temp_files", "临时文件", "ok", "没有上次分析遗留的临时音频文件。")
    total = 0
    for d in stale:
        try:
            total += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        except OSError:
            pass
    return _check(
        "temp_files", "临时文件", "warning",
        f"发现 {len(stale)} 个上次分析遗留的临时音频目录（约 {_fmt_bytes(total)}）。",
        fixable=True,
        hint="点「一键修复」可以清理，不会删除已生成的 AI 笔记和转写。",
    )


def environment_info(settings: Settings, port: int | None = None) -> dict:
    mac = platform.mac_ver()[0]
    return {
        "version": __version__,
        "platform": f"macOS {mac}" if mac else platform.platform(),
        "python": platform.python_version(),
        "port": port,
        "data_dir": str(app_home()),
        "output_dir": str(_output_path(settings)),
        "log_dir": str(app_home() / "logs"),
    }


def run_diagnostics(db: Database, settings: Settings, port: int | None = None) -> dict:
    checks = [
        _check_app_location(),
        _check("service", "后台服务", "ok", f"运行中 · 版本 {__version__}" + (f" · 端口 {port}" if port else "") + "。"),
        _check_database(db),
        _check_output_dir(settings),
        _check_ffmpeg(settings),
        _check_speech_helper(),
        _check_live_binary(),
        _check_ai_config(settings),
        _check_temp_files(),
    ]
    errors = sum(1 for c in checks if c["status"] == "error")
    warnings = sum(1 for c in checks if c["status"] == "warning")
    return {
        "healthy": errors == 0 and warnings == 0,
        "errors": errors,
        "warnings": warnings,
        "fixable": sum(1 for c in checks if c["fixable"]),
        "checks": checks,
        "environment": environment_info(settings, port),
    }


def _make_executable(path: Path) -> bool:
    try:
        mode = path.stat().st_mode
        os.chmod(path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return True
    except OSError:
        return False


def repair_environment(db: Database, settings: Settings) -> dict:
    """只做安全的自动修复：建目录、恢复执行/写入权限、清理过期临时音频目录。"""
    actions: list[str] = []
    errors: list[str] = []
    home = app_home()
    for label, folder in (("数据目录", home), ("日志目录", home / "logs")):
        try:
            if not folder.exists():
                folder.mkdir(parents=True, exist_ok=True)
                actions.append(f"已创建{label}")
        except OSError as e:
            errors.append(f"{label}创建失败：{e}")
    out = _output_path(settings)
    try:
        if not out.exists():
            out.mkdir(parents=True, exist_ok=True)
            actions.append("已创建录像保存目录")
        elif out.is_dir() and not os.access(out, os.W_OK):
            os.chmod(out, out.stat().st_mode | stat.S_IWUSR)
            actions.append("已恢复保存目录写入权限")
    except OSError as e:
        errors.append(f"保存目录修复失败：{e}")
    for label, raw in (("ffmpeg", settings.ffmpeg), ("语音转写助手", find_speech_helper()), ("弹幕采集组件", find_live_binary())):
        if not raw:
            continue
        path = Path(raw)
        if path.exists() and not os.access(path, os.X_OK):
            if _make_executable(path):
                actions.append(f"已恢复{label}执行权限")
            else:
                errors.append(f"{label}执行权限修复失败")
    stale = _stale_temp_dirs()
    removed = 0
    freed = 0
    for d in stale:
        try:
            freed += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        except OSError:
            pass
        try:
            shutil.rmtree(d)
            removed += 1
        except OSError:
            continue
    if removed:
        actions.append(f"已清理 {removed} 个遗留临时目录（释放 {_fmt_bytes(freed)}）")
    return {"actions": actions, "errors": errors}
