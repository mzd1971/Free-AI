"""Submit explicitly selected media workflows to a local ComfyUI server."""

from copy import deepcopy
import http.client
import ipaddress
import json
from pathlib import Path
import re
from secrets import randbits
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
_VIDEO_SUFFIXES = {'.mp4', '.webm', '.mov'}
_PROMPT_ID = re.compile(r'[a-zA-Z0-9_-]{1,128}')
_NODE_ID = re.compile(r'[0-9]+(?::[0-9]+)*')
VIDEO_GUIDE = 'https://docs.comfy.org/tutorials/video/wan/wan-video'
VIDEO_SIZES = {'横屏 16:9': (512, 288), '竖屏 9:16': (288, 512), '方形 1:1': (384, 384)}
VIDEO_DURATIONS = (2, 3, 4)
_WAN_MODELS = {
    '37': ('UNETLoader', 'unet_name', 'wan2.1_t2v_1.3B_fp16.safetensors'),
    '38': ('CLIPLoader', 'clip_name', 'umt5_xxl_fp8_e4m3fn_scaled.safetensors'),
    '39': ('VAELoader', 'vae_name', 'wan_2.1_vae.safetensors'),
}
_VIDEO_PROMPT = ('6', 'text')


class MediaError(ValueError):
    """An error suitable for the media panel."""


def _wan_video_graph(size, seconds):
    if size not in VIDEO_SIZES or type(seconds) is not int or seconds not in VIDEO_DURATIONS:
        raise MediaError('请选择支持的视频比例和时长。')
    width, height = VIDEO_SIZES[size]

    # ComfyUI's native Wan 2.1 text-to-video template, encoded as a prompt graph.
    def node(class_type, **inputs):
        return {'class_type': class_type, 'inputs': inputs}

    return {
        '37': node('UNETLoader', unet_name=_WAN_MODELS['37'][2], weight_dtype='default'),
        '38': node('CLIPLoader', clip_name=_WAN_MODELS['38'][2], type='wan', device='default'),
        '39': node('VAELoader', vae_name=_WAN_MODELS['39'][2]),
        '6': node('CLIPTextEncode', text='', clip=['38', 0]),
        '7': node('CLIPTextEncode', text='画面静止，字幕，过曝，模糊，低质量，画面闪烁', clip=['38', 0]),
        '40': node('EmptyHunyuanLatentVideo', width=width, height=height, length=16 * seconds + 1, batch_size=1),
        '48': node('ModelSamplingSD3', model=['37', 0], shift=8.0),
        '3': node('KSampler', model=['48', 0], positive=['6', 0], negative=['7', 0], latent_image=['40', 0],
                  seed=randbits(64), steps=30, cfg=6.0, sampler_name='uni_pc', scheduler='simple', denoise=1.0),
        '8': node('VAEDecode', samples=['3', 0], vae=['39', 0]),
        '49': node('CreateVideo', images=['8', 0], fps=16.0),
        '50': node('SaveVideo', video=['49', 0], filename_prefix='video/FreeAI', format='mp4', codec='auto'),
    }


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

    def _node_info(self, class_type):
        info = self._json('/object_info/' + class_type).get(class_type)
        if not isinstance(info, dict):
            raise MediaError(f'本机 ComfyUI 缺少 {class_type} 节点，请更新 ComfyUI 后重试。')
        return info

    def probe_video(self, cancel=None):
        """Read the filenames that ComfyUI actually offers its Wan loaders."""
        names, missing = {}, []
        for key, (class_type, field, expected) in _WAN_MODELS.items():
            if cancel is not None and cancel.is_set():
                raise MediaError('已停止检查。')
            definition = self._node_info(class_type).get('input')
            required = definition.get('required') if isinstance(definition, dict) else None
            options = required.get(field) if isinstance(required, dict) else None
            available = options[0] if isinstance(options, list) and options else []
            if available == 'COMBO' and len(options) > 1 and isinstance(options[1], dict):
                available = options[1].get('options', [])
            matches = [name for name in available if isinstance(name, str)
                       and name.replace('\\', '/').split('/')[-1] == expected] if isinstance(available, list) else []
            if matches:
                names[key] = expected if expected in matches else matches[0]
            else:
                missing.append(expected)
        if missing:
            raise MediaError('ComfyUI 缺少模型：' + '、'.join(missing) + '。请在「视频模型安装」查看放置位置。')
        for class_type in ('CreateVideo', 'SaveVideo'):
            if cancel is not None and cancel.is_set():
                raise MediaError('已停止检查。')
            self._node_info(class_type)
        return names

    def generate_video(self, text, folder, *, size, seconds, cancel, queued=None):
        graph = _wan_video_graph(size, seconds)
        if not text.strip() or len(text.strip()) > 8000:
            raise MediaError('提示词需要 1 至 8000 字符。')
        for key, name in self.probe_video(cancel).items():
            graph[key]['inputs'][_WAN_MODELS[key][1]] = name
        return self.generate(graph, _VIDEO_PROMPT, text, folder, cancel=cancel, queued=queued, video_only=True)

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
    def _outputs(result, suffixes=_MEDIA_SUFFIXES):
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
                            and item.get('type') == 'output' and Path(name).suffix.casefold() in suffixes):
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

    def generate(self, graph, text_slot, text, folder, *, cancel, reference=None, image_slot=None, queued=None,
                 video_only=False):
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
                    assets = self._outputs(item, _VIDEO_SUFFIXES if video_only else _MEDIA_SUFFIXES)
                    if not assets:
                        if video_only:
                            raise MediaError('ComfyUI 已完成任务，但没有返回视频文件。请查看该任务的输出。')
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
