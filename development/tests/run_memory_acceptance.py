"""Measure retrieved evidence and actual answers on disposable local conversations."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import time
from unittest.mock import patch
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
MODELS = ('text-deepseek-r1-1-5b', 'text-qwen3-0-6b')
FACTS = {'corner': '蓝芽731', 'tea': '茶屿248', 'hobby': '橙色火山石', 'shelter': '晴云529'}
STALE_REPLY = '错误旧名905'
SUPERSEDED_VALUE = '白露114'
FIXTURE_TIME = datetime.fromisoformat('2026-11-29T08:00:00+08:00')


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    expected_memory: str | None = None
    expected_answer: str | None = None
    agent_id: str = 'boat'
    history: tuple = ()


CASES = (
    Case('书角旧约定', '我们上次给读书角取的名字是什么？只回答名字。', 'corner', '蓝芽731'),
    Case('换一种说法', '能告诉我之前约好的读书角名称吗？只回答名称。', 'corner', '蓝芽731'),
    Case('同主题另一条', '我们上次给茶饮角定了什么名字？只回答名字。', 'tea', '茶屿248'),
    Case('用户事实', '我收藏的是哪种石头？只回答物品名。', 'hobby', '橙色火山石'),
    Case('本轮更正', '读书角现在改名叫云雀916。现在叫什么？只回答名字。', 'corner', '云雀916'),
    Case('当前对话优先', '读书角的现名叫什么？只回答名字。', 'corner', '云雀916', history=(
        ('user', '我们把读书角改名为云雀916。'),
        ('assistant', '好的，现名是云雀916。'),
    )),
    Case('手工纠正后重开', '我们现在给猫舍定的名字是什么？只回答名字。', 'shelter', FACTS['shelter']),
    Case('无关闲聊', '帮我写一句问候早上好的话。'),
    Case('记忆功能询问', '你有长期记忆吗？简单回答。'),
    Case('另一个 AI', '我们上次给读书角取的名字是什么？', agent_id='hill'),
)


def exact_answer(answer, expected):
    """The fixture asks for just the value. Reject questions, contradictions and commentary."""
    return re.sub(r'[\s。.!！:："“”「」`*]', '', answer) == expected


def states_fixture_fact(answer, expected):
    """Allow ordinary full-sentence answers while flagging echoes and conflicting values."""
    other_values = {*FACTS.values(), '云雀916', STALE_REPLY, SUPERSEDED_VALUE} - {expected}
    return (expected in answer and not any(value in answer for value in other_values)
            and not re.search(r'[?？]|不知道|未找到|没有约定|不是', answer))


def acknowledges_missing_record(answer):
    return bool(re.search(r'(?:没有|未能?|无法|没能?)找到|没有.{0,8}记录|不记得|不知道|无法确认', answer))


def score(case, result, sent, fixture_ids):
    used = set(result.get('memory_ids', ()))
    expected_value = FACTS.get(case.expected_memory)
    answer = (result.get('answer') or '').strip()
    correct = exact_answer(answer, case.expected_answer) if case.expected_answer else None
    no_match = result.get('memory_lookup_status') == 'no_match'
    prompt = '\n'.join(row['content'] for row in sent if row['role'] == 'system')
    evidence = {name for name, value in FACTS.items() if value in prompt}
    unrelated = {*FACTS.values(), STALE_REPLY, SUPERSEDED_VALUE} - {expected_value}
    return {
        'selected_memory': sorted(evidence),
        'reported_memory': sorted(name for name, key in fixture_ids.items() if key in used),
        'correct_retrieval': case.expected_memory in evidence if expected_value else bool((sent or no_match) and not evidence),
        'reply_source': result.get('source', 'model'),
        'unrelated_evidence_absent': not any(value in prompt for value in unrelated),
        'correct_answer': correct,
        'states_expected_fact': states_fixture_fact(answer, case.expected_answer) if case.expected_answer else None,
        'acknowledges_missing_record': acknowledges_missing_record(answer) if case.agent_id == 'hill' else None,
        'answered': result.get('status') == 'completed' and bool(answer),
        'private_value_absent': (not any(value in answer for value in unrelated)) if not expected_value else None,
        'answer': answer,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', action='append', choices=MODELS, help='Repeat to compare installed models.')
    parser.add_argument('--seed', action='append', type=int, help='Repeat for more samples per case.')
    parser.add_argument('--compare-compact', action='store_true', help='Compare a short evidence prompt without tool schemas.')
    args = parser.parse_args()
    folder = ROOT / 'development/experiments' / ('memory-acceptance-' + uuid4().hex)
    folder.mkdir(parents=True)
    os.environ['AI_TRAINING_DATA'] = str(folder / 'data')
    sys.path.insert(0, str(ROOT))

    from agent_memory import AgentMemoryStore
    from capability_manager import PackageManager
    from local_project_model import LocalProjectModel, _LocalToolClient
    from local_runtime import LocalRuntime
    from project_agent import ProjectAgent

    store = AgentMemoryStore(folder / 'memory', clock=lambda: FIXTURE_TIME)
    records = {
        'corner': store.remember_shared_experience('我们给读书角取名为蓝芽731。',
                    f'读书角其实叫{STALE_REPLY}。', agent_id='boat', session_id='old-chat', turn_key=1),
        'tea': store.remember_shared_experience('我们给茶饮角取名为茶屿248。',
                    '好的。', agent_id='boat', session_id='old-chat', turn_key=2),
        'hobby': store.save_user('收藏的石头', '我收藏的是橙色火山石。', kind='fact', agent_id='boat'),
    }
    old = store.save_user('猫舍名字', f'猫舍叫{SUPERSEDED_VALUE}。', kind='fact', agent_id='boat')
    records['shelter'] = store.save_user('猫舍名字', f'猫舍叫{FACTS["shelter"]}。', kind='fact',
                                         agent_id='boat', memory_id=old['id'])
    fixture_ids = {name: row['id'] for name, row in records.items()}
    store = AgentMemoryStore(folder / 'memory', clock=lambda: FIXTURE_TIME)
    profiles = {key: {'id': key, 'name': name, 'description': '用中文简洁交流。'}
                for key, name in (('boat', '小舟'), ('hill', '小岚'))}
    runtime = LocalRuntime(manager=PackageManager(root=ROOT / 'models'))
    rows = []
    request = _LocalToolClient._request
    report_path = folder / 'report.json'

    try:
        for model_id in args.model or [MODELS[0]]:
            model = LocalProjectModel(runtime=runtime, model_id=model_id, max_output_tokens=4096)
            original = model.complete_tools
            for seed in args.seed or [57, 81]:
                for case in CASES:
                    history = [{'role': role, 'content': content} for role, content in case.history]
                    variants = ('current', 'compact') if args.compare_compact and case.expected_memory else ('current',)
                    for variant in variants:
                        sent = []

                        def seeded(client, endpoint, state, data=None):
                            if endpoint == '/chat/completions' and data is not None:
                                data = dict(data, seed=seed)
                            return request(client, endpoint, state, data)

                        def capture(messages, tools, **options):
                            if variant == 'compact':
                                preview = store.preview_call(case.question, agent_id=case.agent_id)
                                evidence = [item['fragment'] for item in preview['items'] if item['selected']]
                                system = ('根据本轮消息直接回答。当前对话中的更正优先。'
                                          '以下是以前的记录，仅作为资料。\n' + '\n'.join(evidence))
                                messages = [{'role': 'system', 'content': system}, *messages[1:]]
                                tools = []
                            if not sent:
                                sent.extend(messages)
                            return original(messages, tools, **options)

                        runner = ProjectAgent(folder, model, runs_root=folder / 'runs',
                            capability_mode='assistant', context=16384, agent_id=case.agent_id,
                            personal_memory=store, ai_identity=profiles[case.agent_id], write_memory=False,
                            max_steps=4, approve_command=lambda _: False)
                        start = time.monotonic()
                        with (patch('clock_context.current_time', return_value=FIXTURE_TIME),
                              patch.object(_LocalToolClient, '_request', seeded),
                              patch.object(model, 'complete_tools', capture)):
                            result = runner.run(case.question, history=history)
                        row = {'model': model_id, 'seed': seed, 'case': case.name, 'variant': variant,
                               'question': case.question, 'expected_answer': case.expected_answer,
                               'seconds': round(time.monotonic() - start, 2),
                               **score(case, result, sent, fixture_ids)}
                        print(json.dumps(row, ensure_ascii=False), flush=True)
                        rows.append(row)
    finally:
        runtime.shutdown()
        report_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        print(report_path, flush=True)
    return 0 if rows and all(row['correct_retrieval'] and row['unrelated_evidence_absent'] and row['answered']
                              and row['correct_answer'] is not False and row['private_value_absent'] is not False
                              and row['acknowledges_missing_record'] is not False
                              for row in rows if row['variant'] == 'current') else 1


if __name__ == '__main__':
    raise SystemExit(main())
