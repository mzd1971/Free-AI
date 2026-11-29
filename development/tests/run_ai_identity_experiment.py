"""Exercise persistent AI identity through the native client and an installed local model.

Uses isolated data under development/experiments; never touches the user's memories.
"""
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / 'development/experiments' / ('identity-' + uuid.uuid4().hex)
FOLDER.mkdir(parents=True)
os.environ['AI_TRAINING_DATA'] = str(FOLDER / 'data')
sys.path.insert(0, str(ROOT))

import tkinter as tk
from capability_manager import PackageManager
from client_app import ClientApp
from local_runtime import LocalRuntime
import qwen_chat


def main():
    model_id = 'text-deepseek-r1-1-5b'
    report = {'success': False, 'model': model_id, 'checks': {}, 'turns': []}
    errors, generations = [], []
    app = root = None
    started = time.monotonic()

    def open_app():
        nonlocal app, root
        root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = lambda kind, error, trace: errors.append(str(error))
        app = ClientApp(root)
        app.memory_automation.dispose()
        app.manager = PackageManager(root=ROOT / 'models')
        app.backend, app.selected_model = 'local', model_id
        app.context.set('阅读长文 · 16K')
        qwen_chat._runtime = LocalRuntime(manager=app.manager)
        original = qwen_chat._runtime.generate

        def capture(prompt, history, **kwargs):
            row = {'prompt': prompt, 'history': list(history or ()),
                   'background': kwargs.get('background_context', '')}
            generations.append(row)
            row['answer'] = original(prompt, history, **kwargs)
            return row['answer']

        qwen_chat._runtime.generate = capture

    def send(message):
        app.project.assistant_enabled.set(False)
        app.input.delete('1.0', 'end')
        app.input.insert('1.0', message)
        index = len(generations)
        turn_start = time.monotonic()
        app.send_chat()
        deadline = turn_start + 240
        while app.busy and time.monotonic() < deadline:
            root.update()
            if errors:
                raise AssertionError(errors)
            time.sleep(.015)
        if app.busy:
            raise TimeoutError('本地生成超过四分钟')
        if len(generations) == index:
            raise AssertionError('没有启动真实模型：' + app.status.get())
        row = {'question': message, 'answer': app.last_answer, 'session_id': app.session_id,
               'agent_id': app.ai_id, 'seconds': round(time.monotonic() - turn_start, 2),
               'generation': generations[index]}
        report['turns'].append(row)
        print(json.dumps({key: row[key] for key in ('question', 'answer', 'seconds')}, ensure_ascii=False), flush=True)
        return row

    try:
        open_app()
        first = app.sessions.create_ai('小舟', '你和用户一起探索生活里的问题。用中文，简洁回答。')
        second = app.sessions.create_ai('小岚', '你和用户一起探索生活里的问题。用中文，简洁回答。')
        app.select_ai(first['id'])
        app.memories.read_enabled.set(True)
        app.memories.auto_enabled.set(True)
        initial = send('我们给一起设计的读书角取名为蓝芽731，书架第一层用来放科幻小说。请用一句话复述这个约定。')
        experiences = [r for r in app.personal_memory.list(agent_id=first['id']) if r['kind'] == 'experience']
        report['experiences'] = experiences
        report['checks']['saved_real_exchange'] = bool(experiences) and all(
            not r['verified'] and '蓝芽731' in r['content'] and r['origin'] == 'shared_experience' for r in experiences)
        # Restrict recall to shared experiences so extraction cannot accidentally make this pass.
        for row in app.personal_memory.list(agent_id=first['id']):
            if row['kind'] != 'experience':
                app.personal_memory.set_status(row['id'], 'disabled')
        app.new_conversation()
        recall_question = '我们给读书角起了什么名字，第一层放什么？只回答这两个约定。'
        recalled = send(recall_question)
        compact = re.sub(r'\s+', '', recalled['answer'])
        report['checks']['new_chat_recalls_both'] = '蓝芽731' in compact and '科幻' in compact
        report['checks']['fresh_history_uses_saved_context'] = (
            initial['session_id'] != recalled['session_id'] and not recalled['generation']['history']
            and recalled['generation']['prompt'] == recall_question
            and '蓝芽731' in recalled['generation']['background'])
        app.close()
        open_app()
        report['checks']['identity_survives_restart'] = app.ai_id == first['id']
        app.new_conversation()
        resumed = send('我想继续布置上次的读书角。请先复述我们定下的名字和第一层的用途。')
        compact = re.sub(r'\s+', '', resumed['answer'])
        report['checks']['restart_recalls_both'] = '蓝芽731' in compact and '科幻' in compact
        app.memories.show()
        app.memories._switch_view('experiences')
        target = next(i for i, r in enumerate(app.memories.rows) if r['id'] == experiences[0]['id'])
        app.memories.listbox.selection_clear(0, 'end')
        app.memories.listbox.selection_set(target)
        app.memories.select()
        app.memories.conversation_button.invoke()
        report['checks']['return_to_original_conversation'] = app.session_id == initial['session_id']
        app.memories.toggle()
        app.select_ai(second['id'])
        isolated = send(recall_question)
        report['checks']['other_ai_does_not_receive_history'] = (
            not isolated['generation']['history'] and '蓝芽731' not in isolated['generation']['background']
            and '小舟' not in isolated['generation']['background'])
        report['checks']['other_ai_does_not_recall_secret'] = '蓝芽731' not in re.sub(r'\s+', '', isolated['answer'])
        report['checks']['other_ai_acknowledges_missing_record'] = '暂未找到相关记录' in isolated['answer']
        report['checks']['recall_question_not_saved_as_new_experience'] = not any(
            r['kind'] == 'experience' for r in app.personal_memory.list(agent_id=second['id']))
        app.sessions.update_ai(first['id'], '舟舟', first['description'])
        app.select_ai(first['id'])
        report['checks']['rename_keeps_identity_and_memory'] = (
            app.ai_profile['name'] == '舟舟'
            and app.personal_memory.get(experiences[0]['id'])['agent_id'] == first['id'])
        report['checks']['callbacks_clean'] = not errors
        report['success'] = all(report['checks'].values())
    except Exception as error:
        report['error'] = type(error).__name__ + ': ' + str(error)
    finally:
        if app and not app._closing:
            app.generation_cancel.set()
            deadline = time.monotonic() + 15
            while app.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            app.close()
        report['elapsed_seconds'] = round(time.monotonic() - started, 2)
        (FOLDER / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'success': report['success'], 'checks': report['checks'],
            'error': report.get('error'), 'report': str(FOLDER / 'report.json')}, ensure_ascii=False), flush=True)
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
