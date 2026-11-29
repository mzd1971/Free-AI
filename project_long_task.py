"""A bounded project goal whose state travels with each saved task card."""
import hashlib
import json
from uuid import uuid4

from project_verification import parse_command
from task_usage import combine_request_usage


def command_identity(command):
    args = json.dumps(parse_command(command), ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(args).hexdigest()


def start_goal(command, repair_limit, *, permission_mode):
    return {'id': uuid4().hex, 'command': command_identity(command), 'round': 1,
            'max_rounds': repair_limit + 1, 'permission_mode': permission_mode,
            'status': 'active', 'reason': ''}


def pause_goal(goal, reason):
    return {**goal, 'status': 'paused', 'reason': reason}


def recoverable(goal):
    return (goal.get('status') in ('ready', 'paused', 'blocked')
            and type(goal.get('round')) is int and type(goal.get('max_rounds')) is int
            and 1 <= goal['round'] < goal['max_rounds'] <= 6)


def next_round(goal):
    if not recoverable(goal):
        raise ValueError('这条长任务没有可继续的轮次。')
    return {**goal, 'round': goal['round'] + 1, 'status': 'active', 'reason': ''}


def finish_round(goal, result, *, stopped=False, denied=False):
    check = result.get('fixed_check') or {}
    receipt = {key: check.get(key) for key in ('status', 'returncode', 'fingerprint_after', 'current')}
    previous = goal.get('last_check')
    updated = {**goal, 'last_check': receipt} if check and not check.get('stale') else dict(goal)
    reviews = result.get('team_reviews') or ()
    usage = combine_request_usage([*goal.get('usage', ()), result.get('model_usage'),
                                   *(review.get('model_usage') for review in reviews)])
    if usage:
        updated['usage'] = usage

    if stopped or result.get('status') == 'stopped':
        return pause_goal(updated, '已停止，可从最新任务卡继续。')
    if denied:
        return {**updated, 'status': 'blocked', 'reason': '有操作被拒绝。'}
    if (result.get('task_state') or {}).get('uncertain'):
        return {**updated, 'status': 'blocked', 'reason': '有中断操作需要核实。'}
    if check.get('stale') or check.get('current') is not True or not check.get('fingerprint_after'):
        return {**updated, 'status': 'blocked', 'reason': '本轮缺少有效的固定检查结果。'}
    if check.get('status') == 'passed' and type(check.get('returncode')) is int and check['returncode'] == 0:
        return {**updated, 'status': 'verified', 'reason': '固定检查通过。'}
    if check.get('status') != 'failed' or type(check.get('returncode')) is not int or check['returncode'] == 0:
        return {**updated, 'status': 'blocked', 'reason': '固定检查无法完成，请查看命令结果。'}
    if receipt == previous:
        return {**updated, 'status': 'stalled', 'reason': '连续两轮的项目指纹和失败退出码相同。'}
    if goal['round'] >= goal['max_rounds']:
        return {**updated, 'status': 'budget', 'reason': '已达到设定的轮次上限。'}
    return {**updated, 'status': 'ready', 'reason': '固定检查未通过。'}


def goal_summary(goal, *, latest=True):
    if not goal:
        return ''
    status = {'active': '进行中', 'ready': '可续行', 'paused': '已暂停', 'blocked': '受阻',
              'verified': '检查通过', 'budget': '轮次用尽', 'stalled': '没有进展'}.get(goal.get('status'), '待确认')
    if not latest:
        status = '已有后续轮次'
    reason = goal.get('reason', '') if latest and goal.get('status') not in ('ready', 'verified') else ''
    return f"长任务 · 第 {goal['round']}/{goal['max_rounds']} 轮 · {status}" + (' · ' + reason if reason else '')
