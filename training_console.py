"""Dataset library, local GGUF quantization, and model inventory for the trainer."""
import json
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, simpledialog, ttk

from training_desktop import FILES
from training_quantization import FORMATS, quantize_model
from ui_kit import label

DATA_SOURCES = ('全部来源', '本地文件夹', 'Hugging Face', '内置样例')


def create_dataset(root, name):
    from pathlib import PureWindowsPath
    name = name.strip()
    if (not name or len(name) > 80 or name in ('.', '..') or name.startswith('.') or name.endswith('.')
            or name.casefold() in ('huggingface', 'teaching') or PureWindowsPath(name).is_reserved()
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)):
        raise ValueError('请使用 1 至 80 字的普通文件夹名称，避免保留名称和路径符号。')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.mkdir(exist_ok=False)
    created = []
    try:
        for filename in FILES:
            item = path / filename
            item.touch(exist_ok=False)
            created.append(item)
    except OSError:
        for item in created:
            item.unlink(missing_ok=True)
        path.rmdir()
        raise
    return path


def dataset_rows(root, current, saved):
    root = Path(root)
    candidates = [Path(p) for p in [current, *(saved if isinstance(saved, list) else [])] if isinstance(p, str) and p]
    for parent in (root, root / 'huggingface'):
        if parent.is_dir():
            candidates.extend(sorted((p for p in parent.iterdir() if not p.name.startswith('.')), key=lambda p: p.name))
    found = {}
    for path in candidates:
        try:
            if not path.is_dir():
                continue
            path = path.resolve()
            if path in found:
                continue
            count = sum((path / filename).is_file() for filename in FILES)
            if not count:
                continue
            report = path / 'hf_import.json'
            name, source = path.name, '内置样例' if path == (root / 'teaching').resolve() else '本地文件夹'
            if report.is_file():
                source = 'Hugging Face'
                try:
                    if report.stat().st_size <= 64 * 1024:
                        metadata = json.loads(report.read_text(encoding='utf-8'))
                        info = metadata.get('source') if isinstance(metadata, dict) else None
                        if isinstance(info, dict) and isinstance(info.get('id'), str):
                            name = info['id']
                except (OSError, ValueError, RecursionError):
                    pass  # The JSONL splits can still be used without their source receipt.
            found[path] = (name, source, count, path)
        except (OSError, ValueError):
            continue
    return sorted(found.values(), key=lambda entry: entry[0].casefold())


def page_intro(app, page, title, detail):
    label(page, title, size=22, bold=True).pack(anchor='w')
    app.wrap_label(page, detail, size=11, color=app.colors['muted']).pack(fill='x', pady=(3, 16))


def table(app, box, columns, height=6):
    tree = app.tree(box, columns=[key for key, *_ in columns], show='headings', selectmode='browse', height=height)
    for key, text, width in columns:
        tree.heading(key, text=text)
        tree.column(key, width=width, minwidth=55, stretch=key == columns[0][0])
    return tree


def selected(tree, rows):
    keys = tree.selection()
    return rows.get(keys[0]) if keys else None


class DatasetLibrary:
    def __init__(self, app, page):
        self.app = app
        self.entries = []
        self.rows = {}
        page_intro(app, page, '数据管理', '管理用于模型调优的练习题和检查题，按来源或名称查找本机的数据集。')
        box = app.card(page, '我的数据集', icon='folder')
        actions = app.button_row(box)
        actions.pack(fill='x')
        app.button(actions, '创建数据集', self.create, icon='plus', variant='primary')
        app.button(actions, '添加本地数据集', self.add, icon='folder')
        app.button(actions, '导入在线数据', self.online, icon='globe')
        app.button(actions, '刷新', self.refresh, icon='refresh', variant='ghost')
        filters = app.button_row(box)
        filters.pack(fill='x', pady=(9, 7))
        self.source = tk.StringVar(page, DATA_SOURCES[0])
        ttk.Combobox(filters, textvariable=self.source, values=DATA_SOURCES, state='readonly',
                     width=14, style='Studio.TCombobox')
        label(filters, '搜索', size=10, color=app.colors['muted'])
        self.query = tk.StringVar(page)
        ttk.Entry(filters, textvariable=self.query, width=24, style='Studio.TEntry')
        self.tree = table(app, box, [('name', '数据集名称', 300), ('source', '来源', 135), ('splits', '分区文件', 100)])
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.describe())
        self.tree.bind('<Double-1>', lambda _: self.use())
        self.notice = tk.StringVar(page)
        app.wrap_label(box, textvariable=self.notice, size=10, color=app.colors['muted']).pack(fill='x', pady=(5, 8))
        row = app.button_row(box)
        row.pack(fill='x')
        app.button(row, '用于模型调优', self.use, variant='accent', icon='play')
        app.button(row, '预览样本', lambda: self.use(preview=True), icon='eye')
        app.button(row, '打开数据文件夹', self.open_folder, icon='folder', variant='ghost')
        for var in (self.source, self.query):
            app.trace_write(var, lambda *_: self.filter())

    def refresh(self):
        from trainer_app import ARTIFACTS
        try:
            self.entries = dataset_rows(ARTIFACTS / 'datasets', self.app.dataset.get(),
                                        self.app.settings.get('trainer_dataset_library', []))
            self.filter()
        except OSError as exc:
            self.notice.set('无法读取数据目录 · ' + str(exc))

    def filter(self):
        old = selected(self.tree, self.rows)
        term = self.query.get().strip().casefold()
        rows = [r for r in self.entries if self.source.get() in ('全部来源', r[1])
                and (term in r[0].casefold() or term in str(r[3]).casefold())]
        self.tree.delete(*self.tree.get_children())
        self.rows = {str(i): row for i, row in enumerate(rows)}
        for key, (name, source, count, path) in self.rows.items():
            self.tree.insert('', 'end', iid=key, values=(name, source, f'{count} / {len(FILES)}'))
        if rows:
            key = next((k for k, r in self.rows.items() if old and r[3] == old[3]), '0')
            self.tree.selection_set(key)
        self.describe()

    def describe(self):
        item = selected(self.tree, self.rows)
        self.notice.set(f'共 {len(self.rows)} 个数据集 · {item[3]}' if item else
                        '没有符合条件的数据集。可修改搜索条件，或添加含训练分区的文件夹。')

    def create(self):
        from trainer_app import ARTIFACTS
        name = simpledialog.askstring('创建数据集', '数据集名称', parent=self.app.root)
        if name is None:
            return
        try:
            path = create_dataset(ARTIFACTS / 'datasets', name)
        except FileExistsError:
            self.notice.set('名称已存在，请换一个数据集名称。')
            return
        except (ValueError, OSError) as exc:
            self.notice.set(str(exc))
            return
        self.select_path(path)
        self.app.status.set('已创建四个空白 JSONL 分区。请添加练习题和检查题后再训练。')

    def add(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title='选择含训练分区的数据集目录', mustexist=True)
        if not chosen:
            return
        path = Path(chosen).resolve()
        if not any((path / name).is_file() for name in FILES):
            self.notice.set('未添加。此目录中没有训练分区文件，例如 sft_train.jsonl。')
            return
        saved = self.app.settings.get('trainer_dataset_library', [])
        saved = saved if isinstance(saved, list) else []
        self.app.settings.set('trainer_dataset_library', list(dict.fromkeys([str(path), *(s for s in saved if isinstance(s, str))])))
        self.select_path(path)

    def select_path(self, path):
        self.source.set(DATA_SOURCES[0])
        self.query.set('')
        self.refresh()
        key = next((k for k, r in self.rows.items() if r[3] == path), None)
        if key is not None:
            self.tree.selection_set(key)
            self.tree.see(key)
            self.describe()

    def open_folder(self):
        row = selected(self.tree, self.rows)
        if row is None:
            self.notice.set('请先选择一个数据集。')
        elif row[3].is_dir():
            os.startfile(row[3])
        else:
            self.refresh()
            self.notice.set('所选文件夹已移动，请重新添加。')

    def online(self):
        self.app.select_page(0)
        self.app.select_training_data_source('online')
        self.app.studio_steps[0].invoke()

    def use(self, preview=False):
        app = self.app
        row = selected(self.tree, self.rows)
        if row is None:
            self.notice.set('请先选择一个数据集。')
            return
        if not app._task_available():
            return
        if not row[3].is_dir():
            self.refresh()
            app.status.set('所选文件夹已移动，请重新添加。')
            return
        if str(row[3]) != app.dataset.get():
            app.dataset.set(str(row[3]))
        app.select_page(0)
        app.select_training_data_source('local')
        app.studio_steps[0].invoke()
        if preview:
            if app.local_dataset_preview.winfo_manager():
                app.local_dataset_preview.load()
            else:
                app.local_dataset_preview.toggle()


class CompressionPage:
    def __init__(self, app, page):
        self.app = app
        page_intro(app, page, '模型压缩', '在本机量化 GGUF 基础模型。量化会降低权重精度，源文件会保留。')
        box = app.card(page, '创建量化任务', icon='settings')
        self.source, self.fmt = tk.StringVar(page), tk.StringVar(page, FORMATS[0])
        label(box, '1   选择模型文件', size=12, bold=True).pack(anchor='w')
        app.wrap_label(box, '使用 F16、BF16 或 F32 的 GGUF 基础模型。LoRA 补丁、分片及已经量化的模型不适用于此流程。',
                       size=10, color=app.colors['muted']).pack(fill='x', pady=(2, 4))
        field = app.frame(box, app.colors['surface'])
        field.pack(fill='x')
        app.button(field, '浏览', self.pick, icon='folder').pack_configure(side='right', padx=(8, 0))
        ttk.Entry(field, textvariable=self.source, style='Studio.TEntry').pack(side='left', fill='x', expand=True)
        label(box, '2   选择量化精度', size=12, bold=True).pack(anchor='w', pady=(14, 5))
        ttk.Combobox(box, state='readonly', values=FORMATS, textvariable=self.fmt,
                     style='Studio.TCombobox', width=15).pack(anchor='w')
        app.wrap_label(box, 'Q4_K_M 文件较小，Q5_K_M 兼顾体积与精度，Q8_0 保留较高精度。',
                       size=10, color=app.colors['muted']).pack(fill='x', pady=(3, 12))
        row = app.button_row(box)
        row.pack(fill='x')
        app.button(row, '开始压缩', self.run, icon='play', variant='primary')
        app.button(row, '准备量化组件', self.install, icon='download')
        self.notice = tk.StringVar(page, '生成的 GGUF 文件可在「我的模型」中查看。')
        app.wrap_label(box, textvariable=self.notice, size=11, color=app.colors['muted']).pack(fill='x', pady=(9, 0))

    def pick(self):
        path = filedialog.askopenfilename(parent=self.app.root, title='选择高精度 GGUF 基础模型',
                                          filetypes=[('GGUF 模型', '*.gguf')])
        if path:
            self.source.set(path)

    def install(self):
        app = self.app
        app.submit('正在准备 llama.cpp 量化组件',
                   lambda: app.manager.install('engine-cpu', cancel_event=app.cancel_event),
                   lambda _: self.notice.set('量化组件已就绪。'), kind='quantizer-install', cancellable=True)

    def run(self):
        from trainer_app import ARTIFACTS
        app = self.app
        source, fmt = self.source.get().strip(), self.fmt.get()
        if not source:
            self.notice.set('请先选择要压缩的 GGUF 文件。')
            return

        def work():
            if not app.manager.ready('engine-cpu'):
                raise ValueError('请先点击「准备量化组件」下载 llama.cpp。')
            tool = app.manager.asset_path('engine-cpu').with_name('llama-quantize.exe')
            return quantize_model(tool, source, fmt, ARTIFACTS / 'quantized', app.cancel_event)

        def done(result):
            path, before, after = result
            self.notice.set(f'已生成 {path.name} · {before / 2**20:.1f} → {after / 2**20:.1f} MiB\n{path}')
            app.status.set('量化任务已完成。')

        if app.submit('正在量化 GGUF 模型', work, done, kind='quantization', cancellable=True):
            self.notice.set('正在处理模型。可通过底部的「停止任务」取消。')


class ModelsPage:
    def __init__(self, app, page):
        self.app, self.rows = app, {}
        page_intro(app, page, '我的模型', '查看本机已安装的模型、通过评测并发布的调优成果，以及本地量化输出。')
        box = app.card(page, '本地模型', icon='memory')
        row = app.button_row(box)
        row.pack(fill='x')
        app.button(row, '刷新列表', self.refresh, icon='refresh')
        app.button(row, '发布调优成果', lambda: app.select_page(1), icon='plus', variant='primary')
        self.tree = table(app, box, [('name', '模型名称', 340), ('kind', '类型', 140)])
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.describe())
        self.notice = tk.StringVar(page)
        app.wrap_label(box, textvariable=self.notice, size=10, color=app.colors['muted']).pack(fill='x', pady=7)
        app.button(box, '打开所在文件夹', self.open_folder, icon='folder')

    def refresh(self):
        from trainer_app import ARTIFACTS, ROOT
        app = self.app
        if app.busy or app.host_busy:
            self.notice.set('当前任务结束后可刷新模型列表。')
            return
        def work():
            manager = app.manager
            manager.refresh_trained_models()
            result = []
            for key, spec in manager.catalog.items():
                if spec.get('kind') != 'model' and key != 'legacy-training-model':
                    continue
                if app.cancel_event.is_set():
                    raise InterruptedError('已停止读取模型。')
                if manager.ready(key):
                    kind = '训练成果' if spec.get('local_training') else '基础训练模型' if key == 'legacy-training-model' else '对话模型'
                    result.append((spec.get('title', key), kind, manager.asset_path(key)))
            bundled = ROOT / 'models' / 'Qwen3-0.6B' / 'model.safetensors'
            if bundled.is_file():
                result.append(('Qwen3-0.6B · 随附权重', '基础训练模型', bundled))
            for path in sorted((ARTIFACTS / 'quantized').glob('*.gguf')):
                if path.is_file():
                    result.append((path.name, '量化输出', path))
            return result

        def done(rows):
            self.rows = {str(i): item for i, item in enumerate(rows)}
            self.tree.delete(*self.tree.get_children())
            for key, (name, kind, _) in self.rows.items():
                self.tree.insert('', 'end', iid=key, values=(name, kind))
            if rows:
                self.tree.selection_set('0')
            self.describe()
        app.submit('正在读取本地模型', work, done, kind='model-inventory', cancellable=True)

    def describe(self):
        row = selected(self.tree, self.rows)
        self.notice.set(str(row[2]) if row else '暂无已安装模型。可前往模型调优准备基础模型，或在模型评测中发布通过验收的成果。')

    def open_folder(self):
        row = selected(self.tree, self.rows)
        if row and row[2].exists():
            os.startfile(row[2].parent)
        elif row:
            self.notice.set('模型文件已移动，请刷新列表。')
