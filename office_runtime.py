"""Activate the offline Office libraries shipped with the Windows runtime."""

import hashlib
import importlib
from pathlib import Path
import sys
import sysconfig
import tarfile
import tempfile
import threading

APP_ROOT = Path(__file__).resolve().parent
ARCHIVE_NAME = "office-win-amd64-cp311.tar.xz"
ARCHIVE_SHA256 = "ba93f1900885c0d084997bbafd95b493568d37ef0582695b83b2e1fae7bc1950"
_LOCK = threading.Lock()


class OfficeRuntimeError(RuntimeError):
    """The bundled Office dependencies are unavailable."""


def _unpack(archive, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".unpacking-", dir=destination.parent) as scratch:
        staged = Path(scratch) / "packages"
        staged.mkdir()
        with archive.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != ARCHIVE_SHA256:
                raise OfficeRuntimeError("Office 组件校验失败，请重新安装 Free AI。")
            source.seek(0)
            with tarfile.open(fileobj=source, mode="r:xz") as bundled:
                bundled.extractall(staged, filter="data")
        (staged / ".complete").touch()
        try:
            staged.rename(destination)
        except OSError:
            # A second process may have published the same verified bundle.
            if not (destination / ".complete").is_file():
                raise


def load():
    """Add the bundled dependencies to Python's import path and return their directory."""
    if sys.version_info[:2] != (3, 11) or sysconfig.get_platform() != "win-amd64":
        raise OfficeRuntimeError("请使用随 Free AI 提供的 Windows x64 Python 运行环境。")

    archive = APP_ROOT / "third_party" / "office" / ARCHIVE_NAME
    destination = APP_ROOT / "runtime" / "office" / ARCHIVE_SHA256[:16]
    with _LOCK:
        if not (destination / ".complete").is_file():
            if not archive.is_file():
                raise OfficeRuntimeError("缺少随应用提供的 Office 组件，请重新安装 Free AI。")
            try:
                _unpack(archive, destination)
            except (OSError, tarfile.TarError) as error:
                raise OfficeRuntimeError("无法准备 Office 组件，请检查 Free AI 文件夹权限和安装文件。") from error

        path = str(destination)
        if path not in sys.path:
            sys.path.insert(0, path)
            importlib.invalidate_caches()
        return destination
