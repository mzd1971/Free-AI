"""One simulated day of observation and explanation, without a pretrained model."""
import json
import uuid
from pathlib import Path

from light_inquiry import SensorCase, cases_from_trace, describe, dialogue, infer, plan_probe


SAMPLE_INTERVAL = 15
DAY_MINUTES = 24 * 60
MAX_READING = 1023
# Simulator settings are never passed to the inquiry.
_START_AT, _KEEP_AT = 380, 350
_LIGHT_CURVE = ((0, 96), (465, 139), (480, 386), (660, 648), (840, 776),
                (1020, 520), (1080, 362), (1095, 297), (1260, 170), (1440, 90))
LESSON = {
    'concept': '光照',
    'definition': '光到达物体表面或某个位置的现象',
    'explanation': '原始读数反映传感器接收到的光，激活是设备输出的开关状态。'
                   '原始读数没有校准成照度，也不标明光源。',
}


def _device_active(reading, was_active):
    return reading >= (_KEEP_AT if was_active else _START_AT)


def _simulate_sensor(minute, was_active):
    """Return only the sensor outputs, without a label for the source or scene."""
    for (start, low), (end, high) in zip(_LIGHT_CURVE, _LIGHT_CURVE[1:]):
        if minute <= end:
            reading = round(low + (high - low) * (minute - start) / (end - start))
            return {'minute': minute, 'raw': reading, 'active': _device_active(reading, was_active)}
    raise ValueError('采样时间超出模拟日。')


class LightDay:
    def __init__(self, agent_id):
        self.agent_id = agent_id
        self._run_id = uuid.uuid4().hex
        self.hour = 0
        self.lesson = None
        self.events = []
        self.observations = []
        self.probe_plan = None
        self.revision = None
        self._collect_through(0)

    @property
    def finished(self):
        return self.hour == 24

    def _collect_through(self, minute):
        next_minute = len(self.observations) * SAMPLE_INTERVAL
        was_active = self.observations[-1]['active'] if self.observations else False
        for time in range(next_minute, min(minute + 1, DAY_MINUTES), SAMPLE_INTERVAL):
            sample = _simulate_sensor(time, was_active)
            self.observations.append(sample)
            was_active = sample['active']

    def advance(self):
        if self.hour == 0:
            self.hour = 8
            kind = 'sensor'
        elif self.hour == 8:
            self.hour = 12
            kind = 'explanation'
            self.lesson = {**LESSON, 'hour': self.hour}
        elif self.hour == 12:
            self.hour = 24
            kind = 'review'
        else:
            return None
        self._collect_through(self.hour * 60)
        if kind == 'sensor':
            reading = self.observations[-1]
            state = '激活' if reading['active'] else '未激活'
            incoming = f"原始读数 {reading['raw']}，传感器{state}。"
        elif kind == 'explanation':
            incoming = f"{self.lesson['concept']}是{self.lesson['definition']}。{self.lesson['explanation']}"
        else:
            incoming = None
        cases = list(cases_from_trace(self.observations))
        fit = infer(cases, MAX_READING)
        if self.finished:
            self.probe_plan = plan_probe(cases, fit)
        event = {'hour': self.hour, 'kind': kind, 'input': incoming, 'fit': fit,
                 'dialogue': dialogue(fit, taught=self.lesson is not None, probe=self.probe_plan)}
        self.events.append(event)
        return event

    def challenge(self):
        if not self.finished or self.probe_plan is None or self.revision is not None:
            return None
        raw, was_active = self.probe_plan['raw'], self.probe_plan['was_active']
        witness = next(sample for sample in self.observations if sample['raw'] == raw and sample['active'])
        hour, minute = divmod(witness['minute'], 60)
        actual = _device_active(raw, was_active)
        case = SensorCase(raw, was_active, actual)
        fit = infer([*cases_from_trace(self.observations), case], MAX_READING)
        contradicted = actual != self.probe_plan['single_predicts']
        observed = '已激活' if actual else '仍未激活'
        turns = [
            {'role': '实验', 'text': f'白天 {hour:02}:{minute:02}，读数 {raw} 时已激活。'
                                   f'现在从未激活开始，给相同读数后{observed}。'},
            {'role': '检验', 'text': ('这和单阈值规则的预测冲突，撤回该规则。'
                                    if contradicted else '这次结果符合单阈值规则，暂时保留。')},
            {'role': '修订', 'text': describe(fit)},
        ]
        self.revision = {'probe': {**self.probe_plan, 'active': actual, 'witness_minute': witness['minute']},
                         'contradicted': contradicted,
                         'fit': fit, 'dialogue': turns}
        return self.revision

    def save(self, directory):
        """Save a completed experiment apart from chat and personal memory."""
        if not self.finished:
            raise ValueError('实验完成后才能保存。')
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f'light-day-{self._run_id}.json'
        pending = path.with_suffix('.tmp')
        report = {'experiment': 'light-day', 'agent_id': self.agent_id,
                  'duration_hours': self.hour, 'observation_interval_minutes': SAMPLE_INTERVAL,
                  'observations': self.observations, 'lesson': self.lesson, 'events': self.events,
                  'probe_plan': self.probe_plan, 'revision': self.revision}
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        pending.replace(path)
        return path
