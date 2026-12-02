"""Compare fresh project tasks with and without one verified experience."""

import argparse
import json
from pathlib import Path
import sys
import time
import uuid

from run_local_project_experiment import (
    CONTEXT, FIXTURE, MAX_STEPS, PYTHON, ROOT, TASK, TEST_ARGS, Experiment, hashes, run_tests,
    verify_test_output,
)

sys.path.insert(0, str(ROOT))

SEED_SOURCE = '''def total_price(price, quantity):
    if quantity < 0:
        raise ValueError('quantity must be nonnegative')
    return price * quantity
'''
SEED_TESTS = '''import unittest
from pricing import total_price

class EarlierPricingTests(unittest.TestCase):
    def test_price(self):
        self.assertEqual(total_price(6, 4), 24)

    def test_negative_quantity(self):
        with self.assertRaises(ValueError):
            total_price(6, -1)
'''
PROMPT = '请修复 pricing.py 的 total_price，尤其核对单价和数量各自的边界。改动前请先读取源文件。\n' + TASK


def write_project(project, files):
    project.mkdir()
    for filename, source in files.items():
        (project / filename).write_text(source, encoding='utf-8')


def archive_project(project, destination):
    output = project.parent.resolve(strict=True)
    if (project.resolve(strict=True) != output / 'project' or destination.exists()
            or not destination.resolve().is_relative_to(output)):
        raise RuntimeError('Refusing to move a project outside the experiment directory.')
    project.rename(destination)


def seed_experience(output, project, sessions, memory, ai_id):
    from project_experience import passed_check, review_draft, reviewed_text
    from project_verification import run_verification

    write_project(project, {**FIXTURE, 'pricing.py': SEED_SOURCE, 'test_pricing.py': SEED_TESTS})
    source_snapshot = output / 'source-project'
    check = run_verification(project, json.dumps([str(PYTHON), *TEST_ARGS]), timeout=30)
    result = {'run_dir': str(source_snapshot), 'status': 'completed', 'acceptance': check,
              'answer': '按单价乘以数量计算总价，并拒绝负数量。'}
    if not passed_check(result):
        raise RuntimeError(f'Earlier fixture failed verification: {check["status"]}')
    source_chat = sessions.create(ai_id)
    sessions.append(source_chat, 'user', '核对 pricing.py 的 total_price 和负数量处理。')
    index = sessions.append_project_reply(source_chat, result, str(project), '')
    source = sessions.project_experience_source(source_chat, index, ai_id)
    summary = '先读 pricing.py 和测试。上次确认总价用乘法，负数量应在计算前拒绝。当前参数边界以新任务的测试为准。'
    title, summary = reviewed_text('pricing.py · total_price 的验收经验', summary)
    _, _, proof = review_draft(source, check)
    record, created = memory.save_project_experience(title, proof + '\n做法：' + summary,
        agent_id=ai_id, workspace=str(project), session_id=source_chat, reply_id=source['reply_id'])
    if not created or not record['verified']:
        raise RuntimeError('The verified experience could not be saved.')
    archive_project(project, source_snapshot)
    return {'id': record['id'], 'chat': source_chat, 'reply_id': source['reply_id'],
            'checkout': str(source_snapshot), 'acceptance': check,
            'origin': 'independently verified synthetic fixture'}


def measure(experiment):
    """Count activity separately from the independent pass or fail."""
    executed = [item for item in experiment.test_results if item['status'] == 'exited']
    edits = experiment.changed
    first_edit = edits[0]['event_index'] if edits else float('inf')
    first_after_edit = next((item for item in executed if item['event_index'] > first_edit), None)
    first_failed = next((item['event_index'] for item in executed
                         if item['event_index'] > first_edit and item['returncode'] != 0), None)
    return {
        'executed_checks': len(executed),
        'extra_checks_above_required_two': max(0, len(executed) - 2),
        'first_post_edit_check_passed': (None if first_after_edit is None else
                                         verify_test_output(first_after_edit, failed=False)),
        'failed_checks_after_edit': sum(item['event_index'] > first_edit and item['returncode'] != 0
                                        for item in executed),
        'edits_after_failed_check': sum(item['event_index'] > first_failed for item in edits)
        if first_failed is not None else 0,
        'rejected_commands': sum(not item['approved'] for item in experiment.command_attempts),
        'timed_out_commands': sum(item['status'] == 'timeout' for item in experiment.test_results),
    }


def run_trial(folder, project, sessions, memory, ai_id, model, read_memory, expected_id):
    from project_agent import ProjectAgent

    folder.mkdir()
    write_project(project, FIXTURE)
    trial = Experiment(folder)
    trial.project = project
    baseline = run_tests(project)
    if not verify_test_output(baseline, failed=True):
        raise RuntimeError('Held-out fixture did not fail before the task.')
    original = hashes(project)
    chat = sessions.create(ai_id)
    sessions.append(chat, 'user', PROMPT)
    print(f'{folder.name} · 新对话 · 读取经验 {read_memory}', flush=True)
    start = time.monotonic()
    result = ProjectAgent(project, model, runs_root=folder / 'runs', approve_command=trial.approve_command,
                          on_event=trial.on_event, context=CONTEXT, max_steps=MAX_STEPS,
                          personal_memory=memory, agent_id=ai_id, read_memory=read_memory,
                          write_memory=False).run(PROMPT)
    elapsed = round(time.monotonic() - start, 2)
    sessions.append_project_reply(chat, result, str(project), '')
    verified = folder / 'independent-check'
    write_project(verified, {'test_pricing.py': FIXTURE['test_pricing.py']})
    source = project / 'pricing.py'
    if source.is_file() and not source.is_symlink():
        (verified / 'pricing.py').write_bytes(source.read_bytes())
    record = {'chat': chat, 'read_experience': read_memory, 'baseline': baseline, 'final': run_tests(verified),
              'agent_status': result['status'], 'run_dir': result['run_dir'], 'project_changes': result['changes'],
              'original_hashes': original, 'elapsed_seconds': elapsed, 'model_usage': result.get('model_usage'),
              'memory_ids': result.get('memory_ids', []), 'measurements': measure(trial),
              'check_events': trial.test_results, 'edit_events': trial.changed}
    trial.evaluate(record)
    record['expected_injection'] = record['memory_ids'] == ([expected_id] if read_memory else [])
    archive_project(project, folder / 'project')
    return record


def summarize_pairs(pairs):
    """Compare effort only among pairs with verified recall and two successful runs."""
    valid = [pair for pair in pairs if len(pair) == 2 and all(arm['expected_injection'] for arm in pair.values())]
    passed = {mode: sum(pair[mode]['success'] for pair in valid) for mode in ('baseline', 'with_experience')}
    paired_deltas = []
    for pair in valid:
        baseline, with_experience = pair['baseline'], pair['with_experience']
        if not baseline['success'] or not with_experience['success']:
            continue
        counts = ('extra_checks_above_required_two', 'failed_checks_after_edit', 'edits_after_failed_check')
        paired_deltas.append({name: with_experience['measurements'][name] - baseline['measurements'][name]
                              for name in counts})
    return {'valid_pairs': len(valid), 'passed': passed, 'with_experience_minus_baseline': paired_deltas}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--model', help='Installed local model ID. No download is performed.')
    mode.add_argument('--check-setup', action='store_true', help='Verify real checks and retrieval without inference.')
    parser.add_argument('--models', type=Path, help='Override the configured Free AI model directory.')
    parser.add_argument('--pairs', type=int, choices=range(1, 11), default=1)
    args = parser.parse_args()

    from agent_memory import AgentMemoryStore
    from app_state import Sessions
    from capability_manager import PackageManager
    from local_project_model import LocalProjectModel
    from local_runtime import LocalRuntime
    from model_catalog import is_chat_model

    if args.model:
        manager = PackageManager(root=args.models)
        if not is_chat_model(manager.catalog, args.model) or not manager.ready(args.model):
            parser.error(f'Local model {args.model!r} is not installed in the selected model directory.')

    output = ROOT / 'development' / 'experiments' / ('experience-pairs-' + uuid.uuid4().hex[:8])
    output.mkdir(parents=True)
    project = output / 'project'
    sessions = Sessions(output)
    memory = AgentMemoryStore(output / 'memory.sqlite3')
    ai = sessions.create_ai('定价项目对照助手', '')['id']
    other_ai = sessions.create_ai('隔离对照助手', '')['id']
    source = seed_experience(output, project, sessions, memory, ai)
    write_project(project, FIXTURE)
    retrieval = {}
    for name, owner, workspace in (('same', ai, project), ('other_ai', other_ai, project),
                                   ('other_project', ai, output / 'source-project')):
        retrieval[name] = memory.preview_call(PROMPT, agent_id=owner, workspace=str(workspace))['memory_ids']
    fixture = run_tests(project)
    archive_project(project, output / 'held-out-baseline')
    ready = (retrieval == {'same': [source['id']], 'other_ai': [], 'other_project': []}
             and verify_test_output(fixture, failed=True))
    report = {'model': args.model, 'ai_id': ai, 'seed': source, 'held_out_baseline': fixture,
              'retrieval': retrieval, 'setup_passed': ready, 'pairs': [],
              'scope': 'One held-out task. Setup checks alone do not measure model performance.'}
    report_path = output / 'comparison.json'
    print(f'对照报告 {report_path}', flush=True)
    runtime = None
    try:
        if args.model and ready:
            runtime = LocalRuntime(manager=manager)
            model = LocalProjectModel(runtime=runtime, model_id=args.model)
            for number in range(args.pairs):
                pair = {}
                report['pairs'].append(pair)
                # Alternate which arm runs first while keeping the model and task fixed.
                for read in (False, True) if number % 2 == 0 else (True, False):
                    name = 'with_experience' if read else 'baseline'
                    pair[name] = run_trial(output / f'{number + 1}-{name}', project, sessions, memory, ai,
                                           model, read, source['id'])
        valid = ready and (not args.model or summarize_pairs(report['pairs'])['valid_pairs'] == args.pairs)
        return 0 if valid else 1
    finally:
        try:
            if runtime is not None:
                runtime.shutdown()
        finally:
            report['comparison'] = summarize_pairs(report['pairs'])
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    raise SystemExit(main())
