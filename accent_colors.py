"""Accent and neutral selection presets for the desktop client's palettes."""


ACCENT_CHOICES = {
    '跟随皮肤': 'default',
    '蓝色': 'blue',
    '紫色': 'purple',
    '青绿色': 'teal',
    '橙色': 'orange',
}

NEUTRAL_CHOICES = {'跟随当前配色': 'default', '冷灰': 'cool', '暖灰': 'warm'}

_PRESETS = {
    'blue': (('#2257bd', '#285dd0'), ('#bfd3ff', '#3765ba')),
    'purple': (('#6942bc', '#7145c4'), ('#dccaff', '#7348ca')),
    'teal': (('#06695e', '#08766a'), ('#91e7d5', '#0f7167')),
    'orange': (('#9d4513', '#a94d17'), ('#ffccad', '#a54d24')),
}

_NEUTRAL_PRESETS = {
    'cool': (('#e8ecf1', '#202937', '#dce2ea'), ('#353b44', '#f0f3f7', '#444d59')),
    'warm': (('#eee9e3', '#332b24', '#e6ddd3'), ('#403a36', '#f4ede8', '#514841')),
}


def _blend(base, color, weight):
    channels = [round(int(base[i:i + 2], 16) * (1 - weight) + int(color[i:i + 2], 16) * weight)
                for i in (1, 3, 5)]
    return '#' + ''.join(f'{channel:02x}' for channel in channels)


def accent_palette(base, theme, choice):
    """Override interaction colors while keeping surfaces and status colors from the skin."""
    if not isinstance(choice, str) or choice not in _PRESETS:
        return base
    dark = theme != 'light'
    light_pair, dark_pair = _PRESETS[choice]
    emphasis, fill = dark_pair if dark else light_pair
    return {
        **base,
        'accent': emphasis,
        'focus': emphasis,
        'tint': _blend(base['side'], emphasis, .15 if dark else .08),
        'primary_bg': fill,
        'primary_fg': '#ffffff',
        'primary_hover': _blend(fill, '#000000', .12),
        'switch_on': fill,
        'selected_bg': _blend(base['side'], fill, .30 if dark else .13),
        'selected_fg': emphasis,
        'selection_bg': _blend(base['input'], fill, .35 if dark else .18),
        'selection_fg': emphasis,
    }


def neutral_palette(base, theme, choice):
    """Apply a muted treatment to selected controls."""
    if not isinstance(choice, str) or choice not in _NEUTRAL_PRESETS:
        return base
    light, dark = _NEUTRAL_PRESETS[choice]
    background, foreground, hover = light if theme == 'light' else dark
    return {**base, 'selected_bg': background, 'selected_fg': foreground, 'selected_hover': hover}
