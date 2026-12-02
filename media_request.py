"""Recognize explicit media requests before sending ordinary chat to a model."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class MediaRequest:
    kind: str
    prompt: str
    seconds: int | None = None


_VIDEO_NAMES = ('视频', '短视频')
_IMAGE_NAMES = ('图片', '图像', '插画', '图画', '图')
_MEDIA_NAME = '|'.join((*_VIDEO_NAMES, *_IMAGE_NAMES))
_COMMAND = re.compile(r'/(?P<name>视频|图片|(?ai:video|image))(?:(?:\s*[:：]\s*|\s+)(?P<prompt>.*))?', re.S)
_REQUEST_START = re.compile(
    r'(?:(?:请|麻烦)\s*)?(?:(?:帮我|帮忙|给我|为我|替我)\s*)?(?P<verb>生成|制作|创建|绘制|画|做)\s*'
)
_HEADING_REQUEST = re.compile(rf'(?P<name>{_MEDIA_NAME})\s*[:：]\s*(?P<prompt>.*)', re.S)
_TRAILING_REQUEST = re.compile(rf'(?P<prompt>[^。！？?!:：\r\n`]*?)(?P<name>{_MEDIA_NAME})(?:吧)?')
_SINGLE_ITEM = re.compile(r'(?:一|1|１)\s*(?:小段|个|段|部|支|条|张|幅|帧)\s*')
_CHINESE_SECONDS = dict(zip('一二三四五六七八九十', range(1, 11)), 两=2)
_LEADING_SECONDS = re.compile(
    rf'(?P<seconds>\d+|[{"".join(_CHINESE_SECONDS)}])\s*秒(?:钟)?(?![钟前后内时])\s*(?:的\s*)?[，,：:]?\s*'
)
_NON_MEDIA = re.compile(r'脚本|剧本|分镜|教程|提示词|方案|计划|策划|模板|操作步骤|工作流|示例代码|代码示例|代码片段')
_DISCUSSION = re.compile(r'^(?:怎么|怎样|如何|什么|为什么|多少|哪种|哪个|几秒|能否|是否|说明|解释|讲解|讨论|推荐|分析|比较)')
_MEDIA_MENTION = re.compile(rf'^(?:{_MEDIA_NAME})(?:的|和|与|还是|或者|以及|并|可以|需要|[、，,])')
_AMBIGUOUS_PROMPTS = frozenset((*_VIDEO_NAMES, *_IMAGE_NAMES, '一个', '我', '你', '它', '这', '那', '这个', '那个',
                               '这种', '那种', '上面', '上述', '以下'))


def _request(kind, prompt):
    if kind == 'video' and (duration := _LEADING_SECONDS.match(prompt)):
        value = duration['seconds']
        try:
            seconds = _CHINESE_SECONDS[value] if value in _CHINESE_SECONDS else int(value)
        except ValueError:
            return None
        return MediaRequest(kind, prompt[duration.end():], seconds)
    return MediaRequest(kind, prompt)


def parse_media_request(text) -> MediaRequest | None:
    if not isinstance(text, str):
        return None
    text = text.strip()
    command = _COMMAND.fullmatch(text)
    if command:
        kind = 'video' if command['name'].lower() in ('视频', 'video') else 'image'
        return _request(kind, (command['prompt'] or '').strip())

    start = _REQUEST_START.match(text)
    if not start or '?' in text or '？' in text:
        return None
    body = text[start.end():].rstrip('。！!').rstrip()
    heading = _HEADING_REQUEST.fullmatch(body)
    if heading:
        noun, prompt = heading['name'], heading['prompt'].strip()
    else:
        trailing = _TRAILING_REQUEST.fullmatch(body)
        if trailing is None:
            return None
        noun = trailing['name']
        detail = trailing['prompt']
        item = _SINGLE_ITEM.match(detail)
        # Single-character verbs can also start an ordinary sentence, such as "画家正在...".
        if (start['verb'] in ('画', '做') and item is None) or detail.startswith(('了', '过', '着', '的')):
            return None
        prompt = (detail[item.end():] if item else detail).strip().removesuffix('的').rstrip()

    if (not prompt or prompt in _AMBIGUOUS_PROMPTS or prompt.endswith(('吗', '么', '可否', '行不行', '好不好'))
            or '`' in prompt or _NON_MEDIA.search(prompt) or _DISCUSSION.match(prompt) or _MEDIA_MENTION.match(prompt)):
        return None
    if noun in _VIDEO_NAMES:
        if start['verb'] in ('画', '绘制'):
            return None
        return _request('video', prompt)
    return _request('image', prompt)
