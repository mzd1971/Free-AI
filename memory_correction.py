"""Interpret and apply explicit corrections from the current chat user."""

from dataclasses import dataclass
import re
import unicodedata

from agent_memory import SHARED_EXPERIENCE_ORIGIN, _agent, _shared_excerpts, _snippet, _text
from memory_policy import is_memory_prompt_artifact, user_text_blocks
from shared_experience import _has_credentials


CORRECTION_EVIDENCE_PREFIX = '用户原话：'
_EXPLICIT = re.compile(r'(?:纠正|更正)记忆[：:]\s*(?P<target>[^=＝]+?)\s*[=＝]\s*(?P<content>.+)')
_NAME = r'[\w·・\- ]{1,40}'
_QUOTED_NAME = rf'(?:「{_NAME}」|『{_NAME}』|“{_NAME}”|"{_NAME}")'
_FUTURE = r'(?:以后|今后|往后|从(?:今天|今日|现在)(?:起|开始))'
_NAMING = re.compile(
    rf'(?P<target>{_NAME}?)(?:现在|目前)(?:叫(?:作|做)?|改叫|改名为)\s*(?P<name>{_NAME}?|{_QUOTED_NAME})'
    rf'\s*[,，。]?\s*{_FUTURE}\s*(?:就|都|统一)?\s*(?:这么|这样|这个名字)?(?:叫|称呼)'
    r'\s*[。.!！]?'
)
_QUESTION = re.compile(r'(?:请问|怎么|怎样|什么|是否|能否|会不会|能不能|[吗么呢][。.!！]?$)')
_SECOND_TASK = re.compile(
    r'顺便|另外(?:再|请|帮我)|(?:然后|并且|同时|再)(?:请|帮|给我|为我|把)'
    r'|[,，。;；!！]\s*(?:请(?:你|帮我)|帮我|劳烦)'
)
_NAME_AMBIGUITY = re.compile(r'还是|或许|或者|也许|可能|要不要|请你|帮我')
_TITLE_SUFFIX = r'的?(?:名字|名称|代号|称呼|命名|命名约定)'


@dataclass(frozen=True)
class Correction:
    target: str
    content: str
    explicit: bool


def parse_correction(message):
    """Recognize a whole user line with an unambiguous correction request."""
    if not isinstance(message, str):
        return None
    line = message.strip()
    if line.splitlines() != [line] or list(user_text_blocks(message)) != [line]:
        return None
    if is_memory_prompt_artifact(line) or _SECOND_TASK.search(line):
        return None
    match = _EXPLICIT.fullmatch(line)
    if match:
        target, content = match['target'].strip(), match['content'].strip()
        if target and content:
            return Correction(target, content, explicit=True)
        return None
    match = _NAMING.fullmatch(line)
    if not match:
        return None
    target, name = match['target'].strip(), match['name'].strip(' 「」『』“”"')
    if not target or not name or any(
            _QUESTION.search(value) or _NAME_AMBIGUITY.search(value) for value in (target, name)):
        return None
    return Correction(target, f'{target}叫{name}。', explicit=False)


def _normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def _matches_topic(row, correction):
    if correction.explicit:
        return row['title'] == correction.target
    normalized_target = _normalized(correction.target)
    target = re.escape(normalized_target)
    if row['origin'] != SHARED_EXPERIENCE_ORIGIN:
        title = _normalized(row['title'])
        if title != normalized_target:
            return bool(re.fullmatch(target + _TITLE_SUFFIX, title))
        user = row['content']
    else:
        user, _ = _shared_excerpts(row['content'])
    user = _normalized(user)
    if '?' in user or _QUESTION.search(user) or _NAME_AMBIGUITY.search(user):
        return False
    subject = rf'(?:这个|那个|一起设计的|一起做的|我们(?:一起)?设计的)?{target}'
    return bool(re.fullmatch(
        rf'(?:(?:我们|咱们)(?:决定|已经)?(?:给|为)\s*{subject}\s*'
        rf'(?:取名[为叫]|起名[为叫]|命名为|定名[为叫]|改名为|改叫)'
        rf'|(?:(?:我们|咱们)的?)?{subject}\s*'
        rf'(?:{_TITLE_SUFFIX}\s*(?:是|定为)|(?:{_TITLE_SUFFIX}\s*)?'
        r'(?:原来|以前|之前|现在|当时)?叫(?:作|做)?))'
        rf'\s*(?:{_NAME}|{_QUOTED_NAME})\s*[。.!！]?',
        user,
    ))


def correction_candidates(store, correction, *, agent_id):
    """Return active personal memories eligible for this correction."""
    if correction is None:
        return []
    agent_id = _agent(agent_id)
    return [
        row for row in store.list(agent_id=agent_id, include_disabled=False, include_archived=False)
        if row['scope'] == 'agent' and row['agent_id'] == agent_id and not row['workspace']
        and row['status'] == 'active' and row['origin'] != 'training' and _matches_topic(row, correction)
    ]


def apply_correction(store, correction, chosen, *, agent_id, message):
    """Apply user-supplied content to the selected snapshot and return a receipt."""
    if parse_correction(message) != correction or correction is None:
        raise ValueError('请提供一条明确的记忆纠正。')
    if not _matches_topic(chosen, correction):
        raise ValueError('所选记忆与这次纠正不匹配。')
    if any(_has_credentials(value) for value in (message, correction.target, correction.content)):
        raise ValueError('记忆中不能保存密码、密钥或其他凭据。')
    message = _text(message, '用户原话', 2200)
    title = chosen['title']
    if chosen['origin'] == SHARED_EXPERIENCE_ORIGIN:
        title = (_snippet(correction.content, 84) if correction.explicit
                 else f'{correction.target}的名字')
    label = CORRECTION_EVIDENCE_PREFIX
    limit = 1000 - len(label)
    evidence = label + (message if len(message) <= limit else message[:limit - 1] + '…')
    return store._apply_correction(chosen, title=title, content=correction.content,
                                   evidence=evidence, agent_id=agent_id)


def undo_correction(store, receipt, *, agent_id):
    """Restore the saved state if this correction is still the last change."""
    return store._undo_correction(receipt, agent_id=agent_id)
