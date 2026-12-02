import ctypes
import tempfile
import unittest
import wave
from pathlib import Path
from threading import Event
from unittest.mock import patch

import microphone_capture


class _FakeWaveInput:
    def __init__(self, after_first_buffer, *, start_error=0):
        self.after_first_buffer = after_first_buffer
        self.start_error = start_error
        self.calls = []
        self.prepared = []
        self.queued = []

    def waveInOpen(self, handle, device, format_pointer, callback, instance, flags):
        self.calls.append('open')
        handle._obj.value = 1
        return 0

    def waveInPrepareHeader(self, handle, header, size):
        self.prepared.append(header._obj)
        return 0

    def waveInUnprepareHeader(self, handle, header, size):
        self.calls.append('unprepare')
        self.prepared.remove(header._obj)
        return 0

    def waveInAddBuffer(self, handle, header, size):
        if self.calls[-1] == 'start':
            self.after_first_buffer()
        header._obj.flags = 0
        self.queued.append(header._obj)
        return 0

    def _complete_next(self, data):
        header = self.queued.pop(0)
        ctypes.memmove(header.data, data, len(data))
        header.bytes_recorded = len(data)
        header.flags = 1

    def waveInStart(self, handle):
        self.calls.append('start')
        if not self.start_error:
            self._complete_next(b'\x01\x00\x02\x00')
        return self.start_error

    def waveInStop(self, handle):
        self.calls.append('stop')
        self._complete_next(b'\x03\x00')
        return 0

    def waveInReset(self, handle):
        self.calls.append('reset')
        self.queued.clear()
        return 0

    def waveInClose(self, handle):
        self.calls.append('close')
        return 0


class MicrophoneCaptureTests(unittest.TestCase):
    def setUp(self):
        self.stop = Event()
        self.cancel = Event()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / '录音.wav'

    def test_stop_saves_full_buffers_and_the_partial_tail_in_order(self):
        api = _FakeWaveInput(self.stop.set)
        with patch.object(microphone_capture, '_wave_input', return_value=api):
            self.assertTrue(microphone_capture.record_wav(self.path, self.stop, self.cancel))

        with wave.open(str(self.path), 'rb') as audio:
            self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()), (1, 2, 16000))
            self.assertEqual(audio.readframes(10), b'\x01\x00\x02\x00\x03\x00')
        self.assertEqual(api.calls, ['open', 'start', 'stop', 'reset'] + ['unprepare'] * 4 + ['close'])
        self.assertFalse(api.prepared)

    def test_cancel_discards_capture_and_releases_device(self):
        api = _FakeWaveInput(self.cancel.set)
        with patch.object(microphone_capture, '_wave_input', return_value=api):
            self.assertFalse(microphone_capture.record_wav(self.path, self.stop, self.cancel))

        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertEqual(api.calls, ['open', 'start', 'reset'] + ['unprepare'] * 4 + ['close'])

    def test_start_failure_still_releases_every_prepared_buffer(self):
        api = _FakeWaveInput(self.stop.set, start_error=6)
        with patch.object(microphone_capture, '_wave_input', return_value=api):
            with self.assertRaisesRegex(OSError, '无法开始麦克风录音'):
                microphone_capture.record_wav(self.path, self.stop, self.cancel)

        self.assertFalse(self.path.exists())
        self.assertEqual(api.calls, ['open', 'start', 'reset'] + ['unprepare'] * 4 + ['close'])

    def test_deadline_clips_audio_to_the_requested_duration(self):
        api = _FakeWaveInput(self.stop.set)
        with patch.object(microphone_capture, '_wave_input', return_value=api):
            with patch.object(microphone_capture.time, 'monotonic', side_effect=[0, 1]):
                self.assertTrue(microphone_capture.record_wav(self.path, self.stop, self.cancel,
                                                              max_seconds=1 / 16000))

        with wave.open(str(self.path), 'rb') as audio:
            self.assertEqual(audio.readframes(10), b'\x01\x00')
        self.assertEqual(api.calls, ['open', 'start', 'stop', 'reset'] + ['unprepare'] * 4 + ['close'])
