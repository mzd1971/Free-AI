"""Capture local microphone audio through Windows WinMM."""

import ctypes as ct
from collections import deque
from pathlib import Path
import sys
import tempfile
import time
import wave


_RATE = 16000
_SAMPLE_BYTES = 2
_WAVE_MAPPER = 0xFFFFFFFF
_WHDR_DONE = 0x00000001


class _WaveFormat(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ('format_tag', ct.c_uint16), ('channels', ct.c_uint16),
        ('samples_per_second', ct.c_uint32), ('bytes_per_second', ct.c_uint32),
        ('block_align', ct.c_uint16), ('bits_per_sample', ct.c_uint16),
        ('extra_size', ct.c_uint16),
    ]


class _WaveHeader(ct.Structure):
    _fields_ = [
        ('data', ct.c_void_p), ('buffer_length', ct.c_uint32),
        ('bytes_recorded', ct.c_uint32), ('user', ct.c_size_t),
        ('flags', ct.c_uint32), ('loops', ct.c_uint32),
        ('next', ct.c_void_p), ('reserved', ct.c_size_t),
    ]


def _wave_input():
    try:
        api = ct.WinDLL('winmm')
    except (AttributeError, OSError) as exc:
        raise OSError('无法加载 Windows 麦克风录音组件。') from exc
    handle = ct.c_void_p
    header_args = (handle, ct.POINTER(_WaveHeader), ct.c_uint32)
    signatures = {
        'waveInOpen': (ct.POINTER(handle), ct.c_uint32, ct.POINTER(_WaveFormat),
                       ct.c_size_t, ct.c_size_t, ct.c_uint32),
        'waveInPrepareHeader': header_args,
        'waveInUnprepareHeader': header_args,
        'waveInAddBuffer': header_args,
        'waveInStart': (handle,),
        'waveInStop': (handle,),
        'waveInReset': (handle,),
        'waveInClose': (handle,),
    }
    for name, arguments in signatures.items():
        function = getattr(api, name)
        function.argtypes = arguments
        function.restype = ct.c_uint32
    return api


def _check(result, message):
    if result:
        raise OSError(f'{message}（Windows 错误 {result}）')


def _append_audio(audio, header, byte_limit):
    available = min(header.bytes_recorded, header.buffer_length, byte_limit - len(audio))
    available -= available % _SAMPLE_BYTES
    if available:
        audio.extend(ct.string_at(header.data, available))


def _capture_frames(stop_event, cancel_event, max_seconds):
    api = _wave_input()
    handle = ct.c_void_p()
    format_ = _WaveFormat(1, 1, _RATE, _RATE * _SAMPLE_BYTES, _SAMPLE_BYTES, 16, 0)
    buffer_bytes = _RATE * _SAMPLE_BYTES // 10
    buffers = [ct.create_string_buffer(buffer_bytes) for _ in range(4)]
    headers = [_WaveHeader(ct.addressof(buffer), buffer_bytes) for buffer in buffers]
    header_size = ct.sizeof(_WaveHeader)
    prepared = []
    pending = deque(headers)
    byte_limit = max(1, int(max_seconds * _RATE)) * _SAMPLE_BYTES
    audio = bytearray()

    result = api.waveInOpen(ct.byref(handle), _WAVE_MAPPER, ct.byref(format_), 0, 0, 0)
    _check(result, '无法打开麦克风，请检查默认输入设备及 Windows 麦克风权限。')
    try:
        for header in headers:
            _check(api.waveInPrepareHeader(handle, ct.byref(header), header_size), '无法准备麦克风录音。')
            prepared.append(header)
            _check(api.waveInAddBuffer(handle, ct.byref(header), header_size), '无法接收麦克风音频。')
        if cancel_event.is_set() or stop_event.is_set():
            return audio

        _check(api.waveInStart(handle), '无法开始麦克风录音。')
        deadline = time.monotonic() + max_seconds
        while not cancel_event.is_set() and not stop_event.is_set() and len(audio) < byte_limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            header = pending[0]
            if header.flags & _WHDR_DONE:
                _append_audio(audio, header, byte_limit)
                header.bytes_recorded = 0
                _check(api.waveInAddBuffer(handle, ct.byref(header), header_size), '麦克风录音中断。')
                pending.rotate(-1)
            else:
                stop_event.wait(min(0.02, remaining))

        if not cancel_event.is_set():
            _check(api.waveInStop(handle), '无法结束麦克风录音。')
            # Stop returns the current partial buffer. Keep it after any full
            # buffers already returned, in the order they were queued.
            for header in pending:
                if header.flags & _WHDR_DONE:
                    _append_audio(audio, header, byte_limit)
    finally:
        had_error = sys.exc_info()[0] is not None
        cleanup = [api.waveInReset(handle)]
        for header in prepared:
            cleanup.append(api.waveInUnprepareHeader(handle, ct.byref(header), header_size))
        cleanup.append(api.waveInClose(handle))
        if not had_error:
            _check(next((result for result in cleanup if result), 0), '无法释放麦克风。')
    return audio


def record_wav(path, stop_event, cancel_event, *, max_seconds=60):
    """Record mono PCM WAV until stopped or timed out. Return False on cancellation."""
    if not isinstance(max_seconds, (int, float)) or not 0 < max_seconds <= 1800:
        raise ValueError('录音时长上限需大于 0 秒且不超过 30 分钟。')
    if cancel_event.is_set():
        return False
    if stop_event.is_set():
        raise ValueError('录音太短，请重新录音。')

    audio = _capture_frames(stop_event, cancel_event, max_seconds)
    if cancel_event.is_set():
        return False
    if not audio:
        raise ValueError('未收到麦克风音频，请检查输入设备后重新录音。')

    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.recording-', suffix='.wav', delete=False) as stream:
            temporary = Path(stream.name)
            with wave.open(stream, 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(_SAMPLE_BYTES)
                output.setframerate(_RATE)
                output.writeframes(audio)
        if cancel_event.is_set():
            return False
        temporary.replace(path)
        return True
    except OSError as exc:
        raise OSError('无法保存录音，请检查临时目录是否可写。') from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
