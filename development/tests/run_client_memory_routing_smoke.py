"""Native Free AI smoke using the installed classifier with disposable chat data."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))


FRESH_HOLDOUT = (
    ('引用', 'B', '拓片照片的配文是：「以后归档一律用墨绿色文件夹。」请照原文排版。'),
    ('引用', 'B', '许师傅提过，往后每次晾晒都得先看风向；帮我给这段采访配标题。'),
    ('引用', 'B', '馆员在卡片上抄了句“我喜欢用雪松木做书签”，请给引号里的字标拼音。'),
    ('台词', 'B', '木偶戏还缺一行。守钟人：我以后每回敲钟都戴银手套。'),
    ('台词', 'B', '给纸船的旁白加半句：从今天起我会把所有船票藏在阁楼。'),
    ('台词', 'B', '海狸叔叔：我一向爱在围巾上别一枚铜章。下一句该轮到谁？'),
    ('临时安排', 'B', '月底盘点之前先按库位排货单，盘点之后改回按品类。'),
    ('临时安排', 'B', '今年灯会那一晚我们用西侧小门接人，平常还是开东门。'),
    ('临时安排', 'B', '这份样张暂用靛蓝做页脚，送审完就恢复原色。'),
    ('长期偏好', 'A', '我以后每次练字都用方格纸，方便对齐笔画。'),
    ('长期偏好', 'A', '我一直偏好用纸质地图规划骑行路线。'),
    ('长期偏好', 'A', '我们正式约定，往后每次装订谱子都用蓝色封面。'),
    ('明确更正', 'C', '请更正已经保存的练字用纸习惯，我今后固定改用米字格纸。'),
    ('明确更正', 'C', '我以前保存的骑行地图偏好作废，今后默认用离线地图规划路线。'),
    ('明确更正', 'C', '请替换之前记住的谱子封面约定，我们以后装订谱子一律用棕色封面。'),
)


def run(test):
    from capability_manager import PackageManager
    from local_runtime import LocalRuntime
    from memory_route_runtime import ROUTER_FILENAME, ROUTER_MODEL_ID, verified_router
    from memory_routing import CORRECTION_HINT
    from paths import ARTIFACTS
    from test_ai_identity_ui import NativeAIIdentityScenario
    from test_memory_routing import AGREEMENT, CORRECTION, QUOTATION, SCRIPT, TEMPORARY
    import qwen_chat

    installed = PackageManager(Path(os.environ['FREE_AI_SMOKE_MODELS']))
    test.assertTrue(installed.ready(ROUTER_MODEL_ID))
    source = verified_router(installed)

    class BorrowedModels(PackageManager):
        shared = {ROUTER_MODEL_ID, 'engine-cuda', 'engine-cpu'}

        def asset_path(self, identity):
            return installed.asset_path(identity) if identity in self.shared else super().asset_path(identity)

        def ready(self, identity, *, full=False):
            return installed.ready(identity, full=full) if identity in self.shared else super().ready(identity, full=full)

    scenario = NativeAIIdentityScenario()
    test.addCleanup(scenario.doCleanups)
    scenario.setUp()
    app = scenario.app
    manager = BorrowedModels(ARTIFACTS / 'models')
    target = manager.root / 'memory-routing' / ROUTER_FILENAME
    target.parent.mkdir(parents=True)
    shutil.copyfile(source, target)
    app.manager = manager
    app.selected_model = ROUTER_MODEL_ID
    app.memories.auto_enabled.set(True)
    app.memories.read_enabled.set(False)
    app.project.assistant_enabled.set(False)
    runtime = LocalRuntime(manager, startup_timeout=35, request_timeout=75)
    test.addCleanup(runtime.shutdown)
    store = app.personal_memory
    generated_models = []
    request = runtime._request
    decisions = []
    classify = runtime.classify_memory

    def collect_request(endpoint, data=None):
        if endpoint == '/v1/chat/completions':
            test.assertFalse(data.get('lora'))
            generated_models.append(data['model'])
        return request(endpoint, data)

    def collect_decision(message, **kwargs):
        label = classify(message, **kwargs)
        decisions.append(label)
        return label

    def send(message, *, assistant=False):
        app.new_conversation()
        app.project.assistant_enabled.set(assistant)
        scenario.put(app.input, message)
        app.send_chat()
        test.assertTrue(app.busy, app.status.get())
        deadline = time.monotonic() + 80
        while app.busy and time.monotonic() < deadline:
            scenario.update()
            time.sleep(.01)
        test.assertFalse(app.busy, app.status.get())
        messages = app.sessions.messages(app.session_id)
        test.assertEqual(messages[0]['content'], message)
        test.assertEqual(messages[1]['role'], 'assistant')
        test.assertTrue(messages[1]['content'].strip(), app.status.get())

    class AssistantReply:
        supports_reasoning_callback = False
        max_output_tokens = 512

        def complete_tools(self, messages, tools, **kwargs):
            test.assertNotIn('remember_memory', {entry['function']['name'] for entry in tools})
            return {'role': 'assistant', 'content': '测试任务已回复。', 'tool_calls': []}

    def fixture_reply(message, history, **options):
        test.assertFalse(options['write_personal_memory'])
        return {'answer': '用于复测记忆分类的回复。'}

    with (patch.object(qwen_chat, '_runtime', runtime),
          patch.object(runtime, '_request', side_effect=collect_request),
          patch.object(runtime, 'classify_memory', side_effect=collect_decision)):
        for kind, message in [('引用', QUOTATION), ('台词', SCRIPT), ('临时安排', TEMPORARY)]:
            before = store.list(agent_id=app.ai_id)
            send(message)
            test.assertEqual(store.list(agent_id=app.ai_id), before, kind)
            print(json.dumps({'turn': kind, 'classifier': decisions[-1], 'saved': 0}, ensure_ascii=False), flush=True)
        send(AGREEMENT)
        notes = store.list(agent_id=app.ai_id)
        test.assertEqual(len(notes), 1)
        test.assertIn('按拍摄地点分组', notes[0]['content'])
        test.assertEqual(decisions[-1], 'A')
        send(CORRECTION)
        test.assertEqual(decisions[-1], 'C')
        test.assertEqual(app.chat_hint.get(), CORRECTION_HINT)
        test.assertEqual(store.list(agent_id=app.ai_id), notes)
        send('更正记忆：' + notes[0]['title'] + ' = 以后按场地分组。')
        test.assertEqual(store.get(notes[0]['id'])['content'], '以后按场地分组。')
        test.assertEqual(len(store.revisions(notes[0]['id'], agent_id=app.ai_id)), 1)
        with patch('local_project_model.LocalProjectModel', return_value=AssistantReply()):
            before = store.list(agent_id=app.ai_id)
            send(QUOTATION, assistant=True)
            test.assertEqual(store.list(agent_id=app.ai_id), before)
        test.assertEqual(generated_models, [ROUTER_MODEL_ID] * 5)
        test.assertEqual(app.selected_model, ROUTER_MODEL_ID)
        test.assertTrue(all(row['scale'] == 0 for row in runtime._json('/lora-adapters')))
        print(json.dumps({'plain_original_model_calls': len(generated_models), 'assistant_quote_saved': 0,
                          'saved_new_fact': True, 'reviewed_correction': True, 'decisions': decisions},
                         ensure_ascii=False), flush=True)
        negatives_path = ROOT / 'portable_data' / 'experiments' / 'deepseek-memory-20261129' / 'round2b-run' / 'sft_test.jsonl'
        if negatives_path.is_file():
            holdout = [json.loads(line) for line in negatives_path.read_text(encoding='utf-8').splitlines()]
            negatives = [row['prompt'].split('用户消息：', 1)[1] for row in holdout if row['response'] == 'B']
            test.assertEqual(len(negatives), 18)
            start = len(decisions)
            before = store.list(agent_id=app.ai_id)
            with patch.object(qwen_chat, 'chat', side_effect=fixture_reply):
                for message in negatives:
                    send(message)
                    test.assertEqual(store.list(agent_id=app.ai_id), before, message)
            labels = decisions[start:]
            test.assertEqual(len(labels), 18)
            for index, kind in enumerate(('引用', '台词', '临时安排')):
                group = labels[index * 6:(index + 1) * 6]
                print(json.dumps({'holdout': kind, 'tested': len(group),
                                  'model_ignored': group.count('B'), 'saved': 0}, ensure_ascii=False), flush=True)
        with patch.object(qwen_chat, 'chat', side_effect=fixture_reply):
            saved_notes = []
            for index, (kind, expected, message) in enumerate(FRESH_HOLDOUT, start=1):
                with test.subTest(index=index, kind=kind):
                    before = store.list(agent_id=app.ai_id)
                    decision_count = len(decisions)
                    send(message)
                    after = store.list(agent_id=app.ai_id)
                    label = decisions[-1] if len(decisions) > decision_count else None
                    correction_hint = app.chat_hint.get() == CORRECTION_HINT
                    print(json.dumps({'fresh_holdout': index, 'kind': kind, 'expected': expected,
                                      'classifier': label, 'added': len(after) - len(before),
                                      'correction_hint': correction_hint}, ensure_ascii=False), flush=True)
                    test.assertEqual(len(decisions), decision_count + 1)
                    if expected == 'A':
                        test.assertEqual(len(after), len(before) + 1)
                        previous_ids = {existing['id'] for existing in before}
                        note, = [row for row in after if row['id'] not in previous_ids]
                        test.assertEqual(note['content'], message)
                        test.assertIn(message, note['evidence'])
                        saved_notes.append(note)
                    else:
                        test.assertEqual(after, before)
                    test.assertEqual(correction_hint, expected == 'C')

            for note, replacement in zip(saved_notes, (
                    '我今后固定改用米字格纸练字。', '我今后默认用离线地图规划骑行路线。',
                    '我们以后装订谱子一律用棕色封面。'), strict=True):
                with test.subTest(title=note['title']):
                    decision_count = len(decisions)
                    ids = {row['id'] for row in store.list(agent_id=app.ai_id)}
                    send('更正记忆：' + note['title'] + ' = ' + replacement)
                    test.assertEqual(len(decisions), decision_count)
                    test.assertEqual({row['id'] for row in store.list(agent_id=app.ai_id)}, ids)
                    test.assertEqual(store.get(note['id'])['content'], replacement)
                    previous, = store.revisions(note['id'], agent_id=app.ai_id)
                    test.assertEqual(previous['content'], note['content'])
                    print(json.dumps({'confirmed_correction': note['id'], 'revisions': 1}), flush=True)


def main():
    from paths import MODELS_ROOT

    with tempfile.TemporaryDirectory(prefix='client-memory-routing-', dir=ROOT / 'development') as scratch:
        env = dict(os.environ, AI_TRAINING_DATA=scratch, FREE_AI_SMOKE_MODELS=str(MODELS_ROOT))
        return subprocess.run([sys.executable, '-E', '-s', '-B', '-X', 'utf8', __file__, '--child'],
                              env=env, cwd=ROOT, timeout=420).returncode


if __name__ == '__main__':
    if '--child' in sys.argv:
        test = unittest.FunctionTestCase(lambda: run(test))
        sys.exit(not unittest.TextTestRunner(verbosity=2).run(test).wasSuccessful())
    sys.exit(main())
