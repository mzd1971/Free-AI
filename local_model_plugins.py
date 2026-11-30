"""Presets for OpenAI-compatible model services installed by the user."""

from dataclasses import dataclass

from api_settings import LM_STUDIO_URL
from conversation_popovers import ActionOption


@dataclass(frozen=True)
class _Service:
    title: str
    address: str
    hint: str
    key_hint: str = ''
    placeholder_key: str = ''


_SERVICES = {
    'lmstudio': _Service('LM Studio', LM_STUDIO_URL, '在 Developer 页启动本机模型服务。'),
    'ollama': _Service('Ollama', 'http://127.0.0.1:11434/v1', '使用本机 Ollama 已下载的模型。',
                       '默认使用本机占位密钥。', 'ollama'),
    'jan': _Service('Jan', 'http://127.0.0.1:1337/v1', '在设置中启动 Local API Server。',
                    '请填写 Jan 的 Local API Server 中配置的密钥。'),
}


def _choose_service(app, key):
    if app.busy:
        return
    service = _SERVICES[key]
    app.show_api_settings()
    if key == 'lmstudio':
        app.api_panel.select_lmstudio(service.address)
    else:
        app.api_panel.configure_local_service(service.title, service.address,
                                              placeholder_key=service.placeholder_key, key_hint=service.key_hint)


def _service_options(app):
    return (('', tuple(
        ActionOption(key, service.title, f'{service.hint}\n{service.address}', 'grid',
                     lambda selected=key: _choose_service(app, selected), enabled=not app.busy)
        for key, service in _SERVICES.items()
    )),)


def open_local_model_plugins(app, anchor):
    """Show the local service presets beside the triggering control."""
    return app._show_conversation_popover(
        anchor, '本机模型服务', _service_options, icon='memory', width=410,
        subtitle='选择已安装的服务，然后测试连接并读取模型。', compact=True, placement='right')
