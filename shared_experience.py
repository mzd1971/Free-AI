"""Capture small excerpts from finished conversation turns without running a model."""

import re
import unicodedata
from collections.abc import Mapping
from urllib.parse import unquote

from agent_memory import (EXPERIENCE_KIND, MEMORY_OVERVIEW, SECRET, SHARED_EXPERIENCE_ORIGIN,
                          _SHARED_REPLY_DELIMITER, _snippet, is_clock_snapshot, is_transient_turn)
from agent_task_state import NAMED_SECRET, URL_CREDENTIAL, WEB_SECRET_PARAMETER, WEB_URL_PARAMETER
from memory_policy import is_memory_capability_query, is_memory_prompt_artifact, user_text_blocks


_FINISHED = ('replied', 'completed', 'review')
_EXPLICIT = re.compile(
    r'^(?:(?:这次|本轮)[,， ]*)?(?:请|请你|帮我|请帮我)?\s*(?:记住|记下|记录|保存)(?:一下)?'
    r'\s*(?:这(?:次|段|一轮|场)|本轮|我们(?:一起|的))'
    r'|^(?:please )?(?:remember|save|keep a note of) (?:this (?:conversation|exchange|time)|what we did)',
    re.IGNORECASE,
)
_DO_NOT_KEEP = re.compile(
    r'(?:别|不要|不用|无需)(?:再|长期|自动)?(?:记住|记下|记录|保存)\s*(?:这|本轮|本次)'
    r"|(?:do not|don't) (?:remember|record|save) this", re.IGNORECASE,
)
_META_QUESTION = re.compile(
    r'(?:请问\s*)?(?:谁是你|你是谁|你是什么(?:模型|助手)|你叫什么(?:名字)?|你(?:的)?名字是什么|介绍一下你自己)'
    r'|(?:你)?(?:还|仍然)?记得(?:我|我们|咱们)(?:(?:之前|以前|上次|刚才|这次)?(?:一起)?'
    r'(?:聊|说|做)(?:过|了)?(?:什么|哪些事)?|吗|么)?'
    r"|who are you|what(?:'s| is) your name|do you (?:still )?remember (?:me|us)", re.IGNORECASE,
)
_PRIOR_TIME = r'(?:上次|上回|上一轮|上(?:个|一场)(?:对话|会话)|之前|先前|此前|以前|原先|刚才|前面)'
_RECALL_REQUEST = re.compile(
    rf'^(?:请(?:问|你)?\s*)?(?:你?(?:还|仍然)记得|(?:你)?记得(?:我们|咱们)?{_PRIOR_TIME}'
    rf'|(?:帮我)?(?:回忆|复述)(?:一下)?(?:我们|咱们|{_PRIOR_TIME})'
    rf'|(?:继续|接着|接续|沿用|按)(?:做|用|说)?(?:我们|咱们)?{_PRIOR_TIME})'
    r'|^(?:do you (?:still )?remember|remind me|pick up where we left off|continue from (?:last time|where we left off))\b',
    re.IGNORECASE,
)
_RECALL_REFERENCE = re.compile(
    rf'{_PRIOR_TIME}.*(?:约定|说过|定下|选过|聊过|决定|讨论|谈到|告诉|答应)'
    r'|(?:我们|咱们).*(?:了|过|约好的|约定的|商量的|讨论的|选的|定的)'
    r'|\b(?:did we|was our|were our|last time we|we (?:agreed|decided|picked|chose|named))\b',
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r'(?:什么|哪[个些种项条一里]|多少|怎么|怎样|是否|[吗么]$)'
    r'|^(?:(?:and|or|but)\s+)?(?:what|which|when|where|how|who|did|was|were|have|do|can|could|is|are)\b',
    re.IGNORECASE,
)
_RECALL_FORMAT = re.compile(
    r'(?:请)?(?:只(?:需要|需)?|仅(?:需)?|直接|简短|简单)(?:回答|列出|复述|告诉我)'
    r'(?:[这那]?(?:[一二三四五六七八九十两\d]+[个条项])?(?:约定|答案|要点|名字|名称|问题|选项))?'
    r'|(?:别|不要|无需|不用)(?:解释|展开(?:说明)?|附加建议|提出新方案)'
    r'|(?:please )?(?:keep it brief|(?:just|only) (?:answer|list|repeat)(?: (?:those|the) (?:two|three) (?:items|answers|points))?)',
    re.IGNORECASE,
)
_NEW_AGREEMENT = re.compile(
    r'(?:补充|更正|新增|新约定)\s*[:：]'
    r'|(?:我们|咱们|并(?:且)?|这次|这回|现在|从今(?:天起|往后)|从现在起|以后|接下来|^)\s*'
    r'(?:就|再|新增一个)?(?:改(?:成|为|叫|用)(?![了过的])|新约定|新增|重新(?:定|选)|统一(?:用|采用)|定为|决定用)'
    r'|^(?:new (?:agreement|fact)|(?:also )?(?:from now on|going forward|let\x27s (?:use|change|set)))\b',
    re.IGNORECASE,
)
_SHARED_EVENT = re.compile(
    r'(?:(?:我们|咱们)(?=[^,，。!?？]{0,36}(?:一起|共同|这(?:次|回)|刚刚?|刚才))|我和你|你和我)'
    r'[^,，。!?？]{0,42}(?:完成了|定下了|敲定了|做成了|取名为|命名为|约好了?|商定了|讨论了)(?!的)'
    r'|\bwe (?:just |finally |have |together )?(?:finished|completed|built|created|named|agreed on)\b',
    re.IGNORECASE,
)
_SHARED_CHANGE = re.compile(
    r'(?:我们|咱们).{0,38}(?:约定为|约定用|定为|改叫|改成|商定|统一用|共同采用|就叫|起名叫|取名为|命名为)'
    r'|^(?:以后|今后|从(?:今天|现在)起)(?:我们|咱们)\s*(?:都|就)?(?:用|采用|叫|按)'
    r'|^(?:这(?:次|回)|现在)\s*(?:改叫|改名|命名为|定为)'
    r'|^(?:新约定|共同约定)\s*[:：]'
    r'|^(?:补充|更正)\s*[:：].{0,50}(?:已经定为|决定用|从现在起|共同约定)'
    r'|约定.{0,40}(?:并|再)(?:新增|调整|改成|改用)'
    r'|\b(?:let\x27s call it|our (?:new agreement|plan) is|we(?:\x27ve| have)? (?:agreed|decided|chosen) (?:to|on))\b',
    re.IGNORECASE,
)
_COLLABORATION = re.compile(
    r'(?:一起|共同|我和你|你和我).{0,46}(?:设计|制作|创建|搭建|规划|做(?:个|一个|计划)|定(?:个|一个|名)|'
    r'取(?:个|一个)?名|起(?:个|一个)?名|起什么名字|命名|商定|敲定)'
    r'|(?:我们|咱们).{0,40}(?:给|为).{1,30}(?:取(?:个|一个)?名|起(?:个|一个)?名|起什么名字|命名|做计划)'
    r'|\b(?:let\x27s|can we|could we|shall we).{0,45}\b(?:make|design|build|create|name|plan|decide)\b'
    r'|\b(?:design|make|build|create|name|plan)\b.{0,40}\btogether\b', re.IGNORECASE,
)
_AGREEMENT_OUTCOME = re.compile(
    r'(?:^(?:那|那么|好[,，]?)?\s*就|我们(?:就)?|咱们(?:就)?)(?:叫|用|选|采用|定为|约好|约定|商定|决定(?:叫|用|选|采用))\s*[^。.!?？]+'
    r'|^(?:名字|名称|标题|设计|方案|规则)\s*[:：]\s*\S'
    r'|^(?:我们)?(?:已经|刚刚)(?:完成|定下|做好|制定好)[^。.!?？]+'
    r'|\b(?:let\x27s call it|we(?:\x27ll| will) (?:call it|use|name it)|we agreed (?:on|to))\s+\S',
    re.IGNORECASE,
)
_CLAUSES = re.compile(r'[^,，。.!！？?；;\r\n]+[?？]?')
_ADDITIONAL_CREDENTIAL = re.compile(
    r'(?:(?:密码|口令|密钥|令牌)\s*(?:[:=]|是)\s*["\']?[^\s"\']'
    r'|\b(?:authorization\s*:\s*(?:bearer|basic)|bearer)\s+[A-Za-z0-9._+/=-]+'
    r'|\b(?:set-)?cookie\s*:\s*[^\s"\']'
    r'|--(?:[\w-]*api[-_]?key|[\w-]*access[-_]?token|secret[-_]?key|password|passwd|token|secret)'
    r'(?:=|\s+)\S+)', re.IGNORECASE,
)
_SOURCE_LINE = re.compile(
    r'^(?:>|#\!|[{}\[\]][,;]?\s*$|import\s+[\w.]+(?:\s*,\s*[\w.]+)*(?:\s+as\s+\w+)?\s*$'
    r'|from\s+[\w.]+\s+import\b|(?:async\s+)?def\s+\w+\s*\(|class\s+\w+\s*[:{(]'
    r'|(?:const|let|var)\s+\w+\s*=|function\s+\w+\s*\('
    r'|[\w.]+\s*[:=]\s*[\[{"\']|<(?:script|img|svg|iframe)\b|data:\w+/'
    r'|(?:已附|已选)?(?:图片|CSV|文件)?附件(?:内容)?\s*[:：]|(?:STDOUT|STDERR|工具输出)\s*[:：])'
    r'|!\[[^\]\n]*\]\(',
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r'(?<=[。！？!?])|(?<=\.)\s+')
_SOURCE = re.compile(
    rf'对话 (?P<session>[^\n]{{1,160}}?){re.escape(_SHARED_REPLY_DELIMITER)}(?P<reply>[^\n]{{1,160}})\n'
    r'模式：(?P<mode>[^\n]{1,40})\n保存时间（UTC）：(?P<created>[^\n]+)'
)


def experience_session_id(row):
    """Identify the original session for a stored shared-experience record."""
    source = experience_source(row)
    return source['session'] if source else None


def experience_source(row):
    from agent_memory import PROJECT_EXPERIENCE_MODE

    if not isinstance(row, Mapping) or row.get('kind') != EXPERIENCE_KIND:
        return None
    evidence = row.get('evidence')
    match = _SOURCE.fullmatch(evidence) if isinstance(evidence, str) else None
    if (match is None or match['created'] != row.get('created')
            or not all(value.strip() == value and value.isprintable() for value in match.groups())):
        return None
    if row.get('source') == 'agent' and row.get('origin') == SHARED_EXPERIENCE_ORIGIN:
        return match
    if (row.get('source') == 'user' and row.get('origin') == '' and row.get('scope') == 'project'
            and match['mode'] == PROJECT_EXPERIENCE_MODE and re.fullmatch('[1-9][0-9]{0,18}', match['reply'])):
        return match
    return None


def _has_credentials(value):
    normalized = unicodedata.normalize('NFKC', unquote(value))
    return any(pattern.search(normalized) for pattern in (SECRET, NAMED_SECRET, URL_CREDENTIAL,
                                                           _ADDITIONAL_CREDENTIAL)) or any(
        WEB_SECRET_PARAMETER.search(match[2]) for match in WEB_URL_PARAMETER.finditer(normalized)
    )


def _is_recall_only(message):
    """Recognize a request to recover or resume earlier material without new facts."""
    found_recall = False
    for part in _CLAUSES.findall(message):
        clause = part.strip().rstrip('?？').strip()
        if not clause or is_transient_turn(clause):
            continue
        if _NEW_AGREEMENT.search(clause):
            return False
        question = part.endswith(('?', '？')) or _QUESTION.search(clause)
        if _RECALL_REQUEST.search(clause) or (question and _RECALL_REFERENCE.search(clause)):
            found_recall = True
        elif not (question or _RECALL_FORMAT.fullmatch(clause)):
            return False
    return found_recall


def _excerpt(value, limit):
    parts, size = [], 0
    for line in value.splitlines():
        stripped = line.strip()
        if not stripped or len(stripped) > 500 or _SOURCE_LINE.search(stripped):
            continue
        for sentence in _SENTENCE_END.split(stripped):
            sentence = ' '.join(sentence.split())
            if (not sentence or is_transient_turn(sentence) or is_clock_snapshot('', sentence)
                    or is_memory_prompt_artifact(sentence)):
                continue
            parts.append(sentence)
            size += len(sentence.encode('utf-8')) + 1
            if size >= limit:
                return _snippet(' '.join(parts), limit)
    return ' '.join(parts)


def _shared_turn(message, answer):
    recalled = False
    for part in _CLAUSES.findall(message):
        clause = part.strip()
        if is_memory_prompt_artifact(clause):
            continue
        question = clause.endswith(('?', '？')) or _QUESTION.search(clause)
        if not question and (_SHARED_EVENT.search(clause) or _SHARED_CHANGE.search(clause)
                             or (recalled and _NEW_AGREEMENT.search(clause))):
            return True
        recalled = recalled or bool(_RECALL_REQUEST.search(clause))
    return bool(_COLLABORATION.search(message) and any(
        _AGREEMENT_OUTCOME.search(sentence.strip()) for sentence in _SENTENCE_END.split(answer)
    ))


def record_shared_experience(store, user_message, answer, *, agent_id='freeai', session_id,
                             turn_key, workspace='', status='replied', mode='chat'):
    """Record an agreed or completed shared activity with its original dialogue."""
    if store is None or status not in _FINISHED:
        return None
    for value in (user_message, answer):
        if not isinstance(value, str) or not value.strip() or '\x00' in value:
            return None
        try:
            value.encode('utf-8')
        except UnicodeError:
            return None
        # Check both full messages, including fenced material and text outside the excerpts.
        if _has_credentials(value):
            return None
    user_material = '\n'.join(user_text_blocks(user_message))
    message = unicodedata.normalize('NFKC', user_material).replace('’', "'")
    label = message.rstrip('?!。！').strip()
    if (is_transient_turn(message) or MEMORY_OVERVIEW.fullmatch(label) or _META_QUESTION.fullmatch(label)
            or _DO_NOT_KEEP.search(message) or is_memory_capability_query(message) or _is_recall_only(message)):
        return None
    user_excerpt = _excerpt(user_material, 210)
    answer_excerpt = _excerpt('\n'.join(user_text_blocks(answer)), 240)
    explicit = bool(_EXPLICIT.search(user_excerpt))
    if not user_excerpt or not (explicit or _shared_turn(message, answer_excerpt)):
        return None
    if not answer_excerpt:
        if not explicit or not is_transient_turn(answer):
            return None
        answer_excerpt = _snippet(' '.join(answer.split()), 240)
    return store.remember_shared_experience(user_excerpt, answer_excerpt, agent_id=agent_id,
                                            session_id=session_id, turn_key=turn_key,
                                            workspace=workspace, mode=mode)
