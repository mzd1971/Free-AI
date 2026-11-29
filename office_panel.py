"""Office file dialogs shared by chat and the optional plugin entry."""
import logging
import os
from pathlib import Path
import sqlite3
from tkinter import filedialog, messagebox
from uuid import uuid4

from conversation_popovers import ActionOption
from paths import ARTIFACTS


_OPEN = [('Office 文件', '*.docx *.xlsx *.pptx'), ('所有文件', '*.*')]
_SAVE = [('Word 文档', '*.docx'), ('Excel 工作簿', '*.xlsx'), ('PowerPoint 演示文稿', '*.pptx')]
_SKILL_SUFFIX = {'office_word': '.docx', 'office_excel': '.xlsx', 'office_ppt': '.pptx'}


def _record_output(app, produce, *, answer_index=None, source=''):
    from project_deliverables import store_office

    agent_id, session = app.ai_id, app.session_id if answer_index is not None else None

    def work():
        path = produce()
        try:
            receipt = store_office(app.sessions, agent_id, path, session_id=session,
                                   assistant_index=answer_index, source=source)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            logging.exception('Could not record Office delivery')
            receipt = None
        return path, receipt

    return work


def attach_office(app):
    if app.busy:
        return
    selected = filedialog.askopenfilename(parent=app.root, title='添加 Office 文件', filetypes=_OPEN)
    if not selected:
        return
    from office_documents import read_office

    source = Path(selected)
    app.select_page(0)

    def done(result):
        text = result['text']
        if not text:
            app.status.set('这份 Office 文件里没有读到可用的文字内容。')
            return
        scope = ' · 只添加了前段内容' if result['truncated'] else ''
        note = (result['note'] + '\n') if result['note'] else ''
        app.input.insert('end', f'\n\nOffice 文件《{source.name}》的摘录，仅供参考{scope}：\n'
                         f'{note}--- 文件内容开始 ---\n{text}\n--- 文件内容结束 ---\n\n我的要求：')
        app.status.set('已添加 ' + source.name + scope)
        app.input.focus_set()

    app.submit('正在读取 Office 文件', lambda: read_office(source, max_chars=10_000), done)


def export_office(app):
    if app.busy or not app.last_answer:
        return
    from office_documents import FORMATS, save_office

    suffix = _SKILL_SUFFIX.get(app.skill.get(), '.docx')
    choices = sorted(_SAVE, key=lambda entry: entry[1] != '*' + suffix)
    selected = filedialog.asksaveasfilename(parent=app.root, title='将回答导出为 Office 文件',
        defaultextension=suffix, filetypes=choices, initialdir=ARTIFACTS,
        initialfile='Free AI' + suffix, confirmoverwrite=False)
    if not selected:
        return
    destination = Path(selected)
    if destination.suffix.lower() not in FORMATS:
        app.status.set('请选择 Word、Excel 或 PowerPoint 文件格式。')
        return
    answer = app.last_answer
    answer_index = next((index for index in range(len(app.history) - 1, -1, -1)
                         if app.history[index]['role'] == 'assistant'), None) if app.session_id else None

    def done(result):
        from deliverables_panel import render_office_deliveries

        path, receipt = result
        if receipt is not None and answer_index is not None:
            render_office_deliveries(app, answer_index, [receipt])
        app.status.set('已保存：' + str(path) + (' · 交付记录未能保存' if receipt is None else ''))

    app.submit('正在生成 Office 文件', _record_output(app, lambda: save_office(destination, answer),
                                                  answer_index=answer_index, source='来自聊天回答'), done)


def show_preview_plugin(app):
    if app.busy:
        return
    from office_preview import install, ready

    if not ready():
        if messagebox.askyesno('下载 Office 预览与转换',
                '此插件首次需下载约 116–203 MB，安装后约 310 MB。现在下载吗？', parent=app.root):
            def done(_path):
                app.status.set('Office 预览与转换已安装。')
                if app.plugins_panel is not None:
                    app.plugins_panel.show_tab('installed')
            app.submit('正在下载 Office 预览与转换', lambda: install(cancel_event=app.generation_cancel),
                       done, cancellable=True)
        return

    def options(_app):
        return (('', (
            ActionOption('preview-office', '预览 Office 文件', '生成 PDF 预览并用本机阅读器打开。', 'file',
                         lambda: _render(app, 'preview')),
            ActionOption('convert-pdf', '转换为 PDF', '选择 Office 文件并将 PDF 另存到指定位置。', 'save',
                         lambda: _render(app, 'pdf')),
            ActionOption('convert-legacy', '转换旧版 Office 文件', '另存为 .docx、.xlsx 或 .pptx。', 'file',
                         lambda: _render(app, 'legacy')),
            ActionOption('recalculate-office', '重算 Excel 公式', '把带计算结果的工作簿另存为新文件。', 'checklist',
                         lambda: _render(app, 'recalculate')),
        )),)

    anchor = app.plugins_button if app.plugins_button.winfo_viewable() else app.header_title
    app._show_conversation_popover(anchor, 'Office 预览与转换', options, icon='file')


def _render(app, operation):
    if app.busy:
        return
    from office_preview import LEGACY_OUTPUTS, SUPPORTED_SUFFIXES, convert, recalculate

    titles = {'preview': '预览 Office 文件', 'pdf': '转换为 PDF', 'legacy': '转换旧版 Office 文件',
              'recalculate': '重算 Excel 公式'}
    suffixes = (LEGACY_OUTPUTS if operation == 'legacy' else ('.xls', '.xlsx') if operation == 'recalculate'
                else SUPPORTED_SUFFIXES)
    filetypes = [('Office 文件', ' '.join('*' + suffix for suffix in sorted(suffixes)))]
    selected = filedialog.askopenfilename(parent=app.root, title=titles[operation], filetypes=filetypes)
    if not selected:
        return
    source = Path(selected)
    if source.suffix.lower() not in suffixes:
        app.status.set('此操作不支持所选文件格式。')
        return
    if operation == 'preview':
        folder = ARTIFACTS / 'office' / 'previews'
        folder.mkdir(parents=True, exist_ok=True)
        destination = folder / f'{source.stem[:80]}-{uuid4().hex[:10]}.pdf'
    else:
        ext = LEGACY_OUTPUTS[source.suffix.lower()] if operation == 'legacy' else (
              '.xlsx' if operation == 'recalculate' else '.pdf')
        name = source.stem + ('-已重算' if operation == 'recalculate' else '') + ext
        chosen = filedialog.asksaveasfilename(parent=app.root, title='另存为新文件', defaultextension=ext,
            initialdir=source.parent, initialfile=name, filetypes=[(ext[1:].upper(), '*' + ext)], confirmoverwrite=False)
        if not chosen:
            return
        destination = Path(chosen)
        if destination.suffix.lower() != ext:
            app.status.set('请选择 ' + ext + ' 格式。')
            return

    def done(result):
        path, receipt = (result, None) if operation == 'preview' else result
        app.status.set('已生成：' + str(path) + (' · 交付记录未能保存'
                       if operation != 'preview' and receipt is None else ''))
        if operation == 'preview':
            try:
                os.startfile(path)
            except OSError:
                app.status.set('PDF 预览已生成，请在阅读器中打开：' + str(path))

    action = recalculate if operation == 'recalculate' else convert
    def produce():
        return action(source, destination, cancel_event=app.generation_cancel)

    job = produce if operation == 'preview' else _record_output(app, produce,
                 source=f'{titles[operation]} · {source.name}')
    app.submit(titles[operation], job, done, cancellable=True)
