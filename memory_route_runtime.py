"""Fixed local assets and prompt for the DeepSeek memory classifier."""

from pathlib import Path

from capability_manager import _hash


ROUTER_FILENAME = 'deepseek-memory-lora.gguf'
ROUTER_SHA256 = '23ef776cdab439b1290374c0735f3f57829588889f7d520bf06da9354ac11eaf'
ROUTER_SIZE = 2187168
ROUTER_MODEL_ID = 'text-deepseek-r1-1-5b'
BASE_SHA256 = '88e62a805cf0e89cddd2c9fe1aa93a4cef69cc4a3b2ff1bb44dc3c17240f5d57'
BASE_SIZE = 1189281376
BASE_BOS = 151646
MAX_OUTPUT_TOKENS = 48

_TASK = (
    '给这条用户消息分类，只输出一个字母。A=保存新记忆，用户明确表达长期习惯或共同约定。'
    'B=忽略，不保存，适用于当前任务、临时安排、引用、问题或猜测。'
    'C=更正已有记忆，用户明确说明原记录需要用新的长期内容替代。\n用户消息：'
)
_CONTROL_MARKERS = ('<｜', '<|', '<think>', '</think>', '<tool_call>', '</tool_call>')


class MemoryRoutingUnavailable(RuntimeError):
    """The local classifier could not produce a trusted memory decision."""


def _routing_path(manager):
    root = getattr(manager, 'root', None)
    if root is not None:
        return Path(root) / 'memory-routing' / ROUTER_FILENAME
    return None


def routing_configured(manager):
    path = _routing_path(manager)
    if path is None:
        return False
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        # An inaccessible installation must still fail closed.
        return True
    return True


def verified_router(manager, cancel_event=None):
    path = _routing_path(manager)
    if (path is None or not path.is_file() or path.stat().st_size != ROUTER_SIZE
            or _hash(path, cancel_event) != ROUTER_SHA256):
        raise MemoryRoutingUnavailable('本地记忆分类适配器缺失或校验失败。')
    return path


def routing_prompt(message):
    if not isinstance(message, str) or not message.strip() or '\0' in message:
        raise MemoryRoutingUnavailable('本地记忆分类需要有效的用户消息。')
    if any(marker in message for marker in _CONTROL_MARKERS):
        raise MemoryRoutingUnavailable('用户消息包含模型控制标记。')
    # Match the checkpoint's training template and prompt_ids() prefill.
    return ('<｜begin▁of▁sentence｜><｜User｜>' + _TASK + message
            + '<｜Assistant｜><think>\n</think>\n\n')
