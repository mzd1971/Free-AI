"""Provider usage receipts and display text for project runs."""

from decimal import Decimal, InvalidOperation
import re


_COUNTERS = ('prompt_tokens', 'completion_tokens', 'total_tokens', 'cached_tokens')


def provider_usage(value):
    if not isinstance(value, dict):
        return {}
    details = value.get('prompt_tokens_details')
    cache = details.get('cached_tokens') if isinstance(details, dict) else None
    candidates = {key: value.get(key) for key in _COUNTERS}
    candidates['cached_tokens'] = cache if cache is not None else value.get('prompt_cache_hit_tokens', candidates['cached_tokens'])
    usage = {key: count for key, count in candidates.items() if type(count) is int and 0 <= count < 2**63}
    if 'total_tokens' not in usage and {'prompt_tokens', 'completion_tokens'} <= usage.keys():
        usage['total_tokens'] = usage['prompt_tokens'] + usage['completion_tokens']
    currency = value.get('currency')
    amount = value.get('cost')
    if (isinstance(currency, str) and re.fullmatch('[A-Z]{3}', currency)
            and type(amount) in (int, float, str) and len(str(amount)) <= 80):
        try:
            price = Decimal(str(amount))
            if price.is_finite() and 0 <= price <= 10**9 and price.as_tuple().exponent >= -18:
                usage['cost'] = {'currency': currency, 'amount': str(price)}
        except (InvalidOperation, ValueError):
            pass
    return usage


class RequestUsage:
    def __init__(self, source):
        self.source = source
        self.requests = 0
        self.reported = 0
        self.tokens = {}
        self.field_reports = {}
        self.costs = {}
        self.cost_reports = 0

    def add(self, receipt):
        self.requests += 1
        if not receipt or not isinstance(receipt, dict):
            return
        self.reported += 1
        for key in _COUNTERS:
            number = receipt.get(key)
            if type(number) is int and 0 <= number < 2**64:
                self.tokens[key] = self.tokens.get(key, 0) + number
                self.field_reports[key] = self.field_reports.get(key, 0) + 1
        if self.source == 'api' and isinstance(cost := receipt.get('cost'), dict):
            validated = provider_usage({'cost': cost.get('amount'), 'currency': cost.get('currency')}).get('cost')
            if validated:
                currency = validated['currency']
                self.costs[currency] = self.costs.get(currency, Decimal(0)) + Decimal(validated['amount'])
                self.cost_reports += 1

    def export(self):
        return {'source': self.source, 'requests': self.requests, 'reported': self.reported,
                'tokens': dict(self.tokens), 'field_reports': dict(self.field_reports),
                'costs': {code: str(amount) for code, amount in self.costs.items()}, 'cost_reports': self.cost_reports}


def combine_request_usage(records):
    grouped = {}
    for receipt in records:
        source = receipt.get('source') if isinstance(receipt, dict) else None
        if source not in ('api', 'local'):
            continue
        total = grouped.setdefault(source, RequestUsage(source))
        for attr in ('requests', 'reported', 'cost_reports'):
            value = receipt.get(attr, 0)
            if type(value) is int and 0 <= value < 2**31:
                setattr(total, attr, getattr(total, attr) + value)
        for attr in ('tokens', 'field_reports'):
            values = receipt.get(attr)
            if not isinstance(values, dict):
                continue
            amounts = getattr(total, attr)
            for key in _COUNTERS:
                number = values.get(key)
                if type(number) is int and 0 <= number < 2**72:
                    amounts[key] = amounts.get(key, 0) + number
        costs = receipt.get('costs')
        if source == 'api' and isinstance(costs, dict):
            for code, amount in costs.items():
                cost = provider_usage({'cost': amount, 'currency': code}).get('cost')
                if cost:
                    total.costs[code] = total.costs.get(code, Decimal(0)) + Decimal(cost['amount'])
    return [total.export() for total in grouped.values() if total.requests]


def usage_lines(context, requests, *, cumulative=False):
    lines = []
    if isinstance(context, dict) and type(used := context.get('used')) is int:
        limit = context.get('limit')
        capacity = f' / {limit:,}' if type(limit) is int else ''
        units = '字节' if context.get('unit') == 'bytes' else 'tokens'
        lines.append(f'最近上下文  {used:,}{capacity} {units} · {context.get("source", "")}'.rstrip(' ·'))
    if not isinstance(requests, dict) or type(count := requests.get('requests')) is not int or count < 1:
        return lines
    reported = requests.get('reported', 0)
    prefix = ('目标累计 · API' if requests.get('source') == 'api' else '目标累计 · 本机') if cumulative else '本轮模型'
    lines.append(f'{prefix}请求 {count} 次 · {reported} 次返回用量')
    tokens = requests.get('tokens') if isinstance(requests.get('tokens'), dict) else {}
    coverage = requests.get('field_reports') if isinstance(requests.get('field_reports'), dict) else {}
    amounts = [f'{title} {tokens[key]:,}' + ('（部分）' if coverage.get(key) != count else '')
               for key, title in zip(_COUNTERS, ('输入', '输出', '总计', '缓存命中'))
               if type(tokens.get(key)) is int]
    if amounts:
        lines.append('tokens · ' + ' · '.join(amounts))
    if requests.get('source') == 'api':
        costs = requests.get('costs') if isinstance(requests.get('costs'), dict) else {}
        billed = '、'.join(f'{code} {amount}' for code, amount in sorted(costs.items()))
        if billed and requests.get('cost_reports') != count:
            billed += '（部分请求）'
        lines.append('服务方费用 ' + (billed or '未返回'))
    return lines
