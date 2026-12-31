# -*- coding: utf-8 -*-
"""播放类快捷键：动作表、键名规范化和 Tk / mpv 双端映射。

第一期只开放“播放 / 切句 / 缩放”这几类，固定键（保存、撤销、删除、拆分、Esc 等）
不在本表里，避免和单元格编辑、对话框冲突。

键名统一用 Tk 的“修饰键-keysym”写法保存，例如：
    space / s / d / Control-l / Up / Control-equal / F5 / Control-Shift-s
显示时转成 Space / S / D / Ctrl+L / ↑ / Ctrl+= / F5 / Ctrl+Shift+S。
"""
import ctypes
import re
import sys

MODS = ('Control', 'Shift', 'Alt')
MOD_DISPLAY = {'Control': 'Ctrl', 'Shift': 'Shift', 'Alt': 'Alt'}
MOD_MPV = {'Control': 'ctrl', 'Shift': 'shift', 'Alt': 'alt'}

# 固定功能占用的键：自定义时不允许覆盖
RESERVED_SPECS = (
    'Control-s', 'Control-Shift-s', 'Control-z', 'Control-y', 'Control-Shift-z',
    # 右侧固定标签页快捷键；不能被播放类自定义键覆盖。
    'Control-1', 'Control-2', 'Control-3',
    'g', 'n', 'Escape', 'Delete', 'Shift-Return', 'Control-Shift-Up', 'Control-Shift-Down', 'F2',
    # 固定播放键：速度 / 前后 5 秒 / B 草稿单帧微调
    'z', 'x', 'c', '1', '2', '3', '4', 'Left', 'Right',
    'Alt-Left', 'Alt-Right', 'Alt-Up', 'Alt-Down', 'Alt-minus', 'Alt-equal', 'Alt-plus', 'Alt-m',
    'bracketleft', 'bracketright', 'f', 'p', 'h',
)

# 单元格编辑 / 对话框专用，录键时直接拒绝
BLOCKED_KEYSYMS = {
    'Escape', 'Return', 'KP_Enter', 'Tab', 'ISO_Left_Tab', 'BackSpace',
}

MODIFIER_KEYSYMS = {
    'Control_L', 'Control_R', 'Shift_L', 'Shift_R', 'Alt_L', 'Alt_R',
    'Super_L', 'Super_R', 'Meta_L', 'Meta_R', 'Caps_Lock', 'Num_Lock',
}

BACKGROUND_KEYS = {'space', 'Up', 'Down', 'Left', 'Right', 'Home', 'End',
                   'Prior', 'Next', 'Insert', 'Delete'}

PUNCT_KEYS = {'equal', 'minus', 'comma', 'period', 'slash', 'semicolon',
              'apostrophe', 'bracketleft', 'bracketright', 'backslash', 'grave'}

KP_KEYS = {'KP_Add', 'KP_Subtract', 'KP_Multiply', 'KP_Divide', 'KP_Decimal',
           'KP_0', 'KP_1', 'KP_2', 'KP_3', 'KP_4', 'KP_5', 'KP_6', 'KP_7', 'KP_8', 'KP_9'}

KEY_DISPLAY = {
    'space': 'Space', 'Up': '↑', 'Down': '↓', 'Left': '←', 'Right': '→',
    'Home': 'Home', 'End': 'End', 'Prior': 'PageUp', 'Next': 'PageDown',
    'Insert': 'Insert', 'Delete': 'Delete',
    'equal': '=', 'plus': '+', 'minus': '-', 'comma': ',', 'period': '.',
    'slash': '/', 'semicolon': ';', 'apostrophe': "'", 'bracketleft': '[',
    'bracketright': ']', 'backslash': '\\', 'grave': '`',
    'KP_Add': '小键盘+', 'KP_Subtract': '小键盘-', 'KP_Multiply': '小键盘*',
    'KP_Divide': '小键盘/', 'KP_Decimal': '小键盘.',
    **{f'KP_{i}': f'小键盘{i}' for i in range(10)},
}

KEY_MPV = {
    'space': 'space', 'Up': 'up', 'Down': 'down', 'Left': 'left', 'Right': 'right',
    'Home': 'home', 'End': 'end', 'Prior': 'pgup', 'Next': 'pgdn',
    'Insert': 'ins', 'Delete': 'del',
    'equal': '=', 'plus': '+', 'minus': '-', 'comma': ',', 'period': '.',
    'slash': '/', 'semicolon': ';', 'apostrophe': "'", 'bracketleft': '[',
    'bracketright': ']', 'backslash': '\\', 'grave': '`',
    'KP_Add': 'kp_add', 'KP_Subtract': 'kp_subtract', 'KP_Multiply': 'kp_multiply',
    'KP_Divide': 'kp_divide', 'KP_Decimal': 'kp_dec',
    **{f'KP_{i}': f'kp{i}' for i in range(10)},
}


class Action:
    def __init__(self, aid, label, default, default_tk, default_mpv):
        self.id = aid
        self.label = label
        self.default = default
        self.default_tk = list(default_tk)
        self.default_mpv = list(default_mpv)


# 第一期：播放 / 切句 / 缩放（默认值必须和原来硬编码的一模一样）
PLAYBACK_ACTIONS = [
    Action('play_pause', '播放 / 暂停', 'space', ('<space>',), ('space',)),
    Action('play_a', '从 A 点播放一遍', 's', ('<s>', '<S>'), ('s',)),
    Action('play_b', '句尾试听', 'd', ('<d>', '<D>'), ('d',)),
    Action('play_tail_audio', '句尾音频（无画面）', 'e', ('<e>', '<E>'), ('e',)),
    Action('play_full_block', '整句视频', 'F5', ('<F5>',), ('F5',)),
    Action('play_full_block_audio', '整句音频', 'F6', ('<F6>',), ('F6',)),
    Action('play_interval_audio', '区间音频', 'w', ('<w>', '<W>'), ('w', 'W')),
    Action('loop', '字幕行循环 开 / 关', 'Control-l',
           ('<Control-l>', '<Control-L>'), ('ctrl+l',)),
    Action('follow_loop', '跟读循环 开 / 关', 'Control-Shift-l',
           ('<Control-Shift-l>', '<Control-Shift-L>'), ('ctrl+shift+l',)),
    Action('prev_line', '上一句', 'Up', ('<Up>',), ('up',)),
    Action('next_line', '下一句', 'Down', ('<Down>',), ('down',)),
    Action('zoom_in', '放大时间轴', 'Control-equal',
           ('<Control-equal>', '<Control-plus>', '<Control-KP_Add>'), ('ctrl+=', 'ctrl+kp_add')),
    Action('zoom_out', '缩小时间轴', 'Control-minus',
           ('<Control-minus>', '<Control-KP_Subtract>'), ('ctrl+-', 'ctrl+kp_subtract')),
    Action('zoom_all', '显示全部', 'Control-0',
           ('<Control-Key-0>', '<Control-KP_0>'), ('ctrl+0',)),
]

ACTIONS = {a.id: a for a in PLAYBACK_ACTIONS}


def _split_spec(spec):
    parts = [p for p in str(spec).split('-') if p]
    if len(parts) < 2:
        return [], parts[0] if parts else ''
    return parts[:-1], parts[-1]


def _parse(spec):
    mods, key = _split_spec(spec)
    if any(m not in MODS for m in mods):
        raise ValueError('修饰键不正确')
    if len(set(mods)) != len(mods):
        raise ValueError('修饰键重复')
    return mods, key


def _valid_key(key):
    if len(key) == 1 and (key.isalpha() or key.isdigit()):
        return True
    if key in BACKGROUND_KEYS or key in PUNCT_KEYS or key in KP_KEYS:
        return True
    return bool(re.fullmatch(r'F([1-9]|1[0-9]|2[0-4])', key))


def _tk_for(mods, key):
    """生成 Tk 绑定序列；字母同时给大小写两个变体（和原来的硬编码一致）"""
    if not _valid_key(key):
        return []
    prefix = ''.join(f'{m}-' for m in mods)
    if len(key) == 1 and key.isalpha():
        return [f'<{prefix}{key.lower()}>', f'<{prefix}{key.upper()}>']
    if len(key) == 1 and key.isdigit():
        return [f'<{prefix}Key-{key}>']
    return [f'<{prefix}{key}>']


def _mpv_for(mods, key):
    if not _valid_key(key):
        return []
    if len(key) == 1 and key.isalpha():
        base = key.lower()
    elif len(key) == 1 and key.isdigit():
        base = key
    elif re.fullmatch(r'F([1-9]|1[0-9]|2[0-4])', key):
        base = key.upper()                       # mpv 的 F 键名是大写：F5 / F10
    else:
        base = KEY_MPV.get(key)
        if not base:
            return []
    return ['+'.join([MOD_MPV[m] for m in mods] + [base])]


def display_spec(spec):
    try:
        mods, key = _parse(spec)
    except ValueError:
        return str(spec)
    if len(key) == 1 and key.isalpha():
        name = key.upper()
    elif len(key) == 1 and key.isdigit():
        name = key
    else:
        name = KEY_DISPLAY.get(key, key)
    return '+'.join([MOD_DISPLAY.get(m, m) for m in mods] + [name])


def validate_spec(spec):
    """返回错误说明；空字符串表示可用（不检查冲突）"""
    try:
        mods, key = _parse(spec)
    except ValueError as e:
        return str(e)
    if key in BLOCKED_KEYSYMS:
        return '这个键在单元格编辑 / 对话框里有固定用途，不能绑定'
    if not _valid_key(key):
        return '这个键不能用于快捷键'
    if not _mpv_for(mods, key):
        return '这个键在播放器窗口里不可用'
    return ''


class KeyMap:
    """当前生效的键位。默认值 + 偏好里的覆盖项，坏值自动回退默认。"""

    def __init__(self, saved=None):
        self.specs = {a.id: a.default for a in PLAYBACK_ACTIONS}
        if not isinstance(saved, dict):
            return
        for aid, spec in saved.items():
            if aid not in ACTIONS or not isinstance(spec, str):
                continue
            if validate_spec(spec):
                continue
            if self._reserved_hit(spec):
                continue
            if any(self._overlap(o, spec) for o in ACTIONS if o != aid):
                continue
            self.specs[aid] = spec

    def action_ids(self):
        return [a.id for a in PLAYBACK_ACTIONS]

    def label(self, aid):
        return ACTIONS[aid].label

    def spec(self, aid):
        return self.specs.get(aid, ACTIONS[aid].default)

    def is_default(self, aid):
        return self.spec(aid) == ACTIONS[aid].default

    def is_canvas_only(self, aid):
        """自定义成“单个键”的播放动作只在波形画布有焦点时生效。

        默认键（Space / S / D / F5 / ↑ / ↓ 等）保持原来的全局行为；
        只有用户主动改成无修饰单键时才收窄到画布，避免影响表格/输入框打字。
        """
        if aid not in ACTIONS:          # 固定键（←/→、[/]、Z/X/C 等）不是自定义动作
            return False
        if self.is_default(aid):
            return False
        try:
            mods, _key = _parse(self.spec(aid))
        except ValueError:
            return False
        return not mods

    def display(self, aid):
        return display_spec(self.spec(aid))

    def tk_sequences(self, aid):
        a = ACTIONS[aid]
        spec = self.spec(aid)
        if spec == a.default:
            return list(a.default_tk)
        return _tk_for(*_parse(spec))

    def mpv_keys(self, aid):
        a = ACTIONS[aid]
        spec = self.spec(aid)
        if spec == a.default:
            return list(a.default_mpv)
        return _mpv_for(*_parse(spec))

    def mpv_map(self):
        """mpv 键名 -> 动作名（固定动作由编辑器另外补上）"""
        m = {}
        for a in PLAYBACK_ACTIONS:
            for k in self.mpv_keys(a.id):
                m[k] = a.id
        return m

    def to_dict(self):
        return {a.id: self.specs[a.id] for a in PLAYBACK_ACTIONS}

    def set(self, aid, spec):
        if aid in ACTIONS:
            self.specs[aid] = spec

    def reset(self, aid):
        if aid in ACTIONS:
            self.specs[aid] = ACTIONS[aid].default

    def reset_all(self):
        for a in PLAYBACK_ACTIONS:
            self.specs[a.id] = a.default

    def _reserved_seqs(self):
        out = set()
        for spec in RESERVED_SPECS:
            try:
                out.update(_tk_for(*_parse(spec)))
            except ValueError:
                pass
        return out

    def _reserved_hit(self, spec):
        try:
            seqs = set(_tk_for(*_parse(spec)))
        except ValueError:
            return True
        return bool(seqs & self._reserved_seqs())

    def _overlap(self, other_aid, spec):
        try:
            mods, key = _parse(spec)
            om, ok = _parse(self.spec(other_aid))
        except ValueError:
            return True
        seqs = set(_tk_for(mods, key))
        if seqs & set(self.tk_sequences(other_aid)):
            return True
        # 同一个键 + 修饰键互相包含（Ctrl+L 与 Ctrl+Shift+L）在 Tk 里可能同时命中：
        # 保守算冲突，避免“按下后到底触发哪个”说不清
        if key.lower() == ok.lower():
            a, b = set(mods), set(om)
            if a and b and (a <= b or b <= a):
                return True
        return False

    def conflict(self, aid, spec):
        """返回冲突对象的中文说明；空字符串表示没冲突。"""
        err = validate_spec(spec)
        if err:
            return err
        if self._reserved_hit(spec):
            return '这个键已经被固定功能占用'
        for other in ACTIONS:
            if other == aid:
                continue
            if self._overlap(other, spec):
                return f'这个键已经绑定给「{self.label(other)}」'
        return ''

    def assign(self, aid, spec):
        """只做赋值，冲突检查由调用方先做"""
        if aid in ACTIONS and not self.conflict(aid, spec):
            self.specs[aid] = spec
            return True
        return False


def _physical_mods():
    """Windows：以真实按键状态判断 Ctrl/Shift/Alt。

    Tk 的 event.state 在部分输入法 / 键盘 / 远程桌面环境下会带假修饰位，
    导致录一个普通字母却被存成 Alt+字母 或 Ctrl+字母。这里以系统当前按键为准；
    非 Windows 或查询失败时返回 None，继续用 event.state。
    """
    if sys.platform != 'win32':
        return None
    try:
        u = ctypes.windll.user32
        return (bool(u.GetAsyncKeyState(0x11) & 0x8000),   # VK_CONTROL
                bool(u.GetAsyncKeyState(0x10) & 0x8000),   # VK_SHIFT
                bool(u.GetAsyncKeyState(0x12) & 0x8000))   # VK_MENU (Alt)
    except Exception:
        return None


def spec_from_event(event):
    """把一次 KeyPress 事件转成规范键名；返回 (spec, 错误说明)。"""
    ks = getattr(event, 'keysym', '')
    state = int(getattr(event, 'state', 0) or 0)
    if ks in MODIFIER_KEYSYMS:
        return '', '单独按修饰键不算'
    if ks in BLOCKED_KEYSYMS:
        return '', '这个键在单元格编辑 / 对话框里有固定用途'
    ctrl = bool(state & 0x0004)
    shift = bool(state & 0x0001)
    alt = bool(state & 0x0008) or bool(state & 0x20000)     # Windows 的 Alt 可能是 0x20000
    physical = _physical_mods()
    if physical is not None:
        ctrl, shift, alt = physical
    if not _valid_key(ks):
        return '', '这个键不能用于快捷键'
    key = ks.lower() if len(ks) == 1 and ks.isalpha() else ks
    mods = []
    if ctrl:
        mods.append('Control')
    # 只按 Shift + 字母 = 普通字母；Shift 在带 Ctrl / Alt 时保留
    if shift and (ctrl or alt or not (len(ks) == 1 and ks.isalpha())):
        mods.append('Shift')
    if alt:
        mods.append('Alt')
    spec = '-'.join(mods + [key])
    err = validate_spec(spec)
    if err:
        return '', err
    return spec, ''
