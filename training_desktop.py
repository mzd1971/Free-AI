"""Desktop training bridge: validates data, streams a real isolated training process."""
import json
import math
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = ('sft_train.jsonl', 'sft_validation.jsonl', 'sft_test.jsonl', 'sft_general_test.jsonl')


def inspect_data(directory):
    counts, _ = _inspect_splits(directory, require_all=True)
    return counts


def _inspect_splits(directory, *, require_all):
    directory = Path(directory)
    seen, identities, counts = set(), set(), {}
    for name in FILES:
        try:
            raw = (directory / name).read_text(encoding='utf-8-sig')
        except FileNotFoundError:
            if require_all:
                raise
            continue
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if require_all and not rows:
            raise ValueError(f'{name} 不能为空。')
        for row in rows:
            if not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key].strip() for key in ('id', 'prompt', 'response')):
                raise ValueError(f'{name} 中每道题都需要编号、问题和参考回答（文件字段：id / prompt / response）。')
            if row['id'] in identities or row['prompt'].strip() in seen:
                raise ValueError('发现重复题号或问题。练习题和检查用的新题不能重复，请修改题目后重试。')
            identities.add(row['id'])
            seen.add(row['prompt'].strip())
        counts[name] = len(rows)
    return counts, seen


def add_training_sample(directory, prompt, response):
    """Append one human-approved sample and keep the holdout splits independent."""
    from compute_guard import _contended, _lock

    prompt, response = prompt.strip(), response.strip()
    if not prompt or not response:
        raise ValueError('请填写问题和参考回答。')
    if not str(directory).strip() or not Path(directory).expanduser().is_dir():
        raise ValueError('请选择已有的训练数据文件夹。')
    directory = Path(directory).expanduser().resolve()
    train_file = directory / FILES[0]
    with (directory / '.sft-write.lock').open('a+b') as lock:
        try:
            _lock(lock)
        except OSError as exc:
            if _contended(exc):
                raise ValueError('另一个窗口正在保存练习题，请稍后重试。') from exc
            raise
        _, seen = _inspect_splits(directory, require_all=False)
        if prompt in seen:
            raise ValueError('这个问题已在练习题或检查题中，请使用新的问题。')
        sample = {'id': f'human-{uuid.uuid4().hex}', 'prompt': prompt, 'response': response}
        encoded = (json.dumps(sample) + '\n').encode('utf-8')
        previous = train_file.read_bytes() if train_file.exists() else b''
        separator = b'\n' if previous and not previous.endswith(b'\n') else b''
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=directory, prefix='.sft-write-', delete=False) as output:
                temporary = Path(output.name)
                output.write(previous)
                output.write(separator)
                output.write(encoded)
            os.replace(temporary, train_file)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return train_file


def training_command(directory, epochs, rate, initial, agent, stop_file, options_path=None):
    epochs, rate = int(epochs), float(rate)
    if not 1 <= epochs <= 10 or not math.isfinite(rate) or not 0 < rate <= 0.01:
        raise ValueError('学习遍数必须为 1–10，每次调整幅度必须大于 0 且不超过 0.01。')
    inspect_data(directory)
    python = Path(sys.executable).with_name('python.exe') if os.name == 'nt' else Path(sys.executable)
    args = [str(python), '-E', '-s', '-X', 'utf8', '-u', str(ROOT / 'finetune.py'), '--data-dir', str(directory),
            '--epochs', str(epochs), '--learning-rate', str(rate), '--stop-file', str(stop_file)]
    if initial:
        if not (Path(initial) / 'adapter_config.json').is_file():
            raise ValueError('请选择以前训练的学习成果文件夹，里面应有 adapter_config.json 文件。')
        args += ['--initial-adapter', str(initial)]
    if agent:
        args += ['--agent']
    if options_path is not None:
        args += ['--advanced-options', str(options_path)]
    return args


def train_process(command, emit):
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    summary, cancelled, tail = None, False, []
    with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          encoding='utf-8', errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        for line in process.stdout:
            tail = (tail + [line.rstrip()])[-20:]
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    event = {'event': 'log', 'text': line.rstrip()}
            except json.JSONDecodeError:
                event = {'event': 'log', 'text': line.rstrip()}
            emit(event)
            if event.get('event') == 'cancelled':
                cancelled = True
            if event.get('completed'):
                summary = event
        code = process.wait()
    if cancelled and code == 2:
        return {'cancelled': True}
    if code != 0 or not summary:
        raise RuntimeError(f'训练进程退出码 {code}，未生成完成摘要。\n' + '\n'.join(tail))
    return summary
