"""Read Agent Skills front matter and keep reviewed Markdown skills locally."""

from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import logging
import os
import sqlite3
import stat
import sys
from unicodedata import normalize

from paths import ARTIFACTS


MAX_SKILL_BYTES = 64 * 1024
MAX_FRONTMATTER_BYTES = 8 * 1024
_PREFIX = 'imported:'
_YAML_ARCHIVE = Path(__file__).resolve().parent / 'third_party' / 'skills' / 'pyyaml-6.0.4-python.zip'
_FIELDS = frozenset(('name', 'description', 'license', 'compatibility', 'metadata', 'allowed-tools'))
_SCHEMA = ('CREATE TABLE IF NOT EXISTS skills (name TEXT PRIMARY KEY, description TEXT NOT NULL, '
           'body TEXT NOT NULL, license TEXT NOT NULL, compatibility TEXT NOT NULL)')


@dataclass(frozen=True)
class ImportedSkill:
    name: str
    description: str
    body: str
    license: str = ''
    compatibility: str = ''

    @property
    def identity(self):
        return _PREFIX + self.name


def is_imported_skill(identity):
    return isinstance(identity, str) and identity.startswith(_PREFIX)


@lru_cache(maxsize=1)
def _yaml_parser():
    # Expose only a private namespace from the bundled pure Python archive.
    archive = str(_YAML_ARCHIVE)
    if archive not in sys.path:
        sys.path.append(archive)
    try:
        import _freeai_skill_yaml as yaml
    except ImportError as error:
        raise ValueError('找不到随 Free AI 提供的 YAML 读取组件。') from error

    class MetadataLoader(yaml.BaseLoader):
        """Agent Skills metadata uses strings. Never call a YAML constructor."""

        def __init__(self, stream):
            super().__init__(stream)
            self._depth = self._nodes = 0

        def compose_node(self, parent, index):
            event = self.peek_event()
            if isinstance(event, yaml.AliasEvent) or event.anchor is not None or event.tag is not None:
                raise ValueError('技能的 YAML 不支持标签、锚点或别名。')
            self._nodes += 1
            if self._depth >= 12 or self._nodes > 256:
                raise ValueError('技能的 YAML 嵌套过深或字段过多。')
            self._depth += 1
            try:
                return super().compose_node(parent, index)
            finally:
                self._depth -= 1

    return yaml, MetadataLoader


def _frontmatter(data):
    yaml, loader = _yaml_parser()

    def scalar(node):
        if not isinstance(node, yaml.ScalarNode):
            raise ValueError('技能的 YAML 字段必须是文本。')
        if _has_control_characters(node.value):
            raise ValueError('技能的 YAML 字段含有不可用的控制字符。')
        return node.value

    def mapping(node, *, top_level=False):
        if not isinstance(node, yaml.MappingNode):
            raise ValueError('技能的 YAML 元数据必须是字段映射。')
        fields = {}
        for key, value in node.value:
            key = scalar(key)
            if key in fields or key == '<<':
                raise ValueError('技能的 YAML 存在重复或合并字段。')
            if top_level and key not in _FIELDS:
                raise ValueError('技能的 YAML 含有 Agent Skills 规范未定义的字段。')
            fields[key] = mapping(value) if top_level and key == 'metadata' else scalar(value)
        return fields

    try:
        return mapping(yaml.compose(data, Loader=loader), top_level=True)
    except yaml.YAMLError as error:
        mark = getattr(error, 'problem_mark', None)
        detail = f'（第 {mark.line + 2} 行）' if mark is not None else ''
        raise ValueError(f'技能的 YAML 元数据格式有误{detail}。') from error


def _has_control_characters(text):
    return any((ord(char) < 32 and char not in '\t\r\n') or 127 <= ord(char) < 160 for char in text)


def read_skill(path):
    """Validate the explicitly chosen SKILL.md without importing or executing it."""
    path = Path(path)
    if path.name.casefold() != 'skill.md' or not path.is_file():
        raise ValueError('请选择技能目录中的 SKILL.md 文件。')
    with path.open('rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('SKILL.md 必须是普通文件。')
        data = stream.read(MAX_SKILL_BYTES + 1)
    if len(data) > MAX_SKILL_BYTES:
        raise ValueError('SKILL.md 最大可导入 64 KiB。')
    try:
        document = data.decode('utf-8-sig')
    except UnicodeDecodeError as error:
        raise ValueError('请将 SKILL.md 保存为 UTF-8 文本。') from error
    if _has_control_characters(document):
        raise ValueError('SKILL.md 含有不可用的控制字符。')
    lines = document.splitlines(keepends=True)
    if not lines or lines[0].rstrip('\r\n') != '---':
        raise ValueError('SKILL.md 须以 --- 开始，并带有 YAML 元数据。')
    end = next((index for index, line in enumerate(lines[1:], 1) if line.rstrip('\r\n') == '---'), None)
    if end is None:
        raise ValueError('请用单独一行 --- 结束 YAML 元数据。')
    front = ''.join(lines[1:end])
    if len(front.encode('utf-8')) > MAX_FRONTMATTER_BYTES:
        raise ValueError('YAML 元数据超过 8 KiB。')
    fields = _frontmatter(front)
    name = normalize('NFKC', fields.get('name', '').strip())
    if (not 1 <= len(name) <= 64 or name != name.lower() or name.startswith('-') or name.endswith('-')
            or '--' in name or any(not (char.isalnum() or char == '-') for char in name)):
        raise ValueError('name 须为 1–64 个小写字母、数字或连字符；连字符不能位于首尾或连续出现。')
    if normalize('NFKC', path.parent.name) != name:
        raise ValueError('name 必须与 SKILL.md 所在的文件夹同名。')
    description = fields.get('description', '').strip()
    if not 1 <= len(description) <= 1024:
        raise ValueError('description 须为 1–1024 个字符。')
    compatibility = fields.get('compatibility', '').strip()
    if 'compatibility' in fields and not 1 <= len(compatibility) <= 500:
        raise ValueError('compatibility 须为 1–500 个字符。')
    body = ''.join(lines[end + 1:]).strip('\r\n')
    if not body.strip():
        raise ValueError('请在元数据之后填写 Markdown 技能正文。')
    return ImportedSkill(name, description, body, fields.get('license', '').strip(), compatibility)


def _db_path():
    return ARTIFACTS / 'imported-skills.sqlite3'


def installed_metadata():
    path = _db_path()
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path, timeout=1)) as db:
            return [ImportedSkill(name, description, '') for name, description in
                    db.execute('SELECT name, description FROM skills ORDER BY name')]
    except sqlite3.Error:
        logging.exception('Unable to read imported skill metadata')
        return []


def get_imported_skill(identity):
    path = _db_path()
    if not is_imported_skill(identity) or not path.is_file():
        return None
    with closing(sqlite3.connect(path, timeout=1)) as db:
        row = db.execute('SELECT name, description, body, license, compatibility FROM skills WHERE name=?',
                         (identity.removeprefix(_PREFIX),)).fetchone()
    return ImportedSkill(*row) if row else None


def import_skill(skill):
    """Save the reviewed snapshot, independent of edits to the source file."""
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute(_SCHEMA)
        try:
            db.execute('INSERT INTO skills VALUES (?, ?, ?, ?, ?)',
                       (skill.name, skill.description, skill.body, skill.license, skill.compatibility))
        except sqlite3.IntegrityError as error:
            raise ValueError('已导入同名技能。要更新时，请先移除旧版本。') from error
    return skill.identity


def remove_imported_skill(identity):
    path = _db_path()
    if not is_imported_skill(identity) or not path.is_file():
        return False
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        return bool(db.execute('DELETE FROM skills WHERE name=?', (identity.removeprefix(_PREFIX),)).rowcount)
