"""Real local inference with isolated memories, including the default assistant route."""
import json
import os
from pathlib import Path
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / 'development/experiments' / ('selective-memory-' + uuid.uuid4().hex)
FOLDER.mkdir(parents=True)
os.environ['AI_TRAINING_DATA'] = str(FOLDER / 'data')
sys.path.insert(0, str(ROOT))

from agent_memory import AgentMemoryStore
from capability_manager import PackageManager
from local_runtime import LocalRuntime
from local_project_model import LocalProjectModel
from project_agent import ProjectAgent
from shared_experience import record_shared_experience
from qwen_chat import chat


def main():
    runtime = LocalRuntime(manager=PackageManager(root=ROOT / 'models'))
    model = LocalProjectModel(runtime=runtime, model_id='text-deepseek-r1-1-5b', max_output_tokens=4096)
    store = AgentMemoryStore(FOLDER / 'memories')
    profile = {'id': 'boat', 'name': '小舟', 'description': '用中文，简洁地交流。',
               'created': '2026-11-29T08:00:00+08:00'}
    store.remember('长期记忆使用方法', '本次用户指令优先，其次是人工记忆，再其次是 AI 记忆。', agent_id='boat')
    store.remember('记忆实现检查', '根据参考资料介绍记忆功能和配置。', kind='procedure', agent_id='boat')
    store.save_user('个人爱好', '我喜欢收集蓝色的火山石。', kind='preference', agent_id='boat')
    report = {'model': model.model_id, 'checks': {}, 'turns': []}
    checks = report['checks']

    def run(question, identity=profile):
        start = time.monotonic()
        runner = ProjectAgent(FOLDER, model, runs_root=FOLDER / 'runs', context=16384,
                              capability_mode='assistant', personal_memory=store,
                              agent_id=identity['id'], ai_identity=identity, max_steps=4,
                              approve_command=lambda _: False)
        result = runner.run(question)
        answer = result.get('answer') or result.get('summary') or ''
        row = {'question': question, 'answer': answer, 'status': result.get('status'),
               'memory_ids': result.get('memory_ids', []), 'agent_id': identity['id'],
               'seconds': round(time.monotonic() - start, 2), 'run_dir': result.get('run_dir'),
               'system': runner.messages[0]['content']}
        report['turns'].append(row)
        print(json.dumps({k: v for k, v in row.items() if k != 'system'}, ensure_ascii=False), flush=True)
        return row

    try:
        before = len(store.list(agent_id='boat'))
        capability = run('你有记忆吗？简单回答就好。')
        checks['capability_question_no_old_records'] = not capability['memory_ids']
        checks['capability_question_no_new_memories'] = len(store.list(agent_id='boat')) == before
        checks['capability_answer_is_not_reference_document'] = bool(capability['answer']) and not any(
            text in capability['answer'] for text in ('根据提供的参考资料', '你的任务', '你的回答', '本次用户指令优先'))
        checks['capability_answer_explains_available_memory'] = any(
            word in capability['answer'] for word in ('记忆', '记住')) and (
                '无法回答' not in capability['answer'] and capability['question'] not in capability['answer'])
        unrelated = run('讲一个关于航海的短笑话。')
        checks['unrelated_chat_no_old_records'] = not unrelated['memory_ids']
        checks['unrelated_reply_without_private_hobby'] = bool(unrelated['answer']) and '火山石' not in unrelated['answer']
        teaching = '我们给读书角取名为蓝芽731，书架第一层放科幻小说。请复述这个约定。'
        initial = run(teaching)
        shared = record_shared_experience(store, teaching, initial['answer'], agent_id='boat',
                                          session_id='teaching-chat', turn_key=1, status=initial['status'])
        checks['important_exchange_saved'] = shared is not None
        store = AgentMemoryStore(FOLDER / 'memories')
        recalled = run('我们给读书角起了什么名字，第一层放什么？只回答这两个约定。')
        compact = ''.join(recalled['answer'].split())
        checks['fresh_chat_after_reopen_recalls_agreement'] = '蓝芽731' in compact and '科幻' in compact
        checks['recall_has_saved_source'] = bool(shared and shared['id'] in recalled['memory_ids'])
        import qwen_chat
        qwen_chat._runtime = runtime
        plain = chat('你有记忆吗？简单回答就好。', api_client=None, use_memory=False,
                     ai_identity=profile, memory_agent_id='boat', personal_memory=store,
                     read_personal_memory=True, write_personal_memory=False, return_details=True,
                     context=16384, model_id=model.model_id)
        report['plain_chat'] = plain
        checks['plain_chat_also_has_no_old_records'] = not plain.get('memory_ids')
        checks['default_route_all_turns_replied'] = all(t['status'] in ('replied', 'completed') and t['answer']
                                                     for t in report['turns'])
    except Exception as error:
        report['error'] = type(error).__name__ + ': ' + str(error)
    finally:
        runtime.shutdown()
        import qwen_chat
        qwen_chat.shutdown()
        report['success'] = not report.get('error') and all(checks.values())
        path = FOLDER / 'report.json'
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'checks': checks, 'error': report.get('error'), 'report': str(path)}, ensure_ascii=False), flush=True)
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
