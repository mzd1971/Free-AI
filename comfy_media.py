"""Submit explicitly selected media workflows to a local ComfyUI server."""

from copy import deepcopy
import http.client
import ipaddress
import json
from pathlib import Path
import re
import tempfile
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from remote_api import _NoRedirect


DEFAULT_ADDRESS = 'http://127.0.0.1:8188'
_GRAPH_LIMIT = 2 * 1024 * 1024
_MEDIA_LIMIT = 512 * 1024 * 1024
_MEDIA_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.mp4', '.webm', '.mov'}
_IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp'}
_PROMPT_ID = re.compile(r'[a-zA-Z0-9_-]{1,128}')
_NODE_ID = re.compile(r'[0-9]+(?::[0-9]+)*')


class MediaError(ValueError):
    """An error suitable for the media panel."""


def local_address(address):
    try:
        parts = urlsplit(address.strip())
        host, port = parts.hostname, parts.port
        if (parts.scheme != 'http' or parts.path not in ('', '/') or parts.query or parts.fragment
                or parts.username is not None or parts.password is not None or port == 0):
            raise ValueError
        if host == 'localhost':
            host = '127.0.0.1'
        ip = ipaddress.ip_address(host)
        if not ip.is_loopback:
            raise ValueError
    except (AttributeError, TypeError, ValueError):
        raise MediaError('请填写本机 ComfyUI 地址，例如 http://127.0.0.1:8188。') from None
    authority = f'[{ip}]' if ip.version == 6 else str(ip)
    return f'http://{authority}:{port if port is not None else 8188}'


def read_workflow(path):
    with Path(path).open('rb') as handle:
        raw = handle.read(_GRAPH_LIMIT + 1)
    if len(raw) > _GRAPH_LIMIT:
        raise MediaError('工作流超过 2 MiB。')
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise MediaError('无法读取工作流 JSON。') from None
    graph = data.get('prompt', data) if isinstance(data, dict) else None
    if not isinstance(graph, dict) or not 1 <= len(graph) <= 1500 or not all(
            _NODE_ID.fullmatch(key) and isinstance(node, dict) and isinstance(node.get('class_type'), str)
            and isinstance(node.get('inputs'), dict) for key, node in graph.items()):
        raise MediaError('请选择 ComfyUI 导出的 API 格式 JSON。')
    return graph


def workflow_fields(graph):
    text_fields, image_fields = {}, {}
    for key, node in graph.items():
        metadata = node.get('_meta')
        title = metadata.get('title', node['class_type']) if isinstance(metadata, dict) else node['class_type']
        title = ' '.join(str(title).split())[:50] or node['class_type']
        for field in ('prompt', 'text', 'positive', 'positive_prompt', 'text_g', 'text_l'):
            if isinstance(node['inputs'].get(field), str):
                text_fields[f'{title} · {key}/{field}'] = (key, field)
        if node['class_type'] == 'LoadImage' and isinstance(node['inputs'].get('image'), str):
            image_fields[f'{title} · {key}/image'] = (key, 'image')
    return text_fields, image_fields


def _signature(data, suffix):
    if suffix == '.png':
        return data.startswith(b'\x89PNG\r\n\x1a\n')
    if suffix in ('.jpg', '.jpeg'):
        return data.startswith(b'\xff\xd8\xff')
    if suffix == '.webp':
        return data.startswith(b'RIFF') and data[8:12] == b'WEBP'
    if suffix == '.gif':
        return data.startswith((b'GIF87a', b'GIF89a'))
    if suffix == '.webm':
        return data.startswith(b'\x1a\x45\xdf\xa3')
    return len(data) >= 12 and data[4:8] == b'ftyp'


def _file_name(value):
    return (isinstance(value, str) and 0 < len(value) <= 250 and value not in ('.', '..')
            and not any(char in value for char in '/\\:') and all(ord(char) >= 32 for char in value))


class ComfyMedia:
    def __init__(self, address=DEFAULT_ADDRESS):
        self.address = local_address(address)
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _open(self, route, data=None, content_type='application/json'):
        request = Request(self.address + route, data=data, headers={'Content-Type': content_type})
        try:
            return self._opener.open(request, timeout=5)
        except HTTPError as error:
            status = error.code
            error.close()
            if route == '/prompt' and status == 400:
                raise MediaError('ComfyUI 拒绝了工作流。请在 ComfyUI 中查看缺失的模型、节点或参数。') from None
            raise MediaError(f'ComfyUI 返回 HTTP {status}。') from None
        except (OSError, URLError, http.client.HTTPException):
            raise MediaError('无法连接本机 ComfyUI，请确认程序已启动并核对端口。') from None

    def _json(self, route, value=None, *, body=None, content_type='application/json'):
        data = json.dumps(value, allow_nan=False).encode('utf-8') if value is not None else body
        try:
            with self._open(route, data, content_type) as response:
                raw = response.read(_GRAPH_LIMIT + 1)
        except (OSError, http.client.HTTPException):
            raise MediaError('读取 ComfyUI 响应时连接中断。') from None
        if len(raw) > _GRAPH_LIMIT:
            raise MediaError('ComfyUI 响应过大。')
        try:
            result = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):
            raise MediaError('ComfyUI 未返回有效的 JSON。') from None
        if not isinstance(result, dict):
            raise MediaError('ComfyUI 响应格式不受支持。')
        return result

    def probe(self):
        if not isinstance(self._json('/system_stats').get('system'), dict):
            raise MediaError('该端口没有返回 ComfyUI 的系统信息。')

    def _upload(self, path):
        path = Path(path)
        suffix = path.suffix.casefold()
        with path.open('rb') as source:
            payload = source.read(16 * 1024 * 1024 + 1)
        if (len(payload) > 16 * 1024 * 1024 or suffix not in _IMAGE_SUFFIXES
                or not _signature(payload[:16], suffix)):
            raise MediaError('请选择 16 MiB 以内的有效 PNG、JPEG 或 WebP 图片。')
        boundary = uuid4().hex
        name = f'freeai_{uuid4().hex}{suffix}'
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                f'Content-Type: application/octet-stream\r\n\r\n').encode() + payload
        body += f'\r\n--{boundary}--\r\n'.encode()
        uploaded = self._json('/upload/image', body=body, content_type='multipart/form-data; boundary=' + boundary)
        name = uploaded.get('name')
        if not _file_name(name) or uploaded.get('subfolder', '') or uploaded.get('type', 'input') != 'input':
            raise MediaError('ComfyUI 未确认参考图的上传位置。')
        return name

    @staticmethod
    def _outputs(result):
        output = result.get('outputs', {})
        if not isinstance(output, dict):
            return []
        assets = []
        for node in output.values():
            if not isinstance(node, dict):
                continue
            for kind in ('images', 'videos', 'gifs'):
                items = node.get(kind)
                for item in items if isinstance(items, list) else ():
                    if not isinstance(item, dict):
                        continue
                    name, subfolder = item.get('filename'), item.get('subfolder', '')
                    if (_file_name(name) and isinstance(subfolder, str) and len(subfolder) < 600
                            and (not subfolder or all(_file_name(part) for part in subfolder.split('/')))
                            and item.get('type') == 'output' and Path(name).suffix.casefold() in _MEDIA_SUFFIXES):
                        asset = (name, subfolder)
                        if asset not in assets:
                            assets.append(asset)
        return assets[:6]

    def _save(self, asset, folder, cancel, deadline):
        name, subfolder = asset
        suffix = Path(name).suffix.casefold()
        parameters = urlencode({'filename': name, 'subfolder': subfolder, 'type': 'output'})
        folder.mkdir(parents=True, exist_ok=True)
        final = folder / f'comfy-{uuid4().hex}{suffix}'
        temporary = None
        try:
            with self._open('/view?' + parameters) as response, tempfile.NamedTemporaryFile(
                    dir=folder, prefix='.comfy-', suffix='.tmp', delete=False) as output:
                temporary = Path(output.name)
                declared = response.headers.get('Content-Length')
                if declared and (not declared.isdecimal() or int(declared) > _MEDIA_LIMIT):
                    raise MediaError('媒体文件长度无效或超过 512 MiB。')
                first = response.read(16)
                if not _signature(first, suffix):
                    raise MediaError('ComfyUI 返回的文件与媒体格式不符。')
                size = output.write(first)
                while chunk := response.read(256 * 1024):
                    if cancel.is_set() or monotonic() >= deadline:
                        raise MediaError('已停止接收结果。')
                    size += len(chunk)
                    if size > _MEDIA_LIMIT:
                        raise MediaError('单个媒体结果超过 512 MiB。')
                    output.write(chunk)
                if declared and size != int(declared):
                    raise MediaError('媒体文件未完整接收。')
            if cancel.is_set() or monotonic() >= deadline:
                raise MediaError('已停止接收结果。')
            temporary.rename(final)
            return final
        except (OSError, http.client.HTTPException):
            raise MediaError('媒体文件读取或保存失败。') from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def generate(self, graph, text_slot, text, folder, *, cancel, reference=None, image_slot=None, queued=None):
        job = deepcopy(graph)
        text = text.strip()
        if not text or len(text) > 8000:
            raise MediaError('提示词需要 1 至 8000 字符。')
        texts, images = workflow_fields(job)
        if text_slot not in texts.values() or (reference and image_slot not in images.values()):
            raise MediaError('请选择工作流中的提示词或参考图输入项。')
        node, field = text_slot
        job[node]['inputs'][field] = text
        if cancel.is_set():
            raise MediaError('已停止提交。')
        if reference:
            node, field = image_slot
            job[node]['inputs'][field] = self._upload(reference)
        if cancel.is_set():
            raise MediaError('已停止提交。')
        reply = self._json('/prompt', {'prompt': job, 'client_id': uuid4().hex})
        identity = reply.get('prompt_id')
        if not isinstance(identity, str) or not _PROMPT_ID.fullmatch(identity):
            raise MediaError('ComfyUI 未返回有效的任务编号。')
        if queued is not None:
            queued(identity)
        deadline = monotonic() + 7200
        try:
            while not cancel.is_set() and monotonic() < deadline:
                item = self._json('/history/' + identity).get(identity)
                if isinstance(item, dict):
                    status = item.get('status')
                    if isinstance(status, dict) and status.get('status_str') != 'success':
                        raise MediaError('ComfyUI 未能完成生成，请查看工作流的执行日志。')
                    assets = self._outputs(item)
                    if not assets:
                        raise MediaError('工作流已结束，请添加保存图片或保存视频节点以取得结果。')
                    return [self._save(asset, Path(folder), cancel, deadline) for asset in assets]
                cancel.wait(1)
            raise MediaError('等待已结束，可在 ComfyUI 中查看该任务。')
        finally:
            if cancel.is_set() or monotonic() >= deadline:
                try:
                    self._json('/queue', {'delete': [identity]})
                except MediaError:
                    pass
