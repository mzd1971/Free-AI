"""Small native settings form for an explicit, user-owned API connection."""
import tkinter as tk
from tkinter import ttk
from urllib.parse import urlsplit

from api_settings import LM_STUDIO_LOCAL_KEY, LM_STUDIO_URL, lmstudio_url
from remote_api import APIClient, normalize_base_url
from ui_controls import SwitchRow
from ui_kit import COLORS as C, FlatButton, RoundedFrame, label, ui_font
from ui_popover import Popover


class APISettingsPanel:
    PROVIDERS = {'DeepSeek': 'deepseek', '自定义兼容接口': 'custom', 'LM Studio': 'lmstudio'}

    def __init__(self, app, parent, *, compact=False):
        self.app, self.compact = app, compact
        config = app.api_settings.public()
        self._form_url = config['base_url']
        self._endpoint_version = 0
        self.provider = tk.StringVar(value=next(name for name, value in self.PROVIDERS.items() if value == config['provider']))
        self.base_url = tk.StringVar(value=config['base_url'])
        self.model = tk.StringVar(value=config['model'])
        self.key = tk.StringVar(value='')
        self.remember = tk.BooleanVar(value=config['remember_key'])
        self.include_memory = tk.BooleanVar(value=config['include_memory'])
        self.thinking = tk.BooleanVar(value=config.get('thinking', False))
        self.max_tokens = tk.StringVar(value=str(config['max_output_tokens']))
        self.notice = tk.StringVar()
        self.body = parent
        if not compact:
            card = RoundedFrame(parent, padding=22, radius=16)
            card.pack(fill='x', pady=(0, 14))
            self.body = card.body
            label(self.body, '连接模型服务', size=14, bold=True).pack(anchor='w')
        details = '发送消息时，对话将交给所选服务。第三方服务可能产生费用。'
        if compact and config['include_memory']:
            details += ' 已开启参考本地经验，相关经验也会随请求发送。'
        intro = label(self.body, details,
                      size=11, color=C['muted'], justify='left', anchor='w')
        intro.pack(fill='x', pady=(8, 14))
        fields = tk.Frame(self.body, bg=C['surface'])
        fields.pack(fill='x')
        fields.columnconfigure(1, weight=1)
        for index, title in enumerate(('服务商', '服务地址', '模型名', 'API 密钥')):
            label(fields, title, size=11).grid(row=index, column=0, sticky='w', padx=(0, 18), pady=7)
        self.provider_picker = ttk.Combobox(fields, textvariable=self.provider, values=list(self.PROVIDERS),
                                            state='readonly', font=ui_font(self.app.root, 11))
        self.provider_picker.grid(row=0, column=1, sticky='ew', pady=7)
        self.provider_picker.bind('<<ComboboxSelected>>', self.provider_changed)
        ttk.Entry(fields, textvariable=self.base_url, font=ui_font(self.app.root, 11)).grid(row=1, column=1, sticky='ew', pady=7)
        models = ('deepseek-flash', 'deepseek-v4-pro') if config['provider'] == 'deepseek' else ()
        self.model_picker = ttk.Combobox(fields, textvariable=self.model, values=models, font=ui_font(self.app.root, 11))
        self.model_picker.grid(row=2, column=1, sticky='ew', pady=7)
        ttk.Entry(fields, textvariable=self.key, show='●', font=ui_font(self.app.root, 11)).grid(row=3, column=1, sticky='ew', pady=7)
        key_hint = label(self.body, '已保存的密钥不会回填显示；留空可保留。更换服务地址后，请重新填写。',
                         size=10, color=C['muted'], justify='left', anchor='w')
        key_hint.pack(fill='x', pady=(0, 8))
        ttk.Separator(self.body).pack(fill='x', pady=(6, 8))
        self.remember_switch = SwitchRow(self.body, '记住密钥', self.remember,
            description='仅在这台电脑加密保存，换电脑需重新填写。', font_size=11)
        self.remember_switch.pack(fill='x', pady=3)
        self.thinking_check = None
        if compact:
            FlatButton(self.body, '保存并使用', self.enable, icon='check',
                       variant='primary', height=34, font_size=11).pack(anchor='e', pady=(3, 4))
        else:
            self._build_full_controls()
        notice = label(self.body, textvariable=self.notice, size=10, color=C['muted'], justify='left', anchor='w')
        notice.pack(fill='x', pady=(7, 0))
        for hint in (intro, key_hint, notice):
            hint.bind('<Configure>', lambda event: event.widget.configure(wraplength=min(740, event.width)))
        self._url_trace = self.base_url.trace_add('write', self._address_changed)
        self.body.bind('<Destroy>', self._remove_url_trace, add='+')
        self.refresh_notice()

    def _build_full_controls(self):
        app = self.app
        self.memory_switch = SwitchRow(self.body, '参考本地经验', self.include_memory,
            description='相关经验会随请求发送给你选择的服务商。', font_size=11)
        self.memory_switch.pack(fill='x', pady=3)
        self.thinking_check = SwitchRow(self.body, '深入思考', self.thinking,
            description='适用于 DeepSeek，回答可能需要更多时间。', font_size=11)
        self.thinking_check.pack(fill='x', pady=3)
        limits = tk.Frame(self.body, bg=C['surface'])
        limits.pack(fill='x', pady=(9, 10))
        label(limits, '回答长度上限', size=11).pack(side='left')
        ttk.Combobox(limits, textvariable=self.max_tokens, values=['512', '1024', '2048', '4096', '8192'], width=9,
                     font=ui_font(self.app.root, 11)).pack(side='left', padx=12)
        label(limits, '越大可回答越长，也可能增加用量', size=10, color=C['muted']).pack(side='left')
        buttons = tk.Frame(self.body, bg=C['surface'])
        buttons.pack(fill='x', pady=(3, 8))
        self.connection_buttons = []
        for title, callback, variant in [('保存设置', self.save, 'secondary'), ('测试连接', self.test_connection, 'secondary'),
                                          ('使用 API', self.enable, 'primary'), ('切回本机', app.use_local_mode, 'ghost')]:
            icon = {'保存设置': 'save', '测试连接': 'globe', '使用 API': 'play', '切回本机': 'memory'}[title]
            button = FlatButton(buttons, title, callback, icon=icon, variant=variant, width=112, height=36)
            self.connection_buttons.append(button)
            app.buttons.append(button)
        self.layout_buttons(2)
        buttons.bind('<Configure>', lambda event: self.layout_buttons(
            4 if event.width >= sum(button.winfo_reqwidth() + 8 for button in self.connection_buttons) else 2))
        clear = FlatButton(self.body, '清除已存密钥', self.clear_key, icon='trash', variant='ghost', width=125, height=30, font_size=10)
        clear.pack(anchor='w')
        app.buttons.append(clear)

    def layout_buttons(self, columns):
        for index, button in enumerate(self.connection_buttons):
            button.grid(row=index // columns, column=index % columns, sticky='w', padx=(0, 8), pady=(0, 5))

    def _remove_url_trace(self, event):
        if event.widget is self.body:
            self.base_url.trace_remove('write', self._url_trace)

    def _address_changed(self, *_):
        try:
            address = normalize_base_url(self.base_url.get())
        except ValueError:
            address = None
        if address == self._form_url:
            return
        self._form_url = address
        self._endpoint_version += 1
        self.key.set('')
        self.model.set('')
        self.model_picker.configure(values=())
        self.include_memory.set(False)
        self.notice.set('服务地址已更改。请为新地址填写密钥并选择模型。')

    def provider_changed(self, event=None):
        if self.provider.get() == 'DeepSeek':
            self.base_url.set('https://api.deepseek.com')
            self.model.set('deepseek-flash')
            self.model_picker.configure(values=['deepseek-flash', 'deepseek-v4-pro'])
        elif self.provider.get() == 'LM Studio':
            self.select_lmstudio()
            return
        else:
            self.model_picker.configure(values=[])
        if self.thinking_check is not None:
            self.thinking_check.configure(state='normal' if self.provider.get() == 'DeepSeek' else 'disabled')
        self.notice.set('修改尚未保存。自定义接口需支持 Chat Completions；请填写完整的接口根地址。')

    def select_lmstudio(self, address=None):
        if self.app.busy:
            return
        saved = self.app.api_settings.public()
        already_configured = saved['provider'] == 'lmstudio'
        target = lmstudio_url(address or (saved['base_url'] if already_configured else LM_STUDIO_URL))
        self.provider.set('LM Studio')
        self.base_url.set(target)
        if already_configured and target == saved['base_url'] and not self.model.get().strip():
            self.model.set(saved['model'])
        if self.thinking_check is not None:
            self.thinking_check.configure(state='disabled')
        self.notice.set('在 LM Studio 的 Developer 页启动本机服务。开启服务器认证时填写令牌。'
                        '点击「测试连接」读取模型，选择后保存设置。')

    def configure_local_service(self, name, address, *, placeholder_key='', key_hint=''):
        """Prepare an unsaved form for a local OpenAI-compatible service."""
        if self.app.busy:
            return
        address = normalize_base_url(address)
        self.provider.set('自定义兼容接口')
        self.base_url.set(address)
        self.provider_changed()
        saved = self.app.api_settings.public()
        same_service = saved['base_url'] == address
        if same_service and not self.model.get().strip():
            self.model.set(saved['model'])
        if placeholder_key and not self.key.get().strip() and not (same_service and saved['key_available']):
            self.key.set(placeholder_key)
        self.notice.set(f'启动 {name} 的本机模型服务。{key_hint}点击「测试连接」读取模型，选择后保存设置。')

    def form(self):
        provider = self.PROVIDERS[self.provider.get()]
        normalize = lmstudio_url if provider == 'lmstudio' else normalize_base_url
        return dict(provider=provider, base_url=normalize(self.base_url.get()),
                    model=self.model.get().strip(), remember_key=self.remember.get(), include_memory=self.include_memory.get(),
                    max_output_tokens=int(self.max_tokens.get()), thinking=self.thinking.get())

    def refresh_notice(self):
        config = self.app.api_settings.public()
        if self.thinking_check is not None:
            self.thinking_check.configure(state='normal' if self.provider.get() == 'DeepSeek' else 'disabled')
        if self._form_url != config['base_url']:
            self.notice.set('服务地址已更改。请为新地址填写密钥并选择模型。')
            return
        self.notice.set(config.get('key_notice') or ('密钥可用。连接测试只读取模型列表，不会发送对话。' if config['key_available']
                        else '尚未填写密钥。先在服务商处开通 API，再将密钥填在此处。'))

    def save(self):
        if self.app.busy:
            return False
        try:
            self.app.api_settings.save(**self.form(), key=self.key.get().strip() or None)
            self.key.set('')
            self.refresh_notice()
            self.app.refresh_model_state()
            self.app.status.set('API 设置已保存；点击“使用 API”后，发送消息才会调用。')
            return True
        except Exception:
            self.notice.set('无法保存。请检查服务地址、模型名和回答长度；密钥只能保存在本机支持的加密存储中。')
            return False

    def test_connection(self):
        if self.app.busy:
            return
        try:
            values = self.form()
            key = self.key.get().strip()
            if not key:
                saved, saved_key = self.app.api_settings.connection()
                if values['provider'] == 'lmstudio':
                    key = (saved_key if values['base_url'] == saved['base_url']
                           and saved['provider'] == 'lmstudio' else LM_STUDIO_LOCAL_KEY)
                elif values['base_url'] != saved['base_url']:
                    self.notice.set('服务地址已更改，请为这个地址重新填写密钥。')
                    return
                else:
                    key = saved_key
            # This request only lists models, so it does not need a selected model ID.
            model = values['model'] or '_model_list'
            client = APIClient(values['base_url'], model, key, max_output_tokens=values['max_output_tokens'],
                               thinking=values['thinking'] if values['provider'] == 'deepseek' else None)
        except Exception:
            self.notice.set('请检查服务地址、此服务的密钥和回答长度。')
            return
        host = urlsplit(values['base_url']).netloc
        version = self._endpoint_version

        def done(result):
            if version != self._endpoint_version:
                return
            if not result.get('connected'):
                self.notice.set(result.get('message') or '连接未成功，请检查服务地址和密钥。')
                return
            models = result.get('models', [])
            self.model_picker.configure(values=models)
            selected = self.model.get().strip()
            if not selected and len(models) == 1:
                selected = models[0]
                self.model.set(selected)
            if selected in models:
                action = '确认模型后保存设置。'
            elif selected:
                action = '当前模型未列出，请核对模型名或重新选择。'
            elif models:
                action = '请选择模型，再保存设置。'
            else:
                action = '请先在服务中准备模型，再测试连接。'
            self.notice.set(f'已连接 {host}，读取到 {len(models)} 个模型。仅验证模型列表。{action}')
        self.app.submit('正在测试 API 连接', client.test_connection, done)

    def enable(self):
        if not self.save():
            return
        if self.compact:
            settings = self.app.api_panel
            settings.provider.set(self.provider.get())
            settings.base_url.set(self.base_url.get())
            settings.model.set(self.model.get())
            settings.remember.set(self.remember.get())
            settings.key.set('')
            settings.model_picker.configure(values=self.model_picker.cget('values'))
            settings.refresh_notice()
            if not self.app.enable_api(from_composer=True):
                self.notice.set('请填写此服务的 API 密钥，草稿已保留。')
        else:
            self.app.enable_api()

    def clear_key(self):
        if self.app.busy:
            return
        try:
            if self._form_url != self.app.api_settings.public()['base_url']:
                self.notice.set('请切回已保存的服务地址，再清除对应密钥。')
                return
            self.app.api_settings.clear_key()
            self.key.set('')
            self.refresh_notice()
            self.app.refresh_model_state()
            self.app.status.set('API 密钥已清除，服务地址和模型名仍保留。')
        except Exception:
            self.notice.set('无法清除密钥，请检查数据目录是否可写。')


class ComposerAPISettings(Popover):
    def __init__(self, app):
        super().__init__(app.root, '连接在线模型', '保存后可直接在这段对话中使用', icon='globe', width=460)
        self.form = APISettingsPanel(app, self.body, compact=True)
        self.finish()

    def close(self, restore_focus=False, *, fade=False):
        self.form.key.set('')
        return super().close(restore_focus, fade=fade)
