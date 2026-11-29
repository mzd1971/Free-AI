"""Revisit a text reply that echoes history. Keep a local record of the decision."""
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
import re
import unicodedata

from memory_policy import is_standalone_recall_question, user_text_blocks
from remote_api import APICancelled
from shared_experience import _has_credentials


METHOD = ('先回答这次的问题，找出新增条件并逐一回应。旧记忆只用来核对有关事实和约定。'
          '把新增条件用作检查标准，给出的做法必须在这些条件下能实施。'
          '原结论有依据时可以保留，说明本轮多了什么判断、检查方法或下一步。'
          '没有足够依据时说明还缺什么，别为了给出不同答案编造事实。')
_REQUEST = re.compile(r'(?:重新(?:思考|回答|分析)|换个角度(?:回答|分析|想想)?|复盘后(?:再)?回答|'
                      r'(?:别|不要|别再)重复(?:之前|上次|刚才|旧|回答)|'
                      r'(?:你(?:一直在|又)|刚才)重复(?:了|回答|之前)|'
                      r'(?:继续|接着)思考|再想想|rethink (?:this|your answer)|take another look)', re.I)
_REPEAT = re.compile(r'^(?:请\s*)?(?:把.{0,30})?(?:原样|逐字|复述|引用|再说一遍|重复一遍)|'
                     r'^(?:please\s+)?(?:quote|repeat|recite)\b', re.I)
_RECALL = re.compile(r'^(?:请\s*)?(?:(?:回忆|找回|查一下)(?:我们|你|我)?(?:上次|之前|当时|原来)|'
                     r'(?:上次|之前|当时)(?:我们|你|我)?.{0,12}(?:怎么|如何|做了什么|用了什么))|'
                     r'^(?:please\s+)?(?:how did (?:we|you|i) (?:fix|solve|verify|decide|handle)|'
                     r'what did (?:we|you|i) (?:do|decide|agree|use|say))\b', re.I)
_CHANGED_CONDITION = re.compile(r'现在|这次|新的|改成|换成|(?:\b(?:now|this time|instead|adapt|new)\b)', re.I)
_MEMORY_LINE = re.compile(r'^- \[[^\]\n]+\] (.*)$')


def requested(question):
    if _REPEAT.search(question.strip()):
        return False
    return any(_REQUEST.match(clause.strip().removeprefix('请').strip())
               for block in user_text_blocks(question) for clause in re.split(r'[，。；！\n,.!;]+', block))


def _normalized(value):
    value = unicodedata.normalize('NFKC', value[:2500]).casefold()
    return ''.join(char for char in value if char.isalnum())


def _similar(left, right, *, excerpt=False):
    if min(len(left), len(right)) < 30:
        return left == right and len(left) >= 10
    first = {left[index:index + 3] for index in range(len(left) - 2)}
    second = {right[index:index + 3] for index in range(len(right) - 2)}
    common = len(first & second)
    if common >= .86 * max(len(first), len(second)):
        return True
    return (excerpt and common >= .6 * min(len(first), len(second)) and
            SequenceMatcher(None, left, right, autojunk=False).find_longest_match().size >= 24)


def _memory_match(line, normalized):
    match = _MEMORY_LINE.match(line)
    if not match:
        return False
    text = match[1]
    # Compare the whole item and its content after the short title, if present.
    value = re.split(r'[：:]', text, maxsplit=1)[-1]
    return any(len(item) >= 24 and _similar(normalized, item, excerpt=True)
               for item in map(_normalized, (text, value)))


def notes_directory(data_root, agent_id):
    if not isinstance(agent_id, str) or not re.fullmatch(r'freeai|[0-9a-f]{32}', agent_id):
        raise ValueError('AI 标识无效。')
    return Path(data_root) / 'agent' / 'identities' / agent_id / 'answer-review'


def _create(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='utf-8') as stream:
            stream.write(text)
    except FileExistsError:
        pass
    return path


def method_path(data_root, agent_id):
    return _create(notes_directory(data_root, agent_id) / '思考.md', '# 思考\n\n' + METHOD + '\n')


def log_path(data_root, agent_id):
    return _create(notes_directory(data_root, agent_id) / '思考过程.md',
                   '# 回答复盘记录\n\n记录复盘触发原因、参考范围和结果。\n')


class AnswerReview:
    def __init__(self, data_root, agent_id, session_id, *, force=False, read_method=True):
        self.root, self.agent_id = data_root, agent_id
        self.session_id = session_id
        self.force, self.read_method = force, read_method
        self.notice = ''

    def observe(self, question, memory):
        if self.force or requested(question):
            return True
        question = question.strip()
        recall = (_RECALL.match(question) and not _CHANGED_CONDITION.search(question))
        return bool(memory and not (_REPEAT.search(question) or recall or is_standalone_recall_question(question)))

    def revise(self, question, history, draft, memory, generate, *, cancel_event=None, on_stage=None):
        if not self.observe(question, memory):
            return draft
        normalized = _normalized(draft)
        lines = memory.splitlines()
        echoed = [line for line in lines if _memory_match(line, normalized)]
        turns = [row for row in (history or ())[-8:]
                 if isinstance(row, dict) and isinstance(row.get('content'), str)]
        latest = next((row['content'] for row in reversed(turns) if row.get('role') == 'user'), '')
        previous_answers = [row['content'] for row in turns if row.get('role') == 'assistant']
        repeats = (_normalized(question) != _normalized(latest) and
                   any(_similar(normalized, _normalized(answer), excerpt=True) for answer in previous_answers))
        if self.force or requested(question):
            reason = '用户要求重新思考'
        elif echoed:
            reason = '草稿与引用的长期记忆大段重合'
        elif repeats:
            reason = '当前问题有变化，草稿与前面的回答大段重合'
        else:
            return draft
        if cancel_event is not None and cancel_event.is_set():
            raise APICancelled('已停止回答。')
        if on_stage is not None:
            on_stage()
        notes = ''
        if self.read_method:
            try:
                with method_path(self.root, self.agent_id).open('r', encoding='utf-8-sig') as stream:
                    notes = stream.read(640).strip()
                if notes == '# 思考\n\n' + METHOD or _has_credentials(notes):
                    notes = ''
            except (ValueError, OSError):
                pass
        recent = '\n'.join(row['content'][:140] for row in turns[-4:] if row.get('role') == 'user')
        guidance = ('回答复盘。根据当前用户消息重新组织一个完整答案。' + METHOD
                    + ('\n用户编写的思考.md（参考方法）：\n' + notes if notes else '')
                    + ('\n前文用户问题（仅用于理解指代）：\n' + recent if recent else ''))
        filtered = '\n'.join(line for line in lines if line not in echoed) if len(echoed) < sum(
            bool(_MEMORY_LINE.match(line)) for line in lines) else ''
        try:
            revised = generate(guidance, filtered).strip()
        except APICancelled:
            raise
        except Exception:
            revised = ''
        if cancel_event is not None and cancel_event.is_set():
            raise APICancelled('已停止回答。')
        revision = _normalized(revised)
        updated = bool(revision and revision != normalized and
                       (not _similar(revision, normalized) or len(revision) >= len(normalized) + 18))
        self.notice = ('已按当前问题复盘回答' if updated else
                       '已复盘，保留首次答复' if revision else '复盘未完成，保留首次答复')
        # Keep the reason and scope, not the user text, model drafts, or instructions.
        session = self.session_id if isinstance(self.session_id, str) and re.fullmatch(r'[0-9a-f]{32}', self.session_id) else '当前对话'
        try:
            with log_path(self.root, self.agent_id).open('a', encoding='utf-8') as stream:
                stream.write(f'\n- {datetime.now(timezone.utc).isoformat(timespec="seconds")} · {session} · {reason}'
                             f' · 跳过 {len(echoed)} 段高度重合的记忆 · {self.notice}。\n')
        except (ValueError, OSError):
            self.notice += ' · 复盘记录未保存'
        return revised if updated else draft
