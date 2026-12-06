"""Native layout for the training workbench and its shared navigation."""

import tkinter as tk
from tkinter import ttk
import webbrowser

from hf_dataset_panel import HuggingFaceDatasetPanel
from local_dataset_panel import LocalDatasetPanel
import training_extension as extension
from training_chat_panel import TrainingChatPanel
from training_data_check_panel import TrainingDataCheckPanel
from training_options_panel import TrainingOptionsPanel
from ui_controls import SwitchRow
from ui_kit import FlatButton, Icon, RoundedFrame, ScrollArea, display_scale, label, ui_font
from ui_preferences import TEXT_SIZES
from ui_vectors import brand_image


# Keep the public trainer routes used by the host and plugins stable.
PAGE_TITLES = ('模型调优', '模型评测', '经验库', '数据管理', '模型压缩', '我的模型')
PAGE_ICONS = ('settings', 'checklist', 'memory', 'folder', 'download', 'grid')
NAV_ORDER = (3, 0, 1, 4, 5, 2)


def _navigation(app, parent):
    for index, (title, icon) in enumerate(zip(PAGE_TITLES, PAGE_ICONS)):
        app.nav.append(FlatButton(parent, title, lambda i=index: app.select_page(i), icon=icon,
                                  variant='ghost', radius=8, anchor='w', height=36, font_size=11))



def build_shell(app):
    from trainer_app import TRAINER_CONTENT_WIDTH

    c = app.colors
    scale = display_scale(app.root)
    app.body = app.frame(app.parent)
    app.body.pack(fill='both', expand=True)
    _style_fields(app)
    if app.embedded:
        right = app.frame(app.body)
        side = app.frame(app.body, c['side'], padx=8, pady=8)
        _navigation(app, side)
        side.pack(side='left', fill='y')
        right.pack(side='right', fill='both', expand=True)
        previous = None

        def embedded_nav(event):
            nonlocal previous
            wide = event.width >= round(1100 * scale)
            columns = 1 if wide else max(1, min(len(app.nav), (event.width - 16) // max(
                1, max(b.winfo_reqwidth() for b in app.nav) + 6)))
            if previous == (wide, columns):
                return
            previous = wide, columns
            side.pack_configure(side='left' if wide else 'top', fill='y' if wide else 'x', before=right)
            for number, index in enumerate(NAV_ORDER):
                app.nav[index].grid(row=number // columns, column=number % columns, sticky='ew', padx=2, pady=2)
            for number in range(len(app.nav)):
                side.columnconfigure(number, weight=int(not wide and number < columns))

        app.body.bind('<Configure>', embedded_nav)
    else:
        right = _build_standalone_navigation(app)

    viewport = app.frame(right)
    viewport.pack(fill='both', expand=True)
    app.main = app.frame(viewport)
    app.main.place(relx=.5, relheight=1, anchor='n')
    content_width, gutters = round(TRAINER_CONTENT_WIDTH * scale), round(28 * scale)
    previous_width = None

    def fit_viewport(event):
        nonlocal previous_width
        width = max(1, min(content_width, event.width - gutters))
        if width != previous_width:
            previous_width = width
            app.main.place_configure(width=width)

    viewport.bind('<Configure>', fit_viewport)
    footer = app.footer = app.frame(app.main)
    app.frame(footer, c['line'], height=1).pack(fill='x')
    footer_body = app.frame(footer, pady=5)
    footer_body.pack(fill='x')
    app.stop_button = FlatButton(footer_body, '停止任务', app.stop_training, icon='stop',
                                 variant='ghost', height=32, radius=8, font_size=10, state='disabled')
    app.stop_buttons.append(app.stop_button)
    app._footer_source = app.status
    app.footer_status = app.wrap_label(footer_body, textvariable=app.status, size=10, color=c['muted'])
    app.footer_status.pack(side='left', fill='x', expand=True, padx=(5, 0))
    app.page_holder = app.frame(app.main)
    app.page_holder.pack(fill='both', expand=True)
    app.page_holder.pack_propagate(False)
    app.pages = [ScrollArea(app.page_holder, scrollbar=True) for _ in PAGE_TITLES]
    (app.train_scroll, app.records_scroll, app.knowledge_scroll, app.data_scroll,
     app.compression_scroll, app.models_scroll) = app.pages
    for page in app.pages:
        page.body.configure(padx=6, pady=18)


def _build_standalone_navigation(app):
    from trainer_app import TRAINER_THEMES

    c = app.colors
    body = app.body
    app.sidebar = side = app.frame(body, c['side'], width=224)
    side.pack(side='left', fill='y')
    side.pack_propagate(False)
    brand = app.frame(side, c['side'])
    brand.pack(fill='x', padx=18, pady=(20, 27))
    logo = brand_image(brand, round(32 * display_scale(brand)))
    tk.Label(brand, image=logo, bg=c['side'], bd=0).pack(side='left', padx=(0, 8))
    app.brand_label = label(brand, 'Free AI', size=25, bold=True, color=c.get('brand', c['text']))
    app.brand_label.pack(side='left')

    label(side, '模型训练', size=11, bold=True, color=c['muted']).pack(anchor='w', padx=20, pady=(0, 8))
    _navigation(app, side)
    for index in NAV_ORDER:
        if index == 2:
            app.frame(side, c['line'], height=1).pack(fill='x', padx=18, pady=10)
        app.nav[index].pack(fill='x', padx=12, pady=2)

    resize_sidebar(app)

    right = app.frame(body)
    right.pack(side='left', fill='both', expand=True)
    header = app.frame(right, c['surface'], padx=20, pady=10)
    header.pack(fill='x')
    app.frame(right, c['line'], height=1).pack(fill='x')
    header.columnconfigure(0, weight=1)
    crumb = app.frame(header, c['surface'])
    app.page_caption = tk.StringVar(app.root, value=PAGE_TITLES[0])
    label(crumb, textvariable=app.page_caption, size=11, bold=True).pack(side='left')

    prefs = app.frame(header, c['surface'])
    theme_group = app.frame(prefs, c['surface'])
    theme_group.pack(side='left', fill='x', expand=True)
    label(theme_group, '主题', size=10, color=c['muted']).pack(side='left', padx=(0, 6))
    app.theme_picker = ttk.Combobox(theme_group, textvariable=app.theme_choice, state='readonly',
                                    values=tuple(TRAINER_THEMES), width=14, font=ui_font(app.root),
                                    style='Studio.TCombobox')
    app.theme_picker.pack(side='left', fill='x', expand=True)
    app.theme_picker.bind('<<ComboboxSelected>>', app.change_theme)
    size_group = app.frame(prefs, c['surface'])
    size_group.pack(side='right', padx=(12, 0))
    label(size_group, '字号', size=10, color=c['muted']).pack(side='left', padx=(0, 6))
    app.text_size_picker = ttk.Combobox(size_group, textvariable=app.text_size, state='readonly',
                                        values=tuple(TEXT_SIZES), width=5, font=ui_font(app.root),
                                        style='Studio.TCombobox')
    app.text_size_picker.pack(side='left')
    app.text_size_picker.bind('<<ComboboxSelected>>', app.change_text_size)

    header_layout = None

    def arrange_header(event=None):
        nonlocal header_layout
        inline = header.winfo_width() >= crumb.winfo_reqwidth() + prefs.winfo_reqwidth() + 54
        if inline == header_layout:
            return
        header_layout = inline
        crumb.grid(row=0, column=0, sticky='w')
        prefs.grid(row=int(not inline), column=int(inline), sticky='e' if inline else 'ew',
                   padx=(10, 0) if inline else 0, pady=0 if inline else (7, 0))

    header.bind('<Configure>', arrange_header)
    app.arrange_studio_header = arrange_header
    arrange_header()
    return right


def resize_sidebar(app):
    brand_width = ui_font(app.sidebar, 25, bold=True).measure('Free AI')
    nav_width = max(button.winfo_reqwidth() for button in app.nav)
    width = max(216, brand_width + 76, nav_width + 24)
    if int(app.sidebar.cget('width')) != width:
        app.sidebar.configure(width=width)


def _style_fields(app):
    c = app.colors
    style = ttk.Style(app.root)
    for element in ('TEntry', 'TSpinbox', 'TCombobox'):
        name = 'Studio.' + element
        style.configure(name, borderwidth=1, padding=(7, 5), fieldbackground=c['input'],
                        bordercolor=c['line'], lightcolor=c['line'], darkcolor=c['line'])
        style.map(name, bordercolor=[('focus', c['focus'])])


def build_training_page(app, page):
    from trainer_app import DATA_NAMES

    c = app.colors
    from training_console import page_intro
    page_intro(app, page, '模型调优', '依次准备数据、选用基础模型并配置参数。完成准备后，即可在本机启动训练。')
    step_strip = RoundedFrame(page, bg=c['surface'], border=c['card_border'], radius=11, padding=4)
    step_strip.pack(fill='x', pady=(0, 14))
    app.studio_steps = []
    sections = (('1  数据', 'folder'), ('2  模型', 'memory'), ('3  配置', 'settings'))
    for index, (title, icon) in enumerate(sections):
        step = FlatButton(step_strip.body, title, lambda i=index: _scroll_to_step(app, i),
                          icon=icon, variant='ghost', radius=8, height=34, font_size=11)
        step_strip.body.columnconfigure(index, weight=1, uniform='studio-step')
        step.grid(row=0, column=index, sticky='ew', padx=2)
        app.studio_steps.append(step)

    app.studio_columns = columns = app.frame(page)
    columns.pack(fill='x')
    app.studio_form = form = app.frame(columns)
    app.studio_overview = app.frame(columns)
    overview = app.frame(app.studio_overview)
    # Measure the height at the assigned width without letting wrapped text resize the columns.
    overview.place(relwidth=1)
    overview.bind('<Configure>', lambda event: app.studio_overview.configure(height=event.height))

    app.data_card = data = app.card(form, '训练资源', icon='folder')
    sources = app.button_row(data)
    sources.pack(fill='x', pady=(0, 8))
    app.data_source_buttons = {
        source: app.button(sources, caption, lambda key=source: app.select_training_data_source(key),
                           icon=icon, variant='ghost')
        for source, caption, icon in (('online', 'Hugging Face', 'globe'), ('local', '本地文件夹', 'folder'))
    }
    app.dataset_panel = HuggingFaceDatasetPanel(app, data, app.imported_dataset)
    app.local_data = local = app.frame(data, c['surface'])
    label(local, '数据文件夹', size=10, color=c['muted']).pack(anchor='w', pady=(0, 4))
    app.dataset_field = ttk.Entry(local, textvariable=app.dataset, font=ui_font(local), style='Studio.TEntry')
    app.dataset_field.pack(fill='x', pady=(0, 8))
    row = app.button_row(local)
    row.pack(fill='x')
    app.button(row, '选择文件夹', app.choose_data, icon='folder')
    app.check_data_button = app.button(row, '检查数据', app.check_data, icon='checklist', variant='accent')
    app.local_dataset_preview = LocalDatasetPanel(app, local, row, DATA_NAMES)
    app.copy_dataset_button = app.button(row, '另存数据集', app.copy_dataset, icon='copy')
    app.button(row, '数据格式', app.data_help, icon='info', variant='ghost')
    app.dataset_copy_panel = app.frame(local, c['surface'])
    app.dataset_copy_label = app.wrap_label(app.dataset_copy_panel, size=10, color=c['muted'])
    app.dataset_copy_label.pack(fill='x', pady=(0, 3))
    copy_actions = app.button_row(app.dataset_copy_panel)
    copy_actions.pack(fill='x')
    app.use_dataset_copy_button = app.button(copy_actions, '使用副本', app.use_dataset_copy, icon='folder')
    app.data_check_panel = TrainingDataCheckPanel(app, local, row, DATA_NAMES)
    app.data_notice_label = app.wrap_label(data, textvariable=app.data_notice, size=11, color=c['muted'])
    app.data_notice_label.pack(fill='x', pady=(3, 0))
    app.training_chat = TrainingChatPanel(app, data)

    app.setup_card = model = app.card(form, '训练模型', icon='memory')
    model_title = app.button_row(model)
    model_title.pack(fill='x')
    label(model_title, 'Qwen3-0.6B', size=16, bold=True)
    source = app.manager.catalog.get('legacy-training-model', {}).get('source')
    if source:
        app.button(model_title, '模型仓库', lambda: webbrowser.open(source), icon='globe', variant='ghost')
    from training_desktop import TRAINING_METHODS

    label(model, '训练方式', size=10, color=c['muted']).pack(anchor='w', pady=(9, 3))
    methods = app.button_row(model)
    methods.pack(fill='x')
    app.training_method_buttons = {
        key: app.button(methods, name, lambda method=key: app.select_training_method(method), variant='ghost')
        for key, name in TRAINING_METHODS.items()
    }
    app.setup_notice = app.wrap_label(model, textvariable=app.preparation_notice, size=11, color=c['muted'])
    row = app.setup_actions = app.button_row(model)
    row.pack(fill='x')
    app.tools_button = app.button(row, '准备训练工具', app.prepare_tools, icon='settings', width=155)
    app.model_button = app.button(row, '下载模型', app.prepare_model, icon='download', width=150)
    app.use_model_button = app.button(row, '选用模型', app.use_training_model, icon='check', variant='accent', width=150)

    app.configuration_card = config = app.card(form, '训练配置', icon='settings')
    app.configuration_summary = tk.StringVar(app.root)
    app.wrap_label(config, textvariable=app.configuration_summary, size=11, color=c['muted']).pack(fill='x')
    app.trace_write(app.epochs, lambda *_: _update_configuration(app))
    app.trace_write(app.learning_rate, lambda *_: _update_configuration(app))
    _update_configuration(app)
    app.parameters_button = FlatButton(config, '更多设置', app.toggle_parameters,
                                       icon='settings', variant='ghost', font_size=11, height=32, radius=7)
    app.parameters_button.pack(anchor='w', pady=(4, 0))
    _build_parameters(app, config)
    app.advanced_options = TrainingOptionsPanel(app, config)
    app.advanced_options.pack(fill='x', pady=(2, 0))

    _build_overview(app, overview)
    app.studio_step_index = 0
    app.studio_steps[0].configure(variant='selected')

    logs = app.log_card = RoundedFrame(page, bg=c['surface'], border=c['card_border'], radius=12, padding=(18, 8))
    log_header = app.frame(logs.body, c['surface'])
    log_header.pack(fill='x')
    Icon(log_header, 'terminal', color=c['accent']).pack(side='left', padx=(0, 8))
    label(log_header, '运行日志', size=12, bold=True).pack(side='left')
    app.log_button = FlatButton(log_header, '展开', lambda: toggle_log(app), icon='chevron_down',
                                icon_side='right', variant='ghost', font_size=10, height=32, radius=8)
    app.log_button.pack(side='right')
    app.log_wrapper = app.frame(logs.body, c['surface'])
    app.log = app.text(app.log_wrapper, height=8)
    app.log.configure(bg=c['bg'])
    columns.bind('<Configure>', lambda event: arrange_studio(app, event))
    app.bind_root('<FocusIn>', lambda event: _keep_training_focus_visible(app, event.widget))
    app.select_training_data_source('online', animate=False)


def _update_configuration(app):
    app.configuration_summary.set(f'训练轮数  {app.epochs.get()}     学习率  {app.learning_rate.get()}')


def _build_parameters(app, config):
    c = app.colors
    app.parameters = app.frame(config, c['surface'])
    parameters = app.parameters
    row = app.button_row(parameters)
    row.pack(fill='x', pady=(7, 2))
    epochs = app.frame(row, c['surface'])
    label(epochs, '训练轮数', size=10).pack(anchor='w')
    ttk.Spinbox(epochs, from_=1, to=10, textvariable=app.epochs, width=9,
                style='Studio.TSpinbox').pack(fill='x', pady=(4, 0))
    rate = app.frame(row, c['surface'])
    label(rate, '学习率', size=10).pack(anchor='w')
    ttk.Entry(rate, textvariable=app.learning_rate, width=12,
              style='Studio.TEntry').pack(fill='x', pady=(4, 0))
    app.agent_target_switch = SwitchRow(parameters, '保存为工具使用练习成果', app.agent_target, bg=c['surface'])
    app.agent_target_switch.pack(fill='x', pady=(5, 10))
    app.wrap_label(parameters, '继续训练已有成果（选填）', size=10, color=c['muted']).pack(fill='x', pady=(0, 5))
    adapter = app.frame(parameters, c['surface'])
    adapter.pack(fill='x')
    button = app.button(adapter, '选择成果', app.choose_adapter, icon='folder')
    button.pack_configure(side='right', padx=(8, 0))
    ttk.Entry(adapter, textvariable=app.adapter, style='Studio.TEntry').pack(side='left', fill='x', expand=True)


def _build_overview(app, overview):
    c = app.colors
    summary = app.card(overview, '本次训练', icon='play')
    app.studio_state_group = RoundedFrame(summary, bg=c['side'], border=c['card_border'], radius=8, padding=(8, 3))
    app.studio_state_group.pack(anchor='w', pady=(0, 6))
    app.studio_state_icon = Icon(app.studio_state_group.body, 'clock', size=15, color=c['muted'])
    app.studio_state_icon.pack(side='left', padx=(0, 5))
    app.studio_state = label(app.studio_state_group.body, '待准备', size=11, bold=True, color=c['muted'])
    app.studio_state.pack(side='left')
    app.studio_phase = app.wrap_label(summary, size=10, color=c['muted'])
    app.studio_phase.pack(fill='x')
    app.frame(summary, c['line'], height=1).pack(fill='x', pady=(4, 7))
    app.studio_checks = {}
    app.studio_check_icons = {}
    for key, name in (('tools', '训练工具'), ('model', '训练模型'), ('data', '练习数据')):
        item = app.frame(summary, c['surface'])
        item.pack(fill='x', pady=4)
        label(item, name, size=10).pack(side='left')
        indicator = app.frame(item, c['surface'])
        indicator.pack(side='right')
        icon = Icon(indicator, 'clock', size=14, color=c['muted'])
        icon.pack(side='left', padx=(0, 4))
        value = label(indicator, size=10, color=c['muted'])
        value.pack(side='left')
        app.studio_checks[key] = value
        app.studio_check_icons[key] = icon
    app.prepare_next = app.button(summary, '准备训练环境', lambda: _scroll_to_step(app, 1),
                                  icon='settings', variant='primary')
    app.prepare_next.pack_forget()
    app.start_button = app.button(summary, '开始训练', app.finetune, icon='play', variant='primary')
    app.start_button.pack_forget()

    results = app.card(overview, '训练成果', icon='copy')
    app.results_card = results.container
    app.results_card.pack_forget()
    row = app.result_actions = app.button_row(results)
    row.pack(fill='x')
    app.latest_result_button = app.button(row, '最近结果', app.latest_result, icon='clock', variant='ghost')
    app.button(row, '成果文件夹', app.open_outputs, icon='folder', variant='ghost')


def _scroll_to_step(app, index):
    card = (app.data_card, app.setup_card, app.configuration_card)[index].container
    app.studio_steps[app.studio_step_index].configure(variant='ghost')
    app.studio_step_index = index
    app.studio_steps[index].configure(variant='selected')
    canvas = app.train_scroll.canvas
    canvas.update_idletasks()
    offset = card.winfo_rooty() - app.train_scroll.body.winfo_rooty()
    canvas.yview_moveto(max(0, offset - 10) / max(1, app.train_scroll.body.winfo_reqheight()))
    controls = ((app.dataset_panel.query_entry, app.dataset_field), (app.tools_button, app.model_button, app.use_model_button),
                (app.parameters_button,))
    for control in controls[index]:
        if control.winfo_viewable() and control.cget('state') != 'disabled':
            control.focus_set()
            break


def _keep_training_focus_visible(app, widget):
    scroll = app.train_scroll
    canvas = scroll.canvas
    if (not isinstance(widget, tk.Misc) or not scroll.winfo_ismapped()
            or str(widget) != str(app.root.tk.call('focus'))):
        return
    ancestor = widget
    while ancestor is not None and ancestor is not scroll.body:
        ancestor = ancestor.master
    if ancestor is None:
        return
    top = widget.winfo_rooty() - canvas.winfo_rooty()
    bottom = top + widget.winfo_height()
    available = canvas.winfo_height()
    if top < 0:
        offset = top - 8
    elif bottom > available:
        offset = bottom - available + 8
    else:
        return
    canvas.yview_moveto(max(0, canvas.canvasy(0) + offset) / max(1, scroll.body.winfo_reqheight()))


def arrange_studio(app, event=None):
    columns = app.studio_columns
    width = event.width if event is not None else columns.winfo_width()
    if event is not None and getattr(app, '_studio_columns_width', None) == width:
        return
    app._studio_columns_width = width
    if not app.embedded:
        app.arrange_studio_header()
    scale = display_scale(columns)
    overview_width = max(round(270 * scale), ui_font(columns, 12).measure('练习数据     已检查') + round(82 * scale))
    model_controls = (app.tools_button, app.model_button, app.use_model_button)
    form_width = max(round(595 * scale),
                     sum(button.winfo_reqwidth() + round(8 * scale) for button in model_controls) + round(48 * scale))
    if app.dataset_panel.winfo_manager():
        form_width = max(form_width, round(740 * scale))
    column_gap = round(16 * scale)
    stacked = width < form_width + overview_width + column_gap
    layout = stacked, overview_width
    if getattr(app, 'studio_layout', None) == layout:
        return
    app.studio_layout = layout
    columns.columnconfigure(0, weight=1)
    columns.columnconfigure(1, weight=0, minsize=0 if stacked else overview_width)
    app.studio_form.grid(row=0, column=0, sticky='new', padx=0 if stacked else (0, column_gap))
    app.studio_overview.grid(row=int(stacked), column=int(not stacked), sticky='new')
    app.studio_overview.configure(width=overview_width if not stacked else 1)


def refresh_studio(app, *, tools_ready=None, model_ready=None):
    if tools_ready is not None:
        app.studio_tools_ready = tools_ready
    if model_ready is not None:
        app.studio_model_ready = model_ready
    if not hasattr(app, 'studio_tools_ready'):
        app.studio_tools_ready = extension.training_python() is not None
    if not hasattr(app, 'studio_model_ready'):
        app.studio_model_ready = app.model_ready()

    c = app.colors
    tools = app.studio_tools_ready
    model = app.studio_model_ready
    selected = model and app.trainer_model.get() == 'legacy-training-model'
    checked = bool(app.checked_dataset and app.dataset.get() == app.checked_dataset)
    show_start = tools and selected and not (app.busy or app.host_busy)
    show_prepare = not (tools and selected) and not (app.busy or app.host_busy)
    if show_prepare:
        caption = '准备训练工具' if not tools else '选择基础模型'
        if app.prepare_next.cget('text') != caption:
            app.prepare_next.configure(text=caption)
        if not app.prepare_next.winfo_manager():
            app.prepare_next.pack(side='top', fill='x', pady=(14, 0))
    elif app.prepare_next.winfo_manager():
        app.prepare_next.pack_forget()
    if show_start != bool(app.start_button.winfo_manager()):
        if show_start:
            app.start_button.pack(side='top', fill='x', pady=(14, 0))
        else:
            app.start_button.pack_forget()
    for key, ready, text in (('tools', tools, '已就绪' if tools else '待安装'),
                             ('model', selected, '已选择' if selected else '待选择' if model else '待下载'),
                             ('data', checked, '已检查' if checked else '待检查')):
        color = c['success'] if ready else c['muted']
        badge = app.studio_checks[key]
        if (badge.cget('text'), badge.cget('fg')) != (text, color):
            badge.configure(text=text, fg=color)
        image = app.studio_check_icons[key]
        symbol = 'check' if ready else 'clock'
        if (image.cget('icon'), image.cget('color')) != (symbol, color):
            image.configure(icon=symbol, color=color)

    phase = app.phase.get()
    if app.busy:
        if app.cancel_event.is_set():
            state, detail = '正在停止', ''
            icon = 'stop'
        elif app.current_job == 'training':
            state = '训练中'
            detail = '正在检查数据并准备模型。' if phase == '等待开始' else phase
            icon = 'play'
        else:
            state, detail = '任务进行中', ''
            icon = 'clock'
        color = c['accent']
    elif phase.startswith('训练已结束'):
        state, _, detail = phase.partition(' · ')
        color = c['success'] if detail == '验收通过' else c['muted']
        icon = 'check' if detail == '验收通过' else 'eye'
    elif phase in ('已停止', '本次任务未完成', '已安全停止'):
        state, detail, color = phase, '', c['muted']
        icon = 'stop'
    elif tools and selected:
        state = '可开始训练'
        detail = ''
        color = c['success']
        icon = 'check'
    else:
        state, detail, color = '待准备', '', c['muted']
        icon = 'clock'
    if (app.studio_state.cget('text'), app.studio_state.cget('fg')) != (state, color):
        app.studio_state.configure(text=state, fg=color)
    if (app.studio_state_icon.cget('icon'), app.studio_state_icon.cget('color')) != (icon, color):
        app.studio_state_icon.configure(icon=icon, color=color)
    if app.studio_phase.cget('text') != detail:
        app.studio_phase.configure(text=detail)
        if detail and not app.studio_phase.winfo_manager():
            app.studio_phase.pack(fill='x', after=app.studio_state_group)
        elif not detail:
            app.studio_phase.pack_forget()


def set_log_visible(app, visible):
    if visible:
        app.log_card.pack(fill='x', pady=(0, 10))
        app.log_wrapper.pack(fill='x')
        app.log.see('end')
    else:
        app.log_wrapper.pack_forget()
    app.log_button.configure(text='收起' if visible else '展开', icon='chevron_up' if visible else 'chevron_down')


def toggle_log(app):
    set_log_visible(app, not app.log_wrapper.winfo_manager())
