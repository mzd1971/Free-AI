"""Apply the optional memory classifier to user-authored, durable material."""

from dataclasses import dataclass
import logging
import re

from agent_memory import is_transient_turn
from memory_policy import (_DO_NOT_KEEP, has_user_confirmed_agreement, is_memory_capability_query,
                           is_memory_prompt_artifact, memory_candidate_text, user_text_blocks)
from shared_experience import _has_credentials


_QUOTED = re.compile(r'“[^”\n]*”|‘[^’\n]*’|「[^」\n]*」|『[^』\n]*』|«[^»\n]*»|"[^"\n]*"|\x60+[^\x60\n]*\x60+')
_SENTENCE = re.compile(r'[^。！？!?；;\r\n]+[。！？!?；;]?')
_REPORTED = re.compile(
    r'(?:引用|引文|摘抄|转述|复述|原句|原话|连同署名|逐字|抄下来|点校)'
    r'|(?:便条|采访|访谈|文章|小说|留言条|展签|说明书|原文|范例|例句|示范句).{0,14}(?:写|有|中|里|说|是)'
    r'|(?:别人|同桌|同事|他|她|导师|朋友|有人|读书会).{0,8}(?:说过?|提议|建议|写道|转告)'
    r'|(?:虚构|假设|扮演|演员念|角色说|台词是|试读独白|剧中)'
    r'|^(?:如果|要是|假如|尚未决定|正在考虑)'
    r'|(?:剧本|剧情|短剧|彩排|配音练习|独白|绘本)(?:里|中|中的|里的|用一句|跟一句|时我演)'
    r'|(?:写|补|念|译|翻译|润色|接着编).{0,14}(?:台词|旁白|独白|剧本|剧情)'
    r'|\b(?:quote|quoting|quoted|script|dialogue|fictional|character says|example)\b', re.IGNORECASE,
)
_ATTRIBUTED_SPEECH = re.compile(
    r'^(?:[-–—]\s*)?([\w·]{1,16}(?: [\w·]{1,16}){0,2})\s*[:：]\s*(?=我|咱们|\b(?:I|we)\b)',
    re.IGNORECASE,
)
_PERSONAL_HEADING = re.compile(
    r'(?:我(?:们)?|咱们|补充|说明|备注|记住|记下|记录|\w*(?:偏好|习惯|约定|规则|要求|更正)'
    r'|note|remember|my (?:preference|habit))', re.IGNORECASE,
)
_TEMPORARY = re.compile(
    r'临时|暂时|暂定|暂借|暂用|只此一次|一次性|试用|试印|试试看|还没决定'
    r'|(?:这次|这回|这一轮|这场|这版|这张|这周|这几天).{0,15}(?:先|试|临时|放一下|用完|改回|恢复|仅|只)'
    r'|(?:今天|今晚|明天|眼下|现在)(?!起|开始).{0,12}(?:先|临时|暂时|试|放一下|改回)'
    r'|(?:结束|做完|过会|过后).{0,10}(?:取消|恢复|改回|再定|丢掉|收掉)'
    r'|\b(?:temporar\w*|just this once|for this time|for today|one-off)\b', re.IGNORECASE,
)
_SELF = re.compile(
    r'(?:^|[，,:：\s])(?:我(?:们)?(?:本人|自己|的)?|咱们)(?:已(?:经)?|正式|确实|刚)?'
    r'.{0,22}(?:决定|确认|采纳|定下|约定|一向|惯用|习惯|长期|每次|始终|以后)'
)
_DURABLE = re.compile(r'长期|以后|今后|往后|一律|每次|每回|一直|一向|固定|默认')
_SAVED = re.compile(r'旧(?:约定|记录|记忆)|(?:已经|之前|此前|原来|以前|原先).{0,12}(?:已?保存|记住|存过|记录)')
_REPLACE = re.compile(r'更正|替换|覆盖|作废|废止|改为|改成|更新')

CORRECTION_HINT = '可能是记忆更正。可发送「更正记忆：记录标题 = 新内容」确认。'
UNAVAILABLE_HINT = '本轮记忆分类未完成，自动保存已跳过。'


@dataclass(frozen=True)
class MemoryRoute:
    action: str
    source: str = ''
    model_label: str = ''

    @property
    def hint(self):
        if self.action == 'correct':
            return CORRECTION_HINT
        if self.action == 'unavailable':
            return UNAVAILABLE_HINT
        return ''


def _safe_source(message):
    parts = []
    if _DO_NOT_KEEP.search(_QUOTED.sub('', message)):
        return ''
    for block in user_text_blocks(message):
        # Preserve offsets and keep punctuation inside quotations together.
        outside = _QUOTED.sub(lambda part: ' ' * len(part[0]), block)
        for match in _SENTENCE.finditer(outside):
            signal = match[0].strip()
            speaker = _ATTRIBUTED_SPEECH.match(signal)
            if (not signal or any(mark in signal for mark in '“”‘’「」『』«»"')
                    or signal.endswith(('?', '？')) or is_memory_capability_query(signal)
                    or is_memory_prompt_artifact(signal)
                    or _REPORTED.search(signal) or _TEMPORARY.search(signal)
                    or (speaker and not _PERSONAL_HEADING.fullmatch(speaker[1]))):
                continue
            if (memory_candidate_text(signal) or has_user_confirmed_agreement(signal)
                    or (_SELF.search(signal) and _DURABLE.search(signal))):
                parts.append(block[match.start():match.end()].strip())
    return '\n'.join(parts)


def decide_memory_route(runtime, message, *, context, cancel_event=None):
    if not message.strip() or (cancel_event is not None and cancel_event.is_set()):
        return MemoryRoute('ignore')
    if is_transient_turn(message) or _has_credentials(message) or not list(user_text_blocks(message)):
        return MemoryRoute('ignore')
    try:
        label = runtime().classify_memory(message, context=context, cancel_event=cancel_event)
        if label not in ('A', 'B', 'C'):
            raise ValueError('invalid memory classification')
    except Exception:
        if cancel_event is not None and cancel_event.is_set():
            return MemoryRoute('ignore')
        # Avoid including source text, classifier output or request URLs in logs.
        logging.warning('Local memory classifier did not finish')
        return MemoryRoute('unavailable')
    if label == 'B':
        return MemoryRoute('ignore', model_label=label)
    source = _safe_source(message)
    if not source or (cancel_event is not None and cancel_event.is_set()):
        return MemoryRoute('ignore', model_label=label)
    replacement = label == 'C' or bool(_SAVED.search(source) and _REPLACE.search(source))
    return MemoryRoute('correct' if replacement else 'save', source=source, model_label=label)


def save_routed_memory(store, route, *, agent_id, workspace, session_id):
    """Store bounded verbatim source after the reply has been saved."""
    source = route.source[:400].strip()
    title = source.splitlines()[0][:55].rstrip('。！？； ')
    row, changed = store.remember(title or '长期约定', source, scope='project' if workspace else 'agent',
                                  workspace=workspace, agent_id=agent_id, return_changed=True,
                                  evidence=f'对话：{session_id}\n用户原话：{source}')
    return [row] if changed else []
