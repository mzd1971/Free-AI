"""Fit and challenge candidate rules using only visible sensor cases."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SensorCase:
    raw: int
    was_active: bool
    active: bool


def cases_from_trace(observations):
    was_active = False  # The experiment begins with the device inactive.
    for sample in observations:
        yield SensorCase(sample['raw'], was_active, sample['active'])
        was_active = sample['active']


def _bounds(cases, maximum):
    """Bounds for an integer cutoff of a sensor that activates at or above it."""
    low = max((case.raw + 1 for case in cases if not case.active), default=0)
    high = min((case.raw for case in cases if case.active), default=maximum + 1)
    return [low, high] if low <= high else None


def infer(cases, maximum):
    single = _bounds(cases, maximum)
    start = _bounds([case for case in cases if not case.was_active], maximum)
    keep = _bounds([case for case in cases if case.was_active], maximum)
    # A device may require more to start than it does to stay active.
    if start is not None and keep is not None and keep[0] <= start[1]:
        by_state = {'start': [max(start[0], keep[0]), start[1]],
                    'keep': [keep[0], min(keep[1], start[1])]}
    else:
        by_state = None
    return {
        'count': len(cases),
        'highest_inactive': max((case.raw for case in cases if not case.active), default=None),
        'lowest_active': min((case.raw for case in cases if case.active), default=None),
        'single': single,
        'by_state': by_state,
        'preferred': 'single' if single is not None else 'by_state' if by_state is not None else None,
    }


def plan_probe(cases, fit):
    """Pick a previously active reading with an untested inactive starting state."""
    if fit['single'] is None or fit['by_state'] is None or fit['lowest_active'] is None:
        return None
    tested = {(case.raw, case.was_active) for case in cases}
    for raw in sorted({case.raw for case in cases if case.active}):
        if (raw, False) not in tested and raw < fit['by_state']['start'][1]:
            return {'raw': raw, 'was_active': False, 'single_predicts': True}
    return None


def _interval(bounds):
    return str(bounds[0]) if bounds[0] == bounds[1] else f'{bounds[0]}–{bounds[1]}'


def describe(fit):
    if fit['preferred'] == 'single':
        return f"暂用单阈值规则，达到阈值即激活。阈值可能在 {_interval(fit['single'])}。"
    if fit['preferred'] == 'by_state':
        states = fit['by_state']
        return (f"改用依赖前一状态的规则。启动阈值可能在 {_interval(states['start'])}，"
                f"维持阈值可能在 {_interval(states['keep'])}。")
    return '两种候选规则都无法解释现有观测，需要更多信息或新的规则形式。'


def dialogue(fit, *, taught, probe=None):
    subject = '已知含义的原始读数' if taught else '暂时不知道物理含义的原始读数'
    highest, lowest = fit['highest_inactive'], fit['lowest_active']
    inactive = '尚无' if highest is None else str(highest)
    active = '尚无' if lowest is None else str(lowest)
    state_result = ('符合目前的观测' if fit['by_state'] is not None else '与目前观测冲突')
    turns = [
        ('提问', f"看了 {fit['count']} 次设备反馈，{subject}能单独解释开关吗？"),
        ('检验', f'未激活时最高读数为 {inactive}，已激活时最低读数为 {active}。'),
        ('提问', '如果启动和维持激活需要不同读数，会不会也解释得通？'),
        ('检验', f'考虑前一状态的假设{state_result}。{describe(fit)}'),
    ]
    if probe is not None:
        turns.append(('计划', f"先把设备置于未激活状态，再给读数 {probe['raw']}。单阈值规则预计会激活。"))
    return [{'role': role, 'text': text} for role, text in turns]
