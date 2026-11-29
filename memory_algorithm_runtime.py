"""Local-only model adapter for evidence-aware experience scoring.

Uses the application's existing llama.cpp runtime and published model catalog.
No chat history, retrieved memories, tools or network service participate.
"""
from model_catalog import chat_models, is_chat_model


DEFAULT_MODEL_ID = 'text-deepseek-r1-1-5b'
SCORE_SCHEMA = {
    'type': 'object',
    'properties': {
        'rationality': {'type': 'integer', 'minimum': 0, 'maximum': 100},
        'correctness': {'anyOf': [{'type': 'integer', 'minimum': 0, 'maximum': 100}, {'type': 'null'}]},
        'objectivity': {'type': 'integer', 'minimum': 0, 'maximum': 100},
        'confidence': {'type': 'integer', 'minimum': 0, 'maximum': 100},
        'recommendation': {'type': 'string', 'enum': ['retain', 'review', 'reject']},
        'reasons': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 5},
        'evidence_gaps': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 5},
    },
    'required': ['rationality', 'correctness', 'objectivity', 'confidence',
                 'recommendation', 'reasons', 'evidence_gaps'],
    'additionalProperties': False,
}


def available_models(app):
    app.manager.refresh_trained_models()
    return [dict(id=spec['id'], title=spec.get('short_name') or spec['title'],
                 ready=app.manager.ready(spec['id'])) for spec in chat_models(app.manager.catalog)]


def _preflight(app, model_id):
    if not is_chat_model(app.manager.catalog, model_id) or not app.manager.ready(model_id):
        raise ValueError('请先下载并选择记忆算法使用的本地模型。')
    reason = compute_busy_reason()
    if reason:
        raise RuntimeError(reason)


def compute_busy_reason():
    """Other processes retain ownership; this process can reuse its chat runtime."""
    from compute_guard import busy_reason
    import qwen_chat
    reason = busy_reason()
    lease = getattr(qwen_chat._runtime, '_compute_lease', None)
    if reason and not (lease is not None and lease.kind == 'inference' and lease.held):
        return reason
    return ''


def evaluate(app, model_id, *, cancel_event, on_progress=None, force=False, limit=None):
    """Run on a worker, inside the host's ordinary cancellable task lock."""
    from experience_judge import JudgeStore, evaluate_pending
    import qwen_chat

    _preflight(app, model_id)
    store = JudgeStore(app.knowledge)
    runtime = qwen_chat.runtime()
    preserved = {key: getattr(runtime, key) for key in
                 ('last_reasoning', 'last_usage', 'last_context_notice') if hasattr(runtime, key)}
    try:
        def generate(prompt):
            return runtime.generate(prompt, history=[], context=8192, model_id=model_id,
                                    cancel_event=cancel_event, response_schema=SCORE_SCHEMA)
        return evaluate_pending(store, generate, model_id, cancel_event=cancel_event,
                                on_progress=on_progress, force=force, limit=limit)
    finally:
        for key, value in preserved.items():
            setattr(runtime, key, value)


def request_model_download(app, model_id):
    """UI entry point; downloading never changes the user's chat selection."""
    if not app._task_available():
        return False
    if not is_chat_model(app.manager.catalog, model_id):
        app.status.set('请选择有效的本地评分模型。')
        return False
    spec = app.manager.catalog[model_id]
    if spec.get('local_training'):
        app.status.set('这是本机训练成果，请重新验收并发布后再用于评价。')
        return False

    def progress(event):
        total, downloaded = event.get('total', 0), event.get('downloaded', 0)
        message = (f'评分模型：{downloaded / 1e6:.0f} / {total / 1e6:.0f} MB' if total
                   else event.get('message', '正在准备评分模型'))
        app.events.put(('update', app.status.set, message))

    def done(_):
        app.status.set('评分模型已准备好，可以评价现有经验。')
        panel = getattr(app, 'memory_algorithm', None)
        if panel is not None:
            panel.refresh()
    return app.submit('正在下载评分模型',
                      lambda: app.manager.install(model_id, progress=progress, cancel_event=app.cancel_event),
                      done, cancellable=True)
