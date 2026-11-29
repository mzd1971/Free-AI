"""Schedule small experience-scoring batches during idle time."""

import logging
import threading
import time
import tkinter as tk

from experience_judge import JudgeStore
from memory_algorithm_runtime import DEFAULT_MODEL_ID, compute_busy_reason, evaluate
from model_catalog import is_chat_model


AUTO_SETTING = 'memory_judge_auto'
MODEL_SETTING = 'memory_judge_model'
IDLE_SECONDS = 15
CHECK_SECONDS = 8
RETRY_SECONDS = 60


def _unbind(root, sequence, binding):
    if not isinstance(root, tk.Misc):
        root.unbind(sequence, binding)
        return
    # Older Tkinter versions remove every handler when given a callback ID.
    prefix = f'if {{"[{binding} '
    script = root.bind(sequence)
    remaining = '\n'.join(line for line in script.split('\n') if not line.startswith(prefix))
    root.bind(sequence, remaining if remaining.strip() else '')
    root.deletecommand(binding)


class MemoryAlgorithmAutomation:
    def __init__(self, host, *, clock=time.monotonic):
        self.host = host
        self.root = host.root
        self._client = hasattr(host, 'generation_cancel')
        self.settings = host.sessions if self._client else host.settings
        self.cancel_event = host.generation_cancel if self._client else host.cancel_event
        self.clock = clock
        self.last_activity = clock()
        self._retry_at = self.last_activity
        self._after_id = None
        self._disposed = self._probing = self.running = False
        self._store = None
        self._bindings = [
            (sequence, self.root.bind(sequence, callback, add='+'))
            for sequence, callback in (('<KeyPress>', self._activity), ('<ButtonPress>', self._activity),
                                       ('<Destroy>', self._root_destroyed))
        ]
        self._schedule(IDLE_SECONDS)

    def _activity(self, _event):
        self.last_activity = self.clock()

    def _root_destroyed(self, event):
        if event.widget is self.root:
            self.dispose()

    def _closed(self):
        return self._disposed or getattr(self.host, '_closing', False) or getattr(self.host, '_disposed', False)

    def _available(self):
        now = self.clock()
        return (not self._closed() and not self.host.busy and not getattr(self.host, 'downloading', None)
                and now >= self._retry_at and now - self.last_activity >= IDLE_SECONDS)

    def _selected_model(self):
        if self.settings.get(AUTO_SETTING, '1') == '1':
            model_id = self.settings.get(MODEL_SETTING, DEFAULT_MODEL_ID)
            if isinstance(model_id, str) and model_id:
                return model_id
        return None

    def _schedule(self, seconds):
        if not self._closed():
            self._after_id = self.root.after(seconds * 1000, self._poll)

    def _back_off(self):
        self._retry_at = self.clock() + RETRY_SECONDS

    def _poll(self):
        self._after_id = None
        if self._closed():
            return
        try:
            if not (self._probing or self.running) and self._available():
                model_id = self._selected_model()
                if model_id:
                    worker = threading.Thread(target=self._probe, args=(model_id,),
                                              name='freeai-memory-check', daemon=True)
                    self._probing = True
                    worker.start()
        except Exception:
            self._probing = False
            self._back_off()
            logging.exception('Unable to start the experience-scoring check')
        finally:
            self._schedule(CHECK_SECONDS)

    def _probe(self, model_id):
        if self._disposed:
            return
        ready, retry = False, False
        try:
            manager = self.host.manager
            if not is_chat_model(manager.catalog, model_id) and model_id.startswith('trained-'):
                manager.refresh_trained_models()
            if is_chat_model(manager.catalog, model_id) and manager.ready(model_id):
                if self._store is None:
                    self._store = JudgeStore(self.host.knowledge)
                ready = bool(self._store.pending(model_id))
                if ready and compute_busy_reason():
                    ready, retry = False, True
        except Exception:
            logging.exception('Unable to check for experience awaiting scoring')
            retry = True
        if not self._disposed:
            self.host.events.put(('update', self._probe_finished, (model_id, ready, retry)))

    def _probe_finished(self, result):
        self._probing = False
        if self._closed():
            return
        model_id, ready, retry = result
        if retry:
            self._back_off()
        if not ready or not self._available():
            return
        try:
            if self._selected_model() != model_id:
                return
            self.running = True
            options = {} if self._client else {'kind': 'memory-judge'}
            accepted = self.host.submit('正在自动评价经验', lambda: self._evaluate(model_id),
                                        self._finished, cancellable=True, **options)
            if accepted is False:
                self.running = False
                self._back_off()
        except Exception:
            self.running = False
            self._back_off()
            logging.exception('Unable to submit automatic experience scoring')

    def _evaluate(self, model_id):
        if self._disposed or self.cancel_event.is_set():
            return {'cancelled': True}
        try:
            return evaluate(self.host, model_id, cancel_event=self.cancel_event, limit=1)
        except Exception:
            logging.exception('Automatic experience scoring failed')
            return {'failed': 1}

    def _finished(self, result):
        self.running = False
        if self._closed():
            return
        cancelled = result.get('cancelled') or self.cancel_event.is_set()
        if cancelled or result.get('failed'):
            self._back_off()
            self.host.status.set('已停止自动评价经验。' if cancelled else '自动评价经验暂未完成。')
        else:
            reviewed, remaining = result['reviewed'], result['remaining']
            self.host.status.set(f'记忆算法 · 本批已评 {reviewed} 条，待评 {remaining} 条')
        trainer = getattr(self.host, 'trainer', None)
        panel = getattr(self.host, 'memory_algorithm', None)
        if panel is None and trainer is not None and not getattr(trainer, '_disposed', False):
            panel = getattr(trainer, 'memory_algorithm', None)
        if panel is not None:
            panel.refresh()

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        if self.running:
            self.cancel_event.set()
            self.running = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        for sequence, binding in self._bindings:
            try:
                _unbind(self.root, sequence, binding)
            except tk.TclError:
                pass
        self._bindings.clear()
