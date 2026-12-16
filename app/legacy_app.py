"""检测更名前安装的旧版 App（直播录制.app），支持一键移到废纸篓且不改动任何用户数据。"""
from __future__ import annotations

import plistlib
import shutil
import sys
from pathlib import Path

LEGACY_APP_NAMES = ("直播录制.app",)
LEGACY_BUNDLE_ID = "com.douyinrecorder.app"


def current_app_bundle() -> Path | None:
    """从当前后端所在路径反推出正在运行的 .app（开发环境返回 None）。"""
    candidates: list[Path] = []
    for raw in (sys.executable, sys.argv[0] if sys.argv else ""):
        if not raw:
            continue
        try:
            candidates.append(Path(raw).resolve())
        except OSError:
            continue
    for start in candidates:
        for parent in start.parents:
            if parent.name.endswith(".app"):
                return parent
    return None


def candidate_roots() -> list[Path]:
    """旧版 App 可能所在的目录：系统应用程序、用户应用程序，以及当前新版 App 所在目录。"""
    roots: list[Path] = []
    raw_roots = [Path("/Applications"), Path.home() / "Applications"]
    current = current_app_bundle()
    if current is not None:
        raw_roots.append(current.parent)
    for raw in raw_roots:
        try:
            resolved = raw.expanduser().resolve()
        except OSError:
            continue
        if resolved.is_dir() and resolved not in roots:
            roots.append(resolved)
    return roots


def _validate_legacy_app(path: Path, *, allowed_parent: Path | None = None) -> dict | None:
    """严格校验：必须是已知旧名字的 .app、不是符号链接、bundle ID 一致、且不是当前 App。"""
    try:
        path = Path(path)
        if path.name not in LEGACY_APP_NAMES or path.is_symlink() or not path.is_dir():
            return None
        if allowed_parent is not None:
            if path.parent.resolve() != Path(allowed_parent).resolve():
                return None
        current = current_app_bundle()
        if current is not None and path.resolve() == current.resolve():
            return None
        plist_file = path / "Contents" / "Info.plist"
        if plist_file.is_symlink() or not plist_file.is_file():
            return None
        with plist_file.open("rb") as fh:
            info = plistlib.load(fh)
        if not isinstance(info, dict) or info.get("CFBundleIdentifier") != LEGACY_BUNDLE_ID:
            return None
        return {
            "path": str(path),
            "name": path.name,
            "version": str(info.get("CFBundleShortVersionString") or ""),
            "bundle_id": LEGACY_BUNDLE_ID,
        }
    except (OSError, ValueError, TypeError, plistlib.InvalidFileException):
        return None


def find_legacy_apps(roots: list[Path | str] | None = None) -> list[dict]:
    """列出所有符合校验条件的旧版 App；传入 roots 时只检查这些目录（便于测试）。"""
    if roots is None:
        root_list = candidate_roots()
    else:
        root_list = []
        for raw in roots:
            try:
                root_list.append(Path(raw).expanduser().resolve())
            except OSError:
                continue
    found: list[dict] = []
    seen: set[str] = set()
    for root in root_list:
        for name in LEGACY_APP_NAMES:
            candidate = root / name
            key = str(candidate)
            if key in seen:
                continue
            info = _validate_legacy_app(candidate, allowed_parent=root)
            if info is not None:
                seen.add(key)
                found.append(info)
    return sorted(found, key=lambda item: item["path"])


def _unique_trash_path(trash: Path, filename: str) -> Path:
    target = trash / filename
    if not target.exists():
        return target
    name = Path(filename)
    for i in range(2, 1000):
        candidate = trash / f"{name.stem} ({i}){name.suffix}"
        if not candidate.exists():
            return candidate
    raise OSError("废纸篓里同名文件过多，请先清空废纸篓再试")


def _friendly_remove_error(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "没有权限移动这个旧版 App，请在访达里手动把它拖到废纸篓"
    return f"移动旧版 App 失败：{exc}"


def remove_legacy_apps(roots: list[Path | str] | None = None, trash_dir: Path | str | None = None) -> dict:
    """把检测到的旧版 App 移到废纸篓。只移动 .app 本身，不碰数据目录、录像和设置。"""
    apps = find_legacy_apps(roots)
    if not apps:
        return {"removed": [], "errors": [], "remaining": []}
    trash = Path(trash_dir).expanduser() if trash_dir is not None else Path.home() / ".Trash"
    try:
        trash.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        msg = f"无法访问废纸篓：{e}"
        return {"removed": [], "errors": [{"path": a["path"], "message": msg} for a in apps], "remaining": apps}

    removed: list[dict] = []
    errors: list[dict] = []
    for app in apps:
        src = Path(app["path"])
        # 删除前再次严格校验，避免路径被替换或误删其他 App
        checked = _validate_legacy_app(src, allowed_parent=src.parent)
        if checked is None:
            errors.append({"path": str(src), "message": "旧版 App 状态已变化，未执行移除"})
            continue
        try:
            dest = _unique_trash_path(trash, src.name)
            shutil.move(str(src), str(dest))
            removed.append({**checked, "trash_path": str(dest)})
        except OSError as e:
            errors.append({"path": str(src), "message": _friendly_remove_error(e)})
    return {"removed": removed, "errors": errors, "remaining": find_legacy_apps(roots)}
