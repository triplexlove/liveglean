"""在 macOS 访达（Finder）中定位文件或打开文件夹。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def reveal_path(path: Path | str, select: bool = False) -> None:
    """在访达中打开文件夹；select=True 时定位并选中目标文件/文件夹。"""
    if sys.platform != "darwin":
        raise RuntimeError("当前系统不支持在访达中打开")
    target = str(Path(path).expanduser())
    cmd = ["open", "-R", target] if select else ["open", target]
    try:
        subprocess.run(
            cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=10
        )
    except FileNotFoundError as e:
        raise RuntimeError("找不到系统 open 命令") from e
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or b"").decode("utf-8", "replace").strip() or "系统 open 命令执行失败"
        raise RuntimeError(detail[:200]) from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("打开访达超时") from e
