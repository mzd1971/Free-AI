"""Desktop training bridge: validates data, streams a real isolated training process."""
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = ('sft_train.jsonl', 'sft_validation.jsonl', 'sft_test.jsonl', 'sft_general_test.jsonl')
TRAINING_METHODS = {'lora': 'LoRA', 'qlora': '4-bit QLoRA'}
_SAMPLE_FIELDS = ('id', 'prompt', 'response')
_PREVIEW_LINE_LIMIT = 1024 * 1024
_PREVIEW_FIELD_LIMITS = {'id': 200, 'prompt': 1200, 'response': 1200}
_AUDIT_ISSUE_LIMIT = 100
_AUDIT_LINE_DISPLAY_LIMIT = 8192
_LINE_READ_CHUNK = 16 * 1024
_DATASET_COPY_CHUNK = 1024 * 1024
_SURROGATE = re.compile(r'[\ud800-\udfff]')
_REVISION = re.compile(r'[0-9a-f]{64}')
_STALE_SAMPLE = '这条练习题已变化，请刷新预览后再编辑。'
_DUPLICATE_QUESTION = '这个问题已在练习题或检查题中，请使用新的问题。'


def _has_sample_fields(row):
    return isinstance(row, dict) and all(isinstance(row.get(key), str) and row[key].strip() for key in _SAMPLE_FIELDS)


def _preview_excerpt(value, limit, location, query_length):
    if len(value) <= limit:
        return value
    if location is None or location[0] < 0:
        return value[:limit - 1] + '…'

    start, expanded = location
    end = start + query_length
    if expanded:
        # Case folding can turn one source character into several search characters.
        first = None
        folded_end = 0
        for index, char in enumerate(value):
            folded_end += len(char.casefold())
            if first is None and folded_end > start:
                first = index
            if folded_end >= end:
                start, end = first, index + 1
                break
    width = limit - 2
    context = max(0, min(80, (width - (end - start)) // 2))
    left = max(0, min(start - context, len(value) - width))
    right = left + width
    return ('…' if left else '') + value[left:right] + ('…' if right < len(value) else '')


def _check_preview_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError('已取消读取数据预览。')


def _open_local_split(path):
    # Keep exact BOM and line endings, and report invalid UTF-8 on the line
    # being inspected rather than on an earlier buffered read.
    return path.open('r', encoding='utf-8', errors='surrogateescape', newline='')


def _local_lines(stream, filename, cancel_event=None):
    number = 0
    while True:
        _check_preview_cancel(cancel_event)
        line = stream.readline(_PREVIEW_LINE_LIMIT + 1)
        if not line:
            return
        number += 1
        if len(line) > _PREVIEW_LINE_LIMIT:
            raise ValueError(f'{filename} 第 {number} 行过长，无法预览。')
        yield number, line


def _read_physical_line(stream, line_number, limit, cancel_event=None):
    """Locate one CR/LF line in bounded chunks, retaining only its prefix."""
    current, length = 1, 0
    chunks = []
    while True:
        _check_preview_cancel(cancel_event)
        chunk = stream.readline(_LINE_READ_CHUNK)
        if not chunk:
            return (''.join(chunks) if chunks else None), True
        if len(chunk) == _LINE_READ_CHUNK and chunk.endswith('\r'):
            # readline(size) may cut CRLF between its two characters. Keep
            # the pair on one physical line and preserve both for the revision.
            position = stream.tell()
            following = stream.read(1)
            if following == '\n':
                chunk += following
            elif following:
                stream.seek(position)
        if current == line_number:
            available = limit - length
            if len(chunk) > available:
                chunks.append(chunk[:available])
                return ''.join(chunks), False
            chunks.append(chunk)
            length += len(chunk)
            if chunk.endswith(('\r', '\n')):
                return ''.join(chunks), True
        elif chunk.endswith(('\r', '\n')):
            current += 1


def _parse_local_row(filename, number, raw):
    label = f'{filename} 第 {number} 行'
    line = raw.removeprefix('\ufeff') if number == 1 else raw
    if _SURROGATE.search(line):
        raise ValueError(f'{label}包含无效的 UTF-8 文本。')
    if not line.strip():
        return None
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        raise ValueError(f'{label}不是有效的 JSON。') from None
    if not _has_sample_fields(row):
        raise ValueError(f'{label}需要非空的编号、问题和参考回答（id / prompt / response）。')
    if any(_SURROGATE.search(row[key]) for key in _SAMPLE_FIELDS):
        raise ValueError(f'{label}包含无法显示的 Unicode 字符。')
    return row


def _line_bytes(line):
    return line.encode('utf-8', errors='surrogateescape')


def _line_revision(line):
    return hashlib.sha256(_line_bytes(line)).hexdigest()


def read_local_preview(directory, filename, query='', *, offset=0, limit=12, cancel_event=None,
                       include_edit_handles=False):
    """Read one page of matching local samples without changing the dataset."""
    if filename not in FILES:
        raise ValueError('请选择支持预览的训练数据分区。')
    if not isinstance(query, str) or len(query) > 160:
        raise ValueError('请输入不超过 160 字的搜索内容。')
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('预览页码或条数无效。')
    if directory is None or isinstance(directory, str) and not directory.strip():
        raise FileNotFoundError('请选择本地训练数据文件夹。')

    _check_preview_cancel(cancel_event)
    path = Path(directory).expanduser() / filename
    needle = query.casefold()
    rows = []
    with _open_local_split(path) as stream:
        for number, line in _local_lines(stream, filename, cancel_event):
            row = _parse_local_row(filename, number, line)
            if row is None:
                continue

            locations = {}
            if needle:
                for key in _SAMPLE_FIELDS:
                    folded = row[key].casefold()
                    locations[key] = folded.find(needle), len(folded) != len(row[key])
                if not any(location[0] >= 0 for location in locations.values()):
                    continue
            if offset:
                offset -= 1
                continue
            if len(rows) == limit:
                _check_preview_cancel(cancel_event)
                return rows, True
            visible = {key: _preview_excerpt(row[key], _PREVIEW_FIELD_LIMITS[key], locations.get(key), len(needle))
                       for key in _SAMPLE_FIELDS}
            if include_edit_handles and filename == FILES[0]:
                visible.update(line_number=number, revision=_line_revision(line))
            rows.append(visible)
    _check_preview_cancel(cancel_event)
    return rows, False


def _validate_edit_handle(line_number, revision):
    if type(line_number) is not int or line_number < 1 or not isinstance(revision, str) or not _REVISION.fullmatch(revision):
        raise ValueError('请在预览中重新选中要编辑的练习题。')


def _checked_training_row(number, line, revision):
    if _line_revision(line) != revision:
        raise ValueError(_STALE_SAMPLE)
    row = _parse_local_row(FILES[0], number, line)
    if row is None:
        raise ValueError(_STALE_SAMPLE)
    return row


def _read_training_row(path, line_number, revision):
    with _open_local_split(path) as stream:
        line, complete = _read_physical_line(stream, line_number, _PREVIEW_LINE_LIMIT)
    if line is None or not complete:
        raise ValueError(_STALE_SAMPLE)
    return _checked_training_row(line_number, line, revision)


def read_training_sample(directory, line_number, revision):
    """Load the full prompt and response represented by a preview handle."""
    _validate_edit_handle(line_number, revision)
    row = _read_training_row(Path(directory).expanduser() / FILES[0], line_number, revision)
    return {key: row[key] for key in _SAMPLE_FIELDS}


def inspect_data(directory):
    counts, _ = _inspect_splits(directory, require_all=True)
    return counts


def _audit_split_stamp(path):
    try:
        return _split_stamp(path), ''
    except (FileNotFoundError, NotADirectoryError):
        return None, '缺少分区文件。'
    except OSError:
        return None, '无法读取分区文件。'


def audit_training_data(directory, *, cancel_event=None):
    """Collect data problems across all four splits without modifying them."""
    splits = {filename: {'rows': 0, 'issue_count': 0} for filename in FILES}
    issues = []
    identities, prompts = {}, {}
    directory = Path(directory)

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError('已取消检查训练数据。')

    def add_issue(filename, line, message, *, first=None):
        splits[filename]['issue_count'] += 1
        if len(issues) < _AUDIT_ISSUE_LIMIT:
            item = {'filename': filename, 'line': line, 'message': message}
            if first is not None:
                item.update(other_filename=first[0], other_line=first[1])
            issues.append(item)

    before = {}
    for filename in FILES:
        check_cancel()
        before[filename] = _audit_split_stamp(directory / filename)

    unreadable = set()
    for filename in FILES:
        check_cancel()
        _, initial_error = before[filename]
        if initial_error:
            add_issue(filename, None, initial_error)
            continue
        has_records = False
        try:
            with _open_local_split(directory / filename) as stream:
                for number, raw in enumerate(stream, 1):
                    check_cancel()
                    if number == 1:
                        raw = raw.removeprefix('\ufeff')
                    if not raw.strip():
                        continue
                    has_records = True
                    if _SURROGATE.search(raw):
                        add_issue(filename, number, '这一行包含无效的 UTF-8 文本。')
                        continue
                    # inspect_data and finetune split on more than CR/LF. A literal
                    # Unicode line separator inside a JSON string breaks both.
                    fragments = raw.splitlines()
                    if len(fragments) > 1:
                        try:
                            json.loads(raw)
                        except (ValueError, RecursionError):
                            pass
                        else:
                            add_issue(filename, number, '这一行含未转义的 Unicode 换行符，训练时会被拆开。')
                            continue
                    for fragment in fragments:
                        if not fragment.strip():
                            continue
                        check_cancel()
                        try:
                            row = json.loads(fragment)
                        except (ValueError, RecursionError):
                            add_issue(filename, number, '这一行不是有效的 JSON。')
                            continue
                        if not _has_sample_fields(row):
                            add_issue(filename, number, '需要填写非空的编号、问题和参考回答（id / prompt / response）。')
                            continue
                        if any(_SURROGATE.search(row[key]) for key in _SAMPLE_FIELDS):
                            add_issue(filename, number, '这一行包含无法使用的 Unicode 字符。')
                            continue
                        splits[filename]['rows'] += 1
                        location = (filename, number)
                        for values, key, message in (
                            (identities, row['id'], '编号重复。'), (prompts, row['prompt'].strip(), '问题重复。'),
                        ):
                            if key in values:
                                add_issue(filename, number, message, first=values[key])
                            else:
                                values[key] = location
        except InterruptedError:
            raise
        except OSError:
            add_issue(filename, None, '检查期间无法读取分区文件。')
            unreadable.add(filename)
            continue
        if not has_records:
            add_issue(filename, None, '分区没有样本。')

    stamps = {}
    for filename in FILES:
        check_cancel()
        stamp = None
        if filename not in unreadable:
            if _audit_split_stamp(directory / filename) == before[filename]:
                stamp = before[filename][0]
            else:
                add_issue(filename, None, '检查期间分区文件发生变化，请重新检查。')
        stamps[filename] = stamp
    check_cancel()
    return {'splits': splits, 'issues': issues, 'issue_count': sum(split['issue_count'] for split in splits.values()),
            'stamps': stamps}


def read_training_data_line(directory, filename, line_number, stamp, *, cancel_event=None):
    """Read a reported physical line only while its audited split still matches."""
    if not isinstance(filename, str) or filename not in FILES:
        raise ValueError('请选择报告中的训练数据分区。')
    if type(line_number) is not int or line_number < 1:
        raise ValueError('请选择报告中的行号。')
    _check_preview_cancel(cancel_event)
    try:
        path = Path(directory) / filename
    except TypeError as error:
        raise ValueError('请选择报告中的训练数据文件夹。') from error

    def verify():
        observed, _ = _audit_split_stamp(path)
        if stamp is None or observed != stamp:
            raise ValueError('分区文件已变化，请重新检查数据。')

    verify()
    limit = _AUDIT_LINE_DISPLAY_LIMIT + 3  # Allow the first-line BOM and CRLF.
    if filename == FILES[0]:
        limit = max(limit, _PREVIEW_LINE_LIMIT)
    try:
        with _open_local_split(path) as stream:
            raw, complete = _read_physical_line(stream, line_number, limit, cancel_event)
    except InterruptedError:
        raise
    except OSError as error:
        raise ValueError('无法读取所选分区，请重新检查数据。') from error
    _check_preview_cancel(cancel_event)
    if raw is None:
        raise ValueError('该行已不存在，请重新检查数据。')

    visible = raw.removeprefix('\ufeff') if line_number == 1 else raw
    visible = visible.rstrip('\r\n')
    revision = None
    if filename == FILES[0] and complete and len(raw) <= _PREVIEW_LINE_LIMIT and len(raw.splitlines()) == 1:
        try:
            row = _parse_local_row(filename, line_number, raw)
        except ValueError:
            pass  # Malformed records are still available for read-only inspection.
        else:
            if row is not None:
                revision = _line_revision(raw)
    _check_preview_cancel(cancel_event)
    verify()
    return {'text': _SURROGATE.sub('\ufffd', visible[:_AUDIT_LINE_DISPLAY_LIMIT]),
            'truncated': not complete or len(visible) > _AUDIT_LINE_DISPLAY_LIMIT, 'revision': revision}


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
            if not _has_sample_fields(row):
                raise ValueError(f'{name} 中每道题都需要编号、问题和参考回答（文件字段：id / prompt / response）。')
            if row['id'] in identities or row['prompt'].strip() in seen:
                raise ValueError('发现重复题号或问题。练习题和检查用的新题不能重复，请修改题目后重试。')
            identities.add(row['id'])
            seen.add(row['prompt'].strip())
        counts[name] = len(rows)
    return counts, seen


@contextmanager
def _training_write_lock(directory):
    from compute_guard import _contended, _lock

    if not str(directory).strip() or not Path(directory).expanduser().is_dir():
        raise ValueError('请选择已有的训练数据文件夹。')
    directory = Path(directory).expanduser().resolve()
    with (directory / '.sft-write.lock').open('a+b') as lock:
        try:
            _lock(lock)
        except OSError as exc:
            if _contended(exc):
                raise ValueError('另一个窗口正在保存练习题，请稍后重试。') from exc
            raise
        yield directory


@contextmanager
def _replace_training_split(path, *, verify=None):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.sft-write-', delete=False) as output:
            temporary = Path(output.name)
            yield output
            output.flush()
            os.fsync(output.fileno())
        if verify is not None:
            verify()
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def add_training_sample(directory, prompt, response):
    """Append one human-approved sample and keep the holdout splits independent."""
    prompt, response = prompt.strip(), response.strip()
    if not prompt or not response:
        raise ValueError('请填写问题和参考回答。')
    with _training_write_lock(directory) as directory:
        train_file = directory / FILES[0]
        _, seen = _inspect_splits(directory, require_all=False)
        if prompt in seen:
            raise ValueError(_DUPLICATE_QUESTION)
        sample = {'id': f'human-{uuid.uuid4().hex}', 'prompt': prompt, 'response': response}
        encoded = (json.dumps(sample) + '\n').encode('utf-8')
        previous = train_file.read_bytes() if train_file.exists() else b''
        separator = b'\n' if previous and not previous.endswith(b'\n') else b''
        with _replace_training_split(train_file) as output:
            output.write(previous)
            output.write(separator)
            output.write(encoded)
    return train_file


def _stat_stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _split_stamp(path):
    return _stat_stamp(path.stat())


def _copy_source_stamps(directory):
    stamps = {}
    for filename in FILES:
        try:
            info = (directory / filename).stat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'{filename} 不是可复制的普通文件。')
        stamps[filename] = _stat_stamp(info)
    return stamps


def copy_training_dataset(directory, destination_root, *, cancel_event=None):
    """Copy the available splits byte for byte into a newly created folder."""
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError('已取消另存数据集。')

    check_cancel()
    if directory is None or not str(directory).strip():
        raise ValueError('请选择要另存的源数据文件夹。')
    if destination_root is None or not str(destination_root).strip():
        raise ValueError('请选择已有的目标文件夹。')
    directory = Path(directory).expanduser().resolve()
    destination_root = Path(destination_root).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError('请选择要另存的源数据文件夹。')
    if not destination_root.is_dir():
        raise ValueError('请选择已有的目标文件夹。')
    stamps = _copy_source_stamps(directory)
    if not stamps:
        raise ValueError('源文件夹里没有可另存的训练数据分区。')
    check_cancel()

    name = directory.name.encode('utf-8', errors='ignore')[:72].decode('utf-8', errors='ignore').strip(' .')
    # mkdtemp reserves the new path exclusively, including when another copy
    # starts simultaneously or the user chooses a parent inside the source.
    target = Path(tempfile.mkdtemp(prefix=f'{name or "训练数据"}-副本-', dir=destination_root))
    created = []
    changed = '源训练数据在另存期间发生变化，请重试。'
    try:
        for filename, stamp in stamps.items():
            check_cancel()
            try:
                source = (directory / filename).open('rb')
            except FileNotFoundError as error:
                raise ValueError(changed) from error
            with source:
                if _stat_stamp(os.fstat(source.fileno())) != stamp:
                    raise ValueError(changed)
                path = target / filename
                with path.open('xb') as output:
                    created.append(path)
                    size = 0
                    while True:
                        check_cancel()
                        block = source.read(_DATASET_COPY_CHUNK)
                        if not block:
                            break
                        output.write(block)
                        size += len(block)
                    output.flush()
                    os.fsync(output.fileno())
                if size != stamp[2] or _stat_stamp(os.fstat(source.fileno())) != stamp:
                    raise ValueError(changed)
        check_cancel()
        if _copy_source_stamps(directory) != stamps:
            raise ValueError(changed)
        check_cancel()
    except BaseException as error:
        # Remove only the files we created, then the now-empty directory.
        for path in reversed(created):
            try:
                path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                error.add_note(f'未能移除本次创建的副本文件：{cleanup_error}')
        try:
            target.rmdir()
        except OSError as cleanup_error:
            error.add_note(f'未能移除本次创建的副本文件夹：{cleanup_error}')
        raise
    return target


def _updated_training_line(row, number, original):
    marker = '\ufeff' if number == 1 and original.startswith('\ufeff') else ''
    ending = original[len(original.rstrip('\r\n')):]
    # The existing training loader uses splitlines(), so keep these Unicode
    # separators escaped even though JSON allows them literally in strings.
    payload = json.dumps(row, ensure_ascii=False).replace('\u0085', '\\u0085').replace(
        '\u2028', '\\u2028').replace('\u2029', '\\u2029')
    encoded = (marker + payload + ending).encode('utf-8', errors='backslashreplace')
    if len(encoded.decode('utf-8')) > _PREVIEW_LINE_LIMIT:
        raise ValueError('修改后的练习题过长，请缩短问题或参考回答。')
    return encoded


def update_training_sample(directory, line_number, revision, prompt, response):
    """Update only the selected training row while holding the append/save lock."""
    _validate_edit_handle(line_number, revision)
    if any(not isinstance(value, str) or not value.strip() or _SURROGATE.search(value)
           for value in (prompt, response)):
        raise ValueError('请填写有效的问题和参考回答。')
    with _training_write_lock(directory) as directory:
        train_file = directory / FILES[0]
        original_stamp = _split_stamp(train_file)
        current = _read_training_row(train_file, line_number, revision)
        if (current['prompt'], current['response']) == (prompt, response):
            return train_file

        def verify():
            try:
                unchanged = _split_stamp(train_file) == original_stamp
            except FileNotFoundError:
                unchanged = False
            if not unchanged:
                raise ValueError(_STALE_SAMPLE)

        normalized = prompt.strip()
        with _replace_training_split(train_file, verify=verify) as output:
            seen_selected = False
            with _open_local_split(train_file) as stream:
                for number, line in _local_lines(stream, FILES[0]):
                    if number == line_number:
                        row = _checked_training_row(number, line, revision)
                        row.update(prompt=prompt, response=response)
                        output.write(_updated_training_line(row, number, line))
                        seen_selected = True
                    else:
                        row = _parse_local_row(FILES[0], number, line)
                        if row is not None and row['prompt'].strip() == normalized:
                            raise ValueError(_DUPLICATE_QUESTION)
                        output.write(_line_bytes(line))
            if not seen_selected:
                raise ValueError(_STALE_SAMPLE)
            for filename in FILES[1:]:
                try:
                    with _open_local_split(directory / filename) as stream:
                        for number, line in _local_lines(stream, filename):
                            row = _parse_local_row(filename, number, line)
                            if row is not None and row['prompt'].strip() == normalized:
                                raise ValueError(_DUPLICATE_QUESTION)
                except FileNotFoundError:
                    continue
    return train_file


def training_command(directory, epochs, rate, initial, agent, stop_file, options_path=None, *, method='lora'):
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
    if method not in TRAINING_METHODS:
        raise ValueError('未知训练方式。')
    if method != 'lora':
        args += ['--method', method]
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
