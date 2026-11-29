"""User-enabled acceptance command for a single local workspace."""
import hashlib
import os
from pathlib import Path

from project_verification import parse_command


MAX_REPAIR_ATTEMPTS = 2
REPAIR_LIMIT_CEILING = 5


def _setting(workspace):
    folder = Path(workspace).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError('请先选择项目目录。')
    identity = os.path.normcase(str(folder)).encode('utf-8')
    return 'fixed_project_check.' + hashlib.sha256(identity).hexdigest()


def load_project_check(sessions, workspace):
    policy = sessions.get(_setting(workspace), '')
    command = policy.get('command', '') if isinstance(policy, dict) else policy
    if command:
        parse_command(command)
    return command


def load_repair_limit(sessions, workspace):
    policy = sessions.get(_setting(workspace), '')
    limit = policy.get('repair_limit', 0) if isinstance(policy, dict) else MAX_REPAIR_ATTEMPTS if policy else 0
    if type(limit) is not int or not 0 <= limit <= REPAIR_LIMIT_CEILING:
        raise ValueError('自动续修轮数无效，请重新配置固定检查。')
    return limit


def save_project_check(sessions, workspace, command, *, repair_limit=None):
    if not isinstance(command, str):
        raise ValueError('请输入验收命令，或留空停用。')
    command = command.strip()
    if command:
        parse_command(command)
    if repair_limit is not None and (type(repair_limit) is not int or not 0 <= repair_limit <= REPAIR_LIMIT_CEILING):
        raise ValueError('自动续修轮数超出设置范围。')
    policy = {'command': command, 'repair_limit': repair_limit} if command and repair_limit is not None else command
    sessions.set(_setting(workspace), policy)
