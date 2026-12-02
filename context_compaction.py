"""Build a bounded model request from the conversation without rewriting its log.

The verbatim recent window, deterministic pruning and source recall follow the
design of dsh-hypercompact (MIT):
https://github.com/mrbeandev/dsh-hypercompact/tree/8c7eb1f48ac28c07358a18ea567d17479da25b50
"""

from bisect import bisect_right
from dataclasses import dataclass
import re


_RECENT = 2
_OLD_REPLY_CHARS = 720
_CUT_MARKER = '\n…（中段可在原对话查看）…\n'
_HEAD = (_OLD_REPLY_CHARS - len(_CUT_MARKER)) // 2
_TAIL = _OLD_REPLY_CHARS - len(_CUT_MARKER) - _HEAD
_SOFT_PERCENT = 85
_MAX_EXCERPTS = 3
_EXCERPT_CHARS = 160
_MAX_HISTORY_PROBE_MULTIPLIER = 8
_MAX_RECALL_SCAN = 2_000_000
_MAX_QUERY_TERMS = 40
_TOKEN = re.compile(r'[a-zA-Z][a-zA-Z0-9_.-]{2,}|[\u3400-\u9fff]+')
_STOP = frozenset(('the', 'and', 'with', 'what', 'how', 'tell', 'was', 'did', 'please', 'would',
                   'check', 'could', 'when', 'then', 'your', 'this', 'that', 'from', 'about',
                   '之前', '最近', '前面', '我们', '我的', '什么', '怎么', '哪个', '告诉', '继续',
                   '能否', '一下', '刚才', '这个', '那个', '内容', '回答', '问题', '说过',
                   '请问', '叫什么', '称为'))


class ContextTooLarge(ValueError):
    """The mandatory content exceeds the selected capacity."""


@dataclass(frozen=True)
class ContextProjection:
    messages: list
    size: int
    omitted: int = 0
    shortened: int = 0
    recalled: int = 0

    def notice(self):
        actions = []
        if self.shortened:
            actions.append(f'缩短 {self.shortened} 条旧回复')
        if self.omitted:
            actions.append(f'折叠 {self.omitted} 轮旧对话')
        if self.recalled:
            actions.append(f'找回 {self.recalled} 处相关原文')
        return '已自动' + '、'.join(actions) + '。完整对话仍可查看。' if actions else ''


def completed_turns(history):
    """Retain complete plain-text pairs and avoid promoting non-dialogue rows."""
    turns = []
    previous = None
    for row in history or ():
        if (not isinstance(row, dict) or row.get('role') not in ('user', 'assistant')
                or not isinstance(row.get('content'), str) or row.get('tool_calls')):
            previous = None
            continue
        content = {'role': row['role'], 'content': row['content']}
        if content['role'] == 'user':
            previous = content
        elif previous is not None:
            turns.append((previous, content))
            previous = None
    return turns


def _shorten(turn):
    question, reply = turn
    text = reply['content']
    if len(text) <= _OLD_REPLY_CHARS:
        return turn
    return question, dict(reply, content=text[:_HEAD] + _CUT_MARKER + text[-_TAIL:])


def _search_terms(question):
    terms = set()
    for match in _TOKEN.finditer(question[:2500]):
        token = match[0].casefold().strip('.-')
        if token.isascii():
            candidates = (token,) if len(token) >= 3 else ()
        else:
            candidates = (token[index:index + 2] for index in range(len(token) - 1))
        terms.update(candidate for candidate in candidates if candidate not in _STOP)
    return sorted(terms, key=lambda term: (-len(term), term))[:_MAX_QUERY_TERMS]


def _quote(text, position):
    start = max(0, min(position - _EXCERPT_CHARS // 3, len(text) - _EXCERPT_CHARS))
    end = start + _EXCERPT_CHARS
    return ('…' if start else '') + text[start:end].strip() + ('…' if end < len(text) else '')


def _find_excerpts(turns, projected, omitted, question, check):
    terms = _search_terms(question)
    if not terms:
        return []
    exact = re.compile('(?=(' + '|'.join(
        rf'(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])' if term.isascii() else re.escape(term)
        for term in terms) + '))', re.IGNORECASE)
    matches = []
    remaining = _MAX_RECALL_SCAN
    for number in range(len(turns) - 1, -1, -1):
        if remaining <= 0:
            break
        if check is not None and number % 32 == 0:
            check()
        for message, retained in zip(turns[number], projected[number]):
            text = message['content']
            if number >= omitted:
                if message == retained:
                    continue
                start, stop = _HEAD, len(text) - _TAIL
            else:
                start, stop = 0, len(text)
            searchable = text[start:min(stop, start + remaining)]
            remaining -= len(searchable)
            hits = set()
            first_at = 0
            for match in exact.finditer(searchable):
                if not hits:
                    first_at = match.start()
                hits.add(match[1].casefold())
                if len(hits) == len(terms):
                    break
            # One common Chinese bigram is too weak to revive an old topic.
            if len(hits) < 2 and not any(term.isascii() for term in hits):
                continue
            role = '用户原话' if message['role'] == 'user' else '助手原文'
            weight = sum(min(6, len(term)) for term in hits)
            matches.append((weight, number, role, _quote(text, start + first_at)))
    matches.sort(reverse=True)
    excerpts = []
    seen = set()
    for _, number, role, quote in matches:
        if quote and quote not in seen:
            excerpts.append(f'第 {number + 1} 轮 · {role}\n{quote}')
            seen.add(quote)
        if len(excerpts) == _MAX_EXCERPTS:
            break
    return excerpts


def fit_context(turns, question, limit, compose, measure, *, check=None):
    """Preserve the current request and prefer exact recent turns under pressure.

    compose(tail, excerpt) builds the actual request shape. measure counts that
    shape with the backend's tokenizer or conservative transport estimate.
    """
    def measure_candidate(tail, excerpt=''):
        if check is not None:
            check()
        messages = compose(tail, excerpt)
        size = measure(messages)
        return ContextProjection(messages, size)

    # Bound the raw history sent to a local tokenizer, even when a transcript is huge.
    ceiling = max(8192, limit * _MAX_HISTORY_PROBE_MULTIPLIER)
    target = limit * _SOFT_PERCENT // 100
    turn_count = len(turns)
    total_chars = sum(len(message['content']) for turn in turns for message in turn)
    if total_chars <= ceiling:
        original = measure_candidate(turns)
        if original.size <= limit and (original.size <= target or turn_count <= _RECENT):
            return original
        if not turns:
            raise ContextTooLarge

    best = measure_candidate(())
    if best.size > limit:
        raise ContextTooLarge
    target = max(best.size, target)
    recent = min(turn_count, _RECENT)
    for count in range(recent, 0, -1):
        tail = turns[-count:]
        if sum(len(message['content']) for turn in tail for message in turn) > ceiling:
            continue
        candidate = measure_candidate(tail)
        if candidate.size <= limit:
            best = candidate
            target = max(target, candidate.size)
            break
    else:
        count = 0

    protected_start = turn_count - count
    projected = [*(_shorten(turn) for turn in turns[:protected_start]), *turns[protected_start:]]
    lengths = [0]
    for turn in reversed(projected):
        lengths.append(lengths[-1] + sum(len(message['content']) for message in turn))
    low, high = count + 1, bisect_right(lengths, ceiling) - 1
    while low <= high:
        middle = (low + high) // 2
        candidate = measure_candidate(projected[-middle:])
        if candidate.size <= target:
            best, count = candidate, middle
            low = middle + 1
        else:
            high = middle - 1

    omitted = turn_count - count
    recalled = 0
    excerpts = []
    shortened = sum(before != after for before, after in zip(turns[omitted:], projected[omitted:]))
    if (omitted or shortened) and best.size < limit:
        for excerpt in _find_excerpts(turns, projected, omitted, question, check):
            candidate = measure_candidate(projected[omitted:],
                '本对话相关历史摘录。遇到冲突时优先采用较新的明确说明。\n'
                + '\n\n'.join([*excerpts, excerpt]))
            if candidate.size <= limit:
                best = candidate
                excerpts.append(excerpt)
                recalled += 1
    return ContextProjection(best.messages, best.size, omitted, shortened, recalled)
