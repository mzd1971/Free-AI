"""Recognize user-authored material eligible for automatic conversation memory."""

import re
import unicodedata


_SENTENCE = re.compile(r'[^。！？!?；;\r\n]+?(?:[。！？!?；;]|\.(?=\s|$)|(?=[\r\n]|$))')
_FENCE = re.compile(r'^\s{0,3}(`{3,}|~{3,})')
_PASTED_SOURCE = re.compile(
    r'^(?:(?:以下|下面|这是|这是以下|这里是)(?:是|的)?\s*)?(?:上一(?:轮|条)的?|刚才的?|此前的?|原来的?|你刚才的?|你的|转述的|引用的|粘贴的)?\s*'
    r'(?:AI\s*(?:原)?(?:回答|回复|摘要)|助手(?:的)?(?:回答|回复|摘要)|你(?:刚才)?(?:说|答|回复)的(?:内容)?'
    r'|系统(?:提示词|消息)|提取提示词|第三方(?:文档|文字|资料)|引用原文|工具输出|附件内容)'
    r'(?:[（(](?:尚)?未核实[）)])?(?:是|如下)?\s*[:：]'
    r'|^(?:assistant(?:\s+(?:said|reply|response|message|summary))?|system\s+(?:prompt|message)'
    r'|copied\s+(?:text|response)|tool\s+output)\s*[:：]', re.IGNORECASE,
)
_ARTIFACT = re.compile(
    r'本次用户指令优先|其次是人工记忆|记忆不授予任何执行权限|历史对话摘录.{0,8}内容需独立核实'
    r'|(?:AI\s*原回答\s*[（(](?:尚)?未核实[）)]|本轮用户资料\s*[（(]AI\s*概括|用户原话)\s*[:：]'
    r'|从下面的本轮资料提取|资料是待分析文本|每项包含\s*title|(?:evidence_quote|source_quote)(?:\s+(?:来源|若提供|字段)|"\s*[:：])'
    r'|(?:自动)?(?:提取|保存|记录)(?:可)?(?:长期复用的|有价值的)?记忆(?:的)?(?:流程|机制|规则|原理|功能|说明)'
    r'|^(?:长期记忆|记忆(?:资料|清单|摘要|上下文|保存机制|功能))\s*[:：]'
    r'|^(?:我(?:没有|有|支持|具备)(?:跨(?:会话|对话|对话窗口)的?|长期的?)?记忆(?:功能|能力)?'
    r'|我(?:可以|能(?:够)?|会)(?:帮你|为你)?(?:自动|长期|跨(?:会话|对话))?(?:记住|保存|记录)'
    r'(?:你(?:的|提供的)?|用户|跨会话|长期记忆|对话|偏好|稳(?:定|固)偏好|重要事实|共同约定))'
    r'|^i (?:have|do not have|don\x27t have|support) (?:persistent |long-term |cross-session )?memory\b'
    r'|^i can (?:remember|save|store) (?:your|information|facts|preferences)\b',
    re.IGNORECASE,
)
_MEMORY_SUBJECT = re.compile(
    r'^(?:(?:你好|您好)[,， ]*)?(?:(?:请问|告诉我|我想知道)\s*)?(?:你|这个(?:助手|模型|AI)|该(?:助手|模型)|Free\s*AI)'
    r'[^。!?]{0,42}(?:记忆|记(?:住|得)(?:对话|聊天|信息|内容|我(?:们)?(?:之前|聊过|说过|的(?:聊天|偏好|信息|资料|设置)))|(?:保留|保存|记录)(?:对话|聊天))'
    r'|^(?:请问)?你(?:能|可以|会不会|能不能|会)记住[吗嘛么？?]*$'
    r'|^(?:请问)?(?:有|支持|具备|能开启|能使用)(?:长期|跨会话的?)?记忆'
    r'|^(?:新(?:建)?的?(?:对话|会话|聊天)|跨(?:对话|会话)|换(?:个|一个)?(?:对话|会话|聊天)(?:后|窗口)?|重启后)'
    r'.{0,32}(?:还能|还会|还记得|仍然|能否|能不能|记忆)',
    re.IGNORECASE,
)
_MEMORY_INTERROGATIVE = re.compile(
    r'[?？吗嘛么呢]$|是否|怎么|如何|为什么|什么|有没有|会不会|能不能|支持不支持|能否|可不可以'
)
_MEMORY_CAPABILITY = re.compile(
    r'^(?:(?:怎么|如何|为什么)(?:开启|关闭|设置|使用|保存)?|(?:请)?(?:介绍|说明|讲讲|说说|解释)(?:一下)?)'
    r'(?:你的|这个助手的|此应用的)?(?:跨会话的?|长期)?记忆'
    r'|^(?:do|can|could|will|does|did) (?:you|this (?:app|assistant|model))\b.{0,65}'
    r'\b(?:memory|remember\b.{0,50}\b(?:conversations?|chats?|sessions?|across|between|automatically))'
    r'|^(?:how|what|why|when|where)\b.{0,45}\b(?:your|assistant|app|persistent|long-term|cross-session)\s+memory\b',
    re.IGNORECASE,
)
_MEMORY_OVERVIEW = re.compile(
    r'^(?:请(?:问)?\s*)?(?:你(?:现在|还)?记得(?:关于我|我).*(?:什么|哪些|多少)'
    r'|(?:列出|列一下|看看|查看|显示|总结|整理)(?:一下)?(?:你|我)?(?:的)?(?:当前|目前|已有|所有|全部)?(?:的)?(?:长期)?记忆'
    r'|(?:你|我)?(?:现在|目前|都)?有(?:哪些|什么)(?:关于我的)?(?:长期)?记忆)'
    r'|^(?:what do you remember about me|(?:list|show)(?: me)? (?:my|your) memories)',
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r'[?？]$|(?:什么|哪个|哪些|哪里|哪儿|如何|怎么|多少|是否|[吗么呢])\s*[。.!！]?$'
    r'|^(?:请问|为什么|如何|怎么|怎样|何时|是否|能否|能不能|可不可以|会不会|有没有|你知道|你还记得|我想知道)'
    r'|^(?:我(?:们)?的|以后|今后).{0,25}(?:怎么(?:用|做|改|写|加|查|测|办)|如何|是否|能不能|是不是|哪个|哪种)'
    r'|^(?:what|which|when|where|how|who|why|did|do|does|can|could|would|will|is|are|was|were|have)\b',
    re.IGNORECASE,
)
_QUOTED_REQUEST = re.compile(
    r'^[「『“‘"\x27]|^(?:请|帮我|请帮我)?(?:翻译|改写|润色|分析|引用|转述|复述|解释)'
    r'(?:下面|以下|这个|这段|这句话|这条|这行|这封|这份|一下|为|成|[:：\s「『“"\x27])'
    r'|^(?:please )?(?:translate|rewrite|quote|proofread|summarize|paraphrase)\b', re.IGNORECASE,
)
_DO_NOT_KEEP = re.compile(
    r'(?:别|不要|不用|无需|不必|请勿|禁止)(?:再|长期|自动|帮我|把.{1,20})?\s*(?:记住|记下|记录|保存)'
    r'|\b(?:do not|don\x27t|never|please don\x27t) (?:remember|record|save|store)\b', re.IGNORECASE,
)
_EXPLICIT_SAVE = re.compile(
    r'^(?:(?:麻烦|请问|请你|请帮我|帮我|请|你可以|你能不能|能不能|能否)\s*)?(?:把.{1,35}?)?(?:长期|永久)?'
    r'(?:记住|记下|记录下|保存到(?:你的)?(?:长期)?记忆)(?!得)(?:一下|下来|这条|以下)?[\s,:：，]*[^\s。.!！?？,:：，]'
    r'|^(?:please\s+)?(?:remember|make a note of|keep in mind|save to (?:your )?memory)\s+\S'
    r'|(?:(?:长期|永久)(?:记住|保存)|记到(?:你的)?长期记忆|加入(?:你的)?长期记忆)[。.!！]?$', re.IGNORECASE,
)
_STABLE = re.compile(
    r'^(?:以后|今后|往后|此后|从(?:今(?:天|现)|现在)(?:起|开始|往后)|长期|一直|始终|每次|一律)'
    r'|(?:我|我们|咱们)(?:一直|平常|平时|通常|一般|一向|经常|习惯|最近仍然|更|比较|很|最|只|不|并不|从不|一直不|都)*'
    r'(?:喜欢|偏好|讨厌|倾向(?:于)?|常用|惯用|用惯了|更愿意|习惯(?:于)?|过敏|叫(?![你他她它大家])|住在|来自|出生于|在.{1,24}(?:工作|上学)|是.{1,30}(?:工程师|教师|学生|家长|作者|设计师|程序员|开发者|医生))'
    r'|(?:我(?:的.{0,16}?)?|我们(?:的.{0,16}?)?)(?:名字|姓名|生日|出生日期|纪念日|时区|母语|职业|邮箱|家乡|所在地|首选|偏好|习惯|工作地点|公司|团队|部门|项目|宠物|孩子)'
    r'.{0,35}(?:是|叫做?|用|定为|改为|住在|位于|出生|上线|成立|采用|喜欢|不吃|过敏|[:：])'
    r'|^(?:我的)?(?:生日|姓名|时区|项目代号|工作语言|首选语言)(?:是|为|用|[:：])'
    r'|(?:公司|团队|项目|工作室|学校|组织|机构|协会)(?:已经|曾经|最早)?(?:在.{1,26}(?:上线|成立|创办|创立)|成立于|上线于|创立于|创办于)'
    r'|(?:长期|一贯|一直|始终|每次|今后|以后|往后|固定|默认|一律)(?:都|也|请|应|会|要|需要|为|是|采用|使用|改用|用|按|遵循|保持|遵守|优先|选择|统一|以|不|只)'
    r'|(?:长期|固定|默认|正式|共同|新的?)(?:约定|做法|规则|标准|要求)(?:是|为|采用|统一|[:：])'
    r'|^(?:from now on|going forward|in future|always|never|for future (?:reference|conversations))\b'
    r'|\bi\s+(?:(?:generally|usually|normally|always|really|strongly|personally)\s+)*(?:prefer|like|dislike|love|hate|tend to|am used to|live in|work (?:at|as)|am allergic to|was born in)\b'
    r'|\bi am (?:a|an) (?:\w+ ){0,3}(?:engineer|teacher|student|parent|author|designer|developer|doctor)\b'
    r'|\bmy\s+(?:\w+\s+){0,3}(?:name|birthday|pronouns|timezone|time zone|language|profession|hometown|project|team|pet|dog|cat)\s+(?:is|are|uses|was|goes by)\b'
    r'|\b(?:our|the)\s+(?:\w+\s+){0,3}(?:project|company|group|team)\s+(?:uses|is called|was (?:founded|launched))\b',
    re.IGNORECASE,
)


def _normalized(text):
    return unicodedata.normalize('NFKC', text).strip().replace('’', "'")


def is_memory_capability_query(message):
    """Recognize questions about how the assistant remembers across turns or chats."""
    for part in _SENTENCE.finditer(_normalized(message)):
        sentence = part[0].strip().rstrip('。.!！')
        if not _MEMORY_OVERVIEW.search(sentence) and (
                _MEMORY_CAPABILITY.search(sentence) or
                (_MEMORY_SUBJECT.search(sentence) and _MEMORY_INTERROGATIVE.search(sentence))):
            return True
    return False


NO_RECALL_RECORD = '我没找到与这件事相关的记忆。你可以给我一点线索，我们再接着聊。'
_PAST_TURN = r'(?:上次|上回|之前|以前|先前|曾经)'
_PERSONAL_RECALL = re.compile(
    rf'^(?:请问|能告诉我|请告诉我)?\s*(?:你(?:还|仍然)?记得[^,，:：。！？!?；;\r\n]{{0,24}}{_PAST_TURN}|'
    rf'你{_PAST_TURN}(?:告诉我|对我说|跟我说|和我约定)|'
    rf'(?:我|我们|咱们)(?:俩)?{_PAST_TURN}|{_PAST_TURN}(?:我|我们|咱们)(?:俩)?)'
    r'[^,，:：。！？!?；;\r\n]{0,75}(?:什么|哪(?:个|些|里|儿|次|天|种)|谁|几(?:个|号|次)|多少|吗|么|呢)$'
)
_RECALL_FORMAT = re.compile(r'(?:(?:只|直接|简单|简短地?)(?:回答|告诉我)'
                            r'(?:名字|名称|人名|地点|日期|时间|数字|结果|答案|一句话)?)?[。！!]?')


def is_standalone_recall_question(message):
    """Recognize a narrow request to retrieve a fact from a past interaction."""
    normalized = _normalized(message)
    if is_memory_capability_query(normalized):
        return False
    question, marker, tail = normalized.partition('?')
    if not marker:
        question = question.removesuffix('。')
    return bool(_PERSONAL_RECALL.fullmatch(question.strip()) and _RECALL_FORMAT.fullmatch(tail.strip()))


def is_memory_prompt_artifact(text):
    """Recognize injected memory instructions, source labels and capability explanations."""
    normalized = _normalized(text).lstrip('#*-• ').strip()
    return bool(_ARTIFACT.search(normalized) or _PASTED_SOURCE.search(normalized))


def user_text_blocks(message):
    """Yield contiguous user material outside quotes, pasted transcripts and code."""
    fence = ''
    pasted = False
    lines = []
    for line in message.splitlines(keepends=True):
        marker = _FENCE.match(line)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ''
        elif not fence and not line.strip():
            pasted = False
            if lines:
                lines.append(line)
            continue
        elif not fence and _PASTED_SOURCE.search(_normalized(line).lstrip('#*-• ').strip()):
            pasted = True
        elif not (fence or pasted or line.startswith(('    ', '\t')) or line.lstrip().startswith('>')):
            lines.append(line)
            continue
        if lines:
            yield ''.join(lines).strip()
            lines.clear()
    if lines:
        yield ''.join(lines).strip()


def memory_candidate_blocks(message):
    """Yield verbatim passages that can support a stable fact, preference or agreement."""
    if _DO_NOT_KEEP.search(_normalized(message)):
        return
    for block in user_text_blocks(message):
        start = None
        for part in _SENTENCE.finditer(block):
            normalized = _normalized(part[0])
            eligible = (not is_memory_prompt_artifact(normalized) and not is_memory_capability_query(normalized)
                        and not _MEMORY_OVERVIEW.search(normalized) and not _QUESTION.search(normalized)
                        and not _QUOTED_REQUEST.search(normalized)
                        and (_EXPLICIT_SAVE.search(normalized) or _STABLE.search(normalized)))
            if eligible:
                if start is None:
                    start = part.start()
                end = part.end()
            elif start is not None:
                yield block[start:end].strip()
                start = None
        if start is not None:
            yield block[start:end].strip()


def memory_candidate_text(message):
    """Return eligible text for a selective extraction, empty when no text qualifies."""
    return '\n'.join(memory_candidate_blocks(message))


def has_user_confirmed_agreement(text):
    """Distinguish a stated agreement from asking the assistant to invent one."""
    for part in _SENTENCE.finditer(_normalized(text)):
        sentence = part[0].strip()
        if not _QUESTION.search(sentence) and re.search(
                r'(?:我们|咱们|我).{0,35}(?:取名为|命名为|定为|决定用|约定(?:用|叫|为)|'
                r'确定(?:用|叫|为)|采用)|(?:名字|名称|代号)(?:是|叫|为)', sentence):
            return True
    return False


def has_shared_proposal(user, answer):
    """An explicit collaboration with a concrete proposed result, still unverified."""
    request = re.search(r'(?:一起|共同|我们|咱们).{0,50}(?:取.{0,6}名|起.{0,6}名|命名|做计划|设计|制作|规划)', user)
    outcome = re.search(r'(?:^|[。！？\n])\s*(?:那就叫|就叫|我们(?:就)?(?:约好|约定|用|叫|定为)|'
                        r'(?:名字|名称|方案|设计|规则)\s*[:：])', answer)
    return bool(request and outcome)
