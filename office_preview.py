"""On-demand document conversion with the pinned DeepSeek Harness Office sidecar."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sysconfig
import tempfile
import threading
import time
import urllib.request
import zipfile

from acp_transport import ACPCancelled, _WindowsJob
import harness_settings
from paths import ARTIFACTS
from project_agent import _checked_stat, _environment, _workspace


SUPPORTED_SUFFIXES = frozenset({'.doc', '.docx', '.odt', '.xls', '.xlsx', '.ods', '.ppt', '.pptx', '.odp'})
LEGACY_OUTPUTS = {'.doc': '.docx', '.xls': '.xlsx', '.ppt': '.pptx'}
RECALCULATE_OUTPUTS = ('.xlsx', '.ods')
OfficePreviewCancelled = ACPCancelled

# These hashes and the cache identity belong to the Windows x64 0.2.2rc2 wheel
# pinned in harness_settings. The wheel's downloader verifies each Office archive.
_RESOURCE_ID = '1673119a184143432aa0138a31c3bf60fef9515d86e12aa89b9a901b2475ef71'
_EXE_SHA256 = 'a3a56fad32059c85e520d892821e50ce5fe4ebcc88eac2c48839f4207efc8e39'
_MANIFEST_SHA256 = 'c683efdf7ebe13946d58c9139f900f39a9c384f0465371fd33dddb01894ece23'
_NODE = Path('node/bin/node.exe')
_KIT = Path('node_modules/@deepseek-ai/libreoffice-kit')
_CLI = _KIT / 'lib/cli.js'
_ENGINE = _KIT.with_name('libreoffice-kit-win32-x64') / 'bin/dsoffice.exe'
_INSTALL_LOCK = threading.Lock()
_MAX_INPUT = 50 * 1024 * 1024
_MAX_OUTPUT = 100 * 1024 * 1024
_OOXML_CONTENT = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.pptx': 'ppt/presentation.xml'}


def _supported_platform():
    return os.name == 'nt' and sysconfig.get_platform() == 'win-amd64'


def _sidecar():
    return ARTIFACTS / 'harness' / 'resources' / _RESOURCE_ID / 'office'


def _complete(directory):
    try:
        _workspace(directory)
        marker = directory / 'complete'
        for path in (marker, directory / _NODE, directory / _CLI, directory / _ENGINE):
            _workspace(path.parent)
            info = _checked_stat(path)
            if info is None or not stat.S_ISREG(info.st_mode):
                return False
        return marker.stat().st_size == len(_RESOURCE_ID) and marker.read_text(encoding='utf-8') == _RESOURCE_ID
    except (OSError, ValueError):
        return False


def ready():
    """Check local installation state without launching a process or touching the network."""
    return _supported_platform() and _complete(_sidecar())


def _check_cancel(event):
    if event is not None and event.is_set():
        raise OfficePreviewCancelled('已取消 Office 预览操作。')


@contextmanager
def _work_folder(parent, prefix):
    temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=parent)
    try:
        yield Path(temporary.name)
    finally:
        # Windows can briefly lock a working directory while a killed process exits.
        for attempt in range(20):
            try:
                temporary.cleanup()
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)


def _digest(stream, event, output=None, expected_size=None):
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(256 * 1024):
        _check_cancel(event)
        size += len(chunk)
        if expected_size is not None and size > expected_size:
            raise ValueError('Office 下载工具的大小校验失败。')
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    if expected_size is not None and size != expected_size:
        raise ValueError('Office 下载工具的大小校验失败。')
    return digest.hexdigest()


def _verified_runtime(executable, event):
    manifest = executable.parent / 'win-x64/downloads.json'
    try:
        for path, expected in ((executable, _EXE_SHA256), (manifest, _MANIFEST_SHA256)):
            _workspace(path.parent)
            info = _checked_stat(path)
            if info is None or not stat.S_ISREG(info.st_mode):
                return False
            with path.open('rb') as stream:
                if _digest(stream, event) != expected:
                    return False
        return True
    except (OSError, ValueError):
        return False


def _download_runtime(scratch, event):
    archive = scratch / 'runtime.whl'
    request = urllib.request.Request(harness_settings.WHEEL_URL, headers={'User-Agent': 'FreeAI/OfficePreview'})
    try:
        with urllib.request.urlopen(request, timeout=25) as response, archive.open('xb') as output:
            digest = _digest(response, event, output, harness_settings.WHEEL_BYTES)
    except OSError:
        raise ValueError('无法下载 Office 下载工具，请检查网络后重试。') from None
    if digest != harness_settings.WHEEL_SHA256:
        raise ValueError('Office 下载工具的完整性校验失败。')
    payload = scratch / 'runtime'
    payload.mkdir()
    harness_settings.extract_runtime(archive, payload, lambda: _check_cancel(event))
    archive.unlink()
    relative_executable = Path('deepseek_harness_runtime/runtime/deepseek-harness-sdk-runtime-win-x64.exe')
    executable = payload / relative_executable
    if not _verified_runtime(executable, event):
        raise ValueError('Office 下载工具与预览组件版本不匹配。')
    return executable


def _run(arguments, *, scratch, event, timeout, error, download=False):
    _check_cancel(event)
    env = _environment()
    env.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch))
    cwd = scratch
    if download:
        env.update({name: value for name, value in os.environ.items()
                    if name.upper() in {'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY'}})
        env.update(DSH_RESOURCE_CACHE=str(scratch / 'resources'), DSH_HOME=str(scratch / 'home'),
                   DSH_TELEMETRY_MODE='DISABLED', DSH_RUNTIME_DOWNLOAD='office',
                   DSH_RESOURCE_DOWNLOAD_TIMEOUT_MS='90000')
        cwd = harness_settings.launch_directory(scratch)
    job = None
    process = None
    try:
        job = _WindowsJob()
        process = subprocess.Popen(arguments, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW | 0x00000004)
        job.attach(process)
        deadline = time.monotonic() + timeout
        while True:
            _check_cancel(event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError(error + '操作超时。')
            try:
                result = process.wait(timeout=min(0.2, remaining))
                _check_cancel(event)
                if result:
                    raise ValueError(error)
                return
            except subprocess.TimeoutExpired:
                continue
    except OSError:
        raise ValueError(error) from None
    finally:
        if job is not None:
            job.close()
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def install(cancel_event=None):
    """Download the official Office sidecar and atomically publish the completed cache."""
    if not _supported_platform():
        raise ValueError('Office 预览组件目前支持 Windows x64。')
    if not _INSTALL_LOCK.acquire(blocking=False):
        raise ValueError('Office 预览组件正在安装。')
    try:
        _check_cancel(cancel_event)
        target = _sidecar()
        if _complete(target):
            return target
        root = target.parent.parent
        existing = root
        while _checked_stat(existing) is None:
            existing = existing.parent
        _workspace(existing)
        target.parent.mkdir(parents=True, exist_ok=True)
        _workspace(target.parent)
        if _checked_stat(target) is not None:
            raise ValueError(f'预览组件目录不完整，请移走该目录后重试。\n{target}')
        executable = harness_settings.default_executable()
        reuse_runtime = _verified_runtime(executable, cancel_event)
        minimum_space = 500 if reuse_runtime else 700
        if shutil.disk_usage(root).free < minimum_space * 1024 * 1024:
            raise ValueError(f'安装 Office 预览组件需要至少 {minimum_space} MiB 可用空间。')
        with _work_folder(root, 'office-install-') as scratch:
            if not reuse_runtime:
                executable = _download_runtime(scratch, cancel_event)
            _run([str(executable)], scratch=scratch, event=cancel_event, timeout=600,
                 error='Office 预览组件下载失败。请检查网络后重试。', download=True)
            staged = scratch / 'resources' / _RESOURCE_ID / 'office'
            if not _complete(staged):
                raise ValueError('Office 预览组件的下载结果不完整。')
            _run([str(staged / _NODE), str(staged / _CLI), 'capabilities', '--json'], scratch=scratch,
                 event=cancel_event, timeout=20, error='Office 预览组件无法启动。')
            _check_cancel(cancel_event)
            try:
                os.rename(staged, target)
            except FileExistsError:
                if not _complete(target):
                    raise
        return target
    finally:
        _INSTALL_LOCK.release()


def _valid_output(path):
    if not path.is_file() or not 5 < path.stat().st_size <= _MAX_OUTPUT:
        return False
    if path.suffix == '.pdf':
        with path.open('rb') as output:
            return output.read(5) == b'%PDF-'
    try:
        with zipfile.ZipFile(path) as output:
            names = set(output.namelist())
            if path.suffix == '.ods':
                return {'mimetype', 'content.xml'} <= names
            return {'[Content_Types].xml', _OOXML_CONTENT[path.suffix]} <= names
    except zipfile.BadZipFile:
        return False


def convert(source, destination, cancel_event=None):
    """Publish a fresh PDF or upgrade a legacy Office document to OOXML."""
    _check_cancel(cancel_event)
    source, destination = Path(source).absolute(), Path(destination).absolute()
    source_suffix, output_suffix = source.suffix.lower(), destination.suffix.lower()
    if source_suffix not in SUPPORTED_SUFFIXES or output_suffix not in ('.pdf', LEGACY_OUTPUTS.get(source_suffix)):
        raise ValueError('请选择支持的 Office 文档和对应的输出文件格式。')
    return _export('convert', source, destination, cancel_event)


def recalculate(source, destination, cancel_event=None):
    """Refresh formula results in a fresh workbook while preserving formulas."""
    _check_cancel(cancel_event)
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if source.suffix.lower() not in ('.xls', *RECALCULATE_OUTPUTS) or destination.suffix.lower() not in RECALCULATE_OUTPUTS:
        raise ValueError('请选择 Excel 或 ODS 工作簿，结果可保存为 XLSX 或 ODS。')
    return _export('recalculate', source, destination, cancel_event)


def _export(operation, source, destination, cancel_event):
    _workspace(source.parent)
    _workspace(destination.parent)
    info = _checked_stat(source)
    if info is None or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_INPUT:
        raise ValueError('请选择可读取、大小在 50 MiB 以内的 Office 文档。')
    if _checked_stat(destination) is not None:
        raise ValueError('转换文件已存在，请选择另一个名称。')
    sidecar = _sidecar()
    if not _supported_platform() or not _complete(sidecar):
        raise ValueError('请先安装 Office 预览与转换组件。')
    with _work_folder(sidecar.parent.parent, 'office-convert-') as scratch:
        staged = scratch / ('converted' + destination.suffix.lower())
        action = '重新计算该工作簿' if operation == 'recalculate' else '转换该 Office 文档'
        _run([str(sidecar / _NODE), str(sidecar / _CLI), operation, '--input', str(source),
              '--output', str(staged), '--timeout-ms', '90000', '--max-input-bytes', str(_MAX_INPUT),
              '--max-output-bytes', str(_MAX_OUTPUT)], scratch=scratch, event=cancel_event, timeout=110,
             error=f'无法{action}。请检查文件是否损坏、受密码保护或格式不受支持。')
        if not _valid_output(staged):
            raise ValueError('Office 转换未生成有效的文件。')
        # Stage on the same filesystem as the destination. Windows rename makes
        # the output visible atomically and refuses a competing destination file.
        with _work_folder(destination.parent, '.free-ai-office-') as publish:
            candidate = publish / staged.name
            shutil.copyfile(staged, candidate)
            _check_cancel(cancel_event)
            try:
                os.rename(candidate, destination)
            except FileExistsError:
                raise ValueError('转换文件已存在，请选择另一个名称。') from None
    return destination


def convert_to_pdf(source, destination, cancel_event=None):
    """Convert one of the supported document formats to PDF."""
    if Path(destination).suffix.lower() != '.pdf':
        raise ValueError('请选择 PDF 保存位置。')
    return convert(source, destination, cancel_event)
