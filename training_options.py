"""Validation and local storage for the training workbench's advanced settings."""

import json
import unicodedata


DEFAULT_SYSTEM_PROMPT = '你是一个中文助手。请准确、简洁地回答；不确定时说明不确定，不要编造已执行的操作。'
DEFAULT_OPTIONS = {
    'system_prompt': DEFAULT_SYSTEM_PROMPT,
    'temperature': .7,
    'max_new_tokens': None,
    'top_k': 20,
    'top_p': .8,
    'min_p': None,
    'repetition_penalty': None,
    'response_schema': None,
    'notes': '',
}
ACTIVE_KEY = 'trainer_advanced_options'
PRESETS_KEY = 'trainer_advanced_presets'
MAX_SCHEMA_BYTES = 24 * 1024
SCHEMA_FIELDS = {
    'object': {'properties', 'required', 'additionalProperties'},
    'array': {'items', 'minItems', 'maxItems'},
    'string': {'enum', 'minLength', 'maxLength'},
    'integer': set(), 'number': set(), 'boolean': set(), 'null': set(),
}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'JSON 中有重复字段「{key}」。')
        result[key] = value
    return result


def _check_schema(schema, depth=0):
    if depth > 12 or not isinstance(schema, dict):
        raise ValueError('结构规则必须是对象，嵌套最多 12 层。')
    kind = schema.get('type')
    if not isinstance(kind, str) or kind not in SCHEMA_FIELDS:
        raise ValueError('每条结构规则都需要一个类型，例如 object、array 或 string。')
    unsupported = schema.keys() - (SCHEMA_FIELDS[kind] | {'type', 'title', 'description'})
    if unsupported:
        raise ValueError('结构化输出暂不支持这些字段：' + '、'.join(sorted(map(str, unsupported))))
    if any(key in schema and not isinstance(schema[key], str) for key in ('title', 'description')):
        raise ValueError('规则标题和说明应为文字。')
    if kind == 'object':
        properties = schema.get('properties', {})
        required = schema.get('required', [])
        if (not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties)
                or not isinstance(required, list) or any(not isinstance(key, str) or key not in properties for key in required)
                or len(required) != len(set(required)) or type(schema.get('additionalProperties', True)) is not bool):
            raise ValueError('对象规则需要有效的 properties、required 和布尔型 additionalProperties。')
        for child in properties.values():
            _check_schema(child, depth + 1)
    elif kind == 'array':
        if 'items' not in schema:
            raise ValueError('数组规则需要用 items 说明每一项的类型。')
        _check_schema(schema['items'], depth + 1)
        _check_schema_length(schema, 'minItems', 'maxItems')
    elif kind == 'string':
        _check_schema_length(schema, 'minLength', 'maxLength')
        if 'enum' in schema:
            choices = schema['enum']
            if (not isinstance(choices, list) or not choices or any(not isinstance(item, str) for item in choices)
                    or len(choices) != len(set(choices))):
                raise ValueError('enum 应为非空且不重复的文字选项列表。')


def _check_schema_length(schema, minimum, maximum):
    low, high = schema.get(minimum, 0), schema.get(maximum, 2048)
    if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 2048:
        raise ValueError(f'{minimum} 和 {maximum} 须是 0–2048 的整数，最小值不能超过最大值。')


def _validated_schema(value):
    try:
        _check_schema(value)
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        size = len(encoded.encode('utf-8'))
    except (TypeError, RecursionError, UnicodeError) as error:
        raise ValueError('结构规则必须是可保存的 JSON 对象。') from error
    if size > MAX_SCHEMA_BYTES:
        raise ValueError('结构规则最多 24 KiB。')
    return json.loads(encoded)


def parse_response_schema(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('请填写 JSON 结构规则。')
    if len(text) > MAX_SCHEMA_BYTES:
        raise ValueError('结构规则最多 24 KiB。')
    try:
        schema = json.loads(text, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError('结构规则不是有效的 JSON，请检查引号、逗号和括号。') from error
    return _validated_schema(schema)


def normalize_training_options(value):
    if not isinstance(value, dict) or value.keys() - DEFAULT_OPTIONS.keys():
        raise ValueError('训练高级配置格式有误。')
    config = {**DEFAULT_OPTIONS, **value}
    for key, title, limit in (('system_prompt', '系统提示词', 8000), ('notes', '实验笔记', 4000)):
        text = config[key]
        if not isinstance(text, str) or len(text) > limit or '\x00' in text:
            raise ValueError(f'{title}最多 {limit} 字，且不能包含空字符。')
        try:
            text.encode('utf-8')
        except UnicodeError as error:
            raise ValueError(f'{title}包含无效字符。') from error
    tokens = config['max_new_tokens']
    if tokens is not None and (type(tokens) is not int or not 1 <= tokens <= 2048):
        raise ValueError('回答长度上限须为 1–2048 的整数。')
    if type(config['top_k']) is not int or not 0 <= config['top_k'] <= 200:
        raise ValueError('Top K 须为 0–200 的整数，0 表示关闭。')
    for key, title, low, high in (('temperature', '温度', 0, 2), ('top_p', 'Top P', .0001, 1),
                                  ('min_p', '最小 P', 0, 1), ('repetition_penalty', '重复惩罚', .1, 2)):
        number = config[key]
        if number is None and key != 'temperature':
            continue
        if type(number) not in (int, float) or not low <= number <= high:
            raise ValueError(f'{title}须在 {low:g}–{high:g} 之间。')
        config[key] = float(number)
    if config['response_schema'] is not None:
        config['response_schema'] = _validated_schema(config['response_schema'])
    return config


def load_active_training_options(settings):
    try:
        return normalize_training_options(settings.get(ACTIVE_KEY, {}))
    except ValueError:
        return DEFAULT_OPTIONS.copy()


def save_active_training_options(settings, value):
    normalized = normalize_training_options(value)
    settings.set(ACTIVE_KEY, normalized)
    return normalized


def load_training_presets(settings):
    saved = settings.get(PRESETS_KEY, {})
    if not isinstance(saved, dict):
        return {}
    presets = {}
    for name, value in saved.items():
        if isinstance(name, str) and name:
            try:
                presets[name] = normalize_training_options(value)
                presets[name]['notes'] = ''
            except ValueError:
                pass
    return presets


def save_training_preset(settings, name, value):
    name = unicodedata.normalize('NFC', name.strip()) if isinstance(name, str) else ''
    if not 1 <= len(name) <= 40 or any(unicodedata.category(char).startswith('C') for char in name):
        raise ValueError('预设名须为 1–40 个可显示字符。')
    presets = load_training_presets(settings)
    if name.casefold() in {'默认', '默认设置', '默认配置', '当前配置', *(key.casefold() for key in presets)}:
        raise ValueError('已有同名预设，请使用其他名称。')
    if len(presets) >= 30:
        raise ValueError('最多可保存 30 个自定义预设。')
    presets[name] = {**normalize_training_options(value), 'notes': ''}
    settings.set(PRESETS_KEY, presets)
    return name
