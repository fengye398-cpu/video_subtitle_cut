# -*- coding: utf-8 -*-
"""DeepSeek 网页半自动窗口。

只做三件事：
1. 在独立 WebView2 profile 中打开 chat.deepseek.com，用户自己登录；
2. 把当前字幕原文填入 DeepSeek 输入框；
3. 允许用户复制原文作为填写失败时的兜底。

不自动发送、不抓取回答、不跳外部浏览器、不保存账号密码。
"""
from __future__ import annotations

import ctypes
import json
import queue
import re
import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox

from config.settings import app_config
from config.user_paths import settings_path
from ui.editor import editor_log as elog
from ui.editor.winforms_webview import WinFormsWebView

try:
    from icon_manager import set_window_icon
except Exception:
    def set_window_icon(window, *args, **kwargs):
        pass

DEEPSEEK_URL = 'https://chat.deepseek.com/'
PROFILE_DIR = Path.home() / '.video_subtitle_app' / 'web_ai' / 'deepseek'
DEFAULT_INPUT_SELECTORS = [
    'textarea[placeholder]',
    'div[contenteditable="true"]',
    '[contenteditable="true"]',
    '[role="textbox"]',
    'textarea',
]

WEB_AI_PROVIDERS = {
    'deepseek': {
        'name': 'DeepSeek',
        'url': DEEPSEEK_URL,
        'profile': PROFILE_DIR,
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            'button[aria-label*="发送"]', 'button[aria-label*="Send"]',
            '[role="button"][aria-label*="发送"]',
            '[role="button"][aria-label*="Send"]',
            'button[type="submit"]', '.send-button-container',
            '.send-button', '.send-btn', '[class*="send-button"]',
            '[class*="send-btn"]',
        ],
    },
    'kimi': {
        'name': 'Kimi',
        'url': 'https://www.kimi.com/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'kimi',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            'button[aria-label*="发送"]', 'button[aria-label*="Send"]',
            '[role="button"][aria-label*="发送"]',
            '[role="button"][aria-label*="Send"]',
            'button[type="submit"]', '.send-button-container',
            '.send-button', '.send-btn', '[class*="send-button"]',
            '[class*="send-btn"]',
        ],
    },
    'qwen': {
        'name': '千问',
        'url': 'https://www.qianwen.com/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'qianwen',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            'button[aria-label*="发送消息"]', 'button[aria-label*="发送"]',
            'button[aria-label*="Send"]', 'button[type="submit"]',
        ],
    },
    'doubao': {
        'name': '豆包',
        'url': 'https://www.doubao.com/chat/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'doubao',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            'button[aria-label*="发送"]', 'button[aria-label*="Send"]',
            'button[type="submit"]',
        ],
    },
    'zhipu': {
        'name': '智谱清言',
        'url': 'https://chatglm.cn/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'zhipu',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            'button[aria-label*="发送"]', 'button[aria-label*="Send"]',
            'button[type="submit"]', '.send-button',
        ],
    },
    'spark': {
        'name': '讯飞星火',
        'url': 'https://xinghuo.xfyun.cn/desk',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'spark',
        'selectors': ['#askwindow-textarea'] + DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            '#ask_window_send_btn', '[class*="AskWindow_send"]',
            '[class*="StaticAskWindow_send"]', 'img[alt="发送"]',
            'button[aria-label*="发送"]', 'button[aria-label*="Send"]',
            'button[type="submit"]',
        ],
    },
    'yuanbao': {
        'name': '腾讯元宝',
        'url': 'https://yuanbao.tencent.com/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'yuanbao',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            '#yuanbao-send-btn', '[class*="SendButton_sendButton"]',
            '[aria-label*="发送"]', 'button[aria-label*="Send"]',
            'button[type="submit"]',
        ],
    },
    'wenxin': {
        'name': '文心一言',
        'url': 'https://yiyan.baidu.com/',
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'wenxin',
        'selectors': DEFAULT_INPUT_SELECTORS,
        'send_selectors': [
            '#ci-submit-button-ai', '.ci-submit-button',
            '[class*="ci-submit-button"]', 'button[aria-label*="发送"]',
            'button[aria-label*="Send"]', 'button[type="submit"]',
        ],
    },
    'api_chat': {
        # 复用查词助手的本地 AI 页面，仅显示 AI 标签；不打开官方网页。
        # 具体使用哪个服务商由 设置 → AI 的 Base URL / 模型决定。
        'name': '自定义API',
        'url': '',
        'local_ai': True,
        'profile': Path.home() / '.video_subtitle_app' / 'web_ai' / 'api_chat',
        'selectors': ['#ai-input'],
        'send_selectors': ['#ai-send-btn'],
    },
}
LEGACY_PROVIDER_ALIASES = {'deepseek_api': 'api_chat'}
DEFAULT_PROVIDER = 'deepseek'
DEFAULT_SELECTORS = DEFAULT_INPUT_SELECTORS

# 把原文写进 DeepSeek 的输入框。DeepSeek 可能使用 textarea 或 contenteditable，
# 所以这里按可见性、位置和 role 做多重候选，并显式触发 input/change 事件。
_FILL_JS = r"""
(() => {
  const text = __DEEPSEEK_TEXT__;
  const force = __DEEPSEEK_FORCE__;
  if (!text) return JSON.stringify({ok: false, reason: 'empty'});
  const visible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    const widthOk = r.width > 8 || el.id === 'askwindow-textarea';
    return widthOk && r.height > 8 && st.display !== 'none' &&
           st.visibility !== 'hidden' && st.opacity !== '0';
  };
  const selectors = __WEB_AI_SELECTORS__;
  const seen = new Set();
  const candidates = [];
  for (const selector of selectors) {
    document.querySelectorAll(selector).forEach((el) => {
      if (seen.has(el) || !visible(el)) return;
      seen.add(el);
      candidates.push(el);
    });
  }
  if (!candidates.length) {
    return JSON.stringify({ok: false, reason: 'not_found'});
  }
  candidates.sort((a, b) => {
    const ra = a.getBoundingClientRect();
    const rb = b.getBoundingClientRect();
    return (rb.bottom - ra.bottom) || (rb.width * rb.height - ra.width * ra.height);
  });
  const el = candidates[0];
  try {
    const current = (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT')
      ? String(el.value || '')
      : String(el.innerText || el.textContent || '');
    if (!force && current.trim() && current.trim() !== text.trim()) {
      return JSON.stringify({ok: false, reason: 'user_text'});
    }
    el.scrollIntoView({block: 'center'});
    el.focus();
    if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
      const proto = el.tagName === 'TEXTAREA'
        ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (setter) setter.call(el, text); else el.value = text;
      el.dispatchEvent(new InputEvent('input', {
        bubbles: true, inputType: 'insertText', data: text
      }));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    } else if (el.__lexicalEditor
               && typeof el.__lexicalEditor.setEditorState === 'function'
               && typeof el.__lexicalEditor.parseEditorState === 'function') {
      // Kimi uses Lexical. DOM mutation / execCommand does not update Lexical state,
      // so replace the editor state directly; this also makes send-button state update.
      const editor = el.__lexicalEditor;
      const state = editor.getEditorState().toJSON();
      const lines = String(text).split('\n');
      state.root.children = lines.map((line) => ({
        children: line ? [{
          detail: 0, format: 0, mode: 'normal', style: '',
          text: line, type: 'text', version: 1
        }] : [],
        direction: null, format: '', indent: 0, type: 'paragraph',
        version: 1, textFormat: 0, textStyle: ''
      }));
      editor.setEditorState(editor.parseEditorState(JSON.stringify(state)));
      el.focus();
    } else if (el.closest('[data-slate-editor="true"]')) {
      // Qwen uses Slate. Direct DOM edits don't update its React state; use its editor object.
      let root = el.closest('[data-slate-editor="true"]');
      const fiberKey = Object.keys(root).find((k) => k.startsWith('__reactFiber$'));
      let fiber = fiberKey ? root[fiberKey] : null;
      let editor = null;
      while (fiber) {
        if (fiber.memoizedProps && fiber.memoizedProps.editor) {
          editor = fiber.memoizedProps.editor;
          break;
        }
        fiber = fiber.return;
      }
      if (!editor) return JSON.stringify({ok: false, reason: 'slate_editor_not_found'});
      const lines = String(text).split('\n');
      editor.children = lines.map((line) => ({
        type: 'paragraph', children: [{text: line}]
      }));
      const last = lines.length - 1;
      editor.selection = {
        anchor: {path: [last, 0], offset: lines[last].length},
        focus: {path: [last, 0], offset: lines[last].length}
      };
      editor.onChange();
      el.focus();
    } else {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      sel.removeAllRanges();
      sel.addRange(range);
      let inserted = false;
      try { inserted = document.execCommand('insertText', false, text); } catch (e) {}
      if (!inserted) {
        el.textContent = text;
        el.dispatchEvent(new InputEvent('input', {
          bubbles: true, inputType: 'insertText', data: text
        }));
      }
    }
    return JSON.stringify({ok: true, tag: el.tagName, reason: ''});
  } catch (e) {
    return JSON.stringify({ok: false, reason: String(e && e.message || e)});
  }
})()
"""


_SEND_JS = r"""
(() => {
  if (window.__vsaSendShortcutInstalled) return;
  window.__vsaSendShortcutInstalled = true;
  const buttonSelectors = __WEB_AI_SEND_SELECTORS__;
  const inputSelectors = __WEB_AI_INPUT_SELECTORS__;
  const visible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    const widthOk = r.width > 6 || el.id === 'askwindow-textarea';
    return widthOk && r.height > 6 && st.display !== 'none' &&
           st.visibility !== 'hidden' && st.opacity !== '0';
  };
  const inputText = () => {
    for (const sel of inputSelectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (!visible(el)) continue;
        const value = (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT')
          ? String(el.value || '') : String(el.innerText || el.textContent || '');
        if (value.trim()) return value;
      }
    }
    return '';
  };
  const findSend = () => {
    const found = [];
    const seen = new Set();
    for (const sel of buttonSelectors) {
      for (const el of document.querySelectorAll(sel)) {
        if (seen.has(el) || !visible(el)) continue;
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        seen.add(el);
        found.push(el);
      }
    }
    return found[0] || null;
  };
  const sendNow = () => {
    if (!inputText().trim()) {
      window.__vsaSendResult = 'empty';
      return false;
    }
    const btn = findSend();
    if (!btn) {
      try {
        if (window.chrome && window.chrome.webview) {
          window.chrome.webview.postMessage('vsa-send-enter');
          window.__vsaSendResult = 'native_enter';
          return true;
        }
      } catch (e) {}
      window.__vsaSendResult = 'not_found';
      return false;
    }
    try {
      btn.scrollIntoView({block: 'center'});
      btn.click();
      window.__vsaSendResult = 'ok';
      return true;
    } catch (e) {
      window.__vsaSendResult = String(e && e.message || e);
      return false;
    }
  };
  window.__vsaSendNow = sendNow;
  window.addEventListener('keydown', (event) => {
    if (!event.ctrlKey || event.shiftKey || event.altKey || event.metaKey) return;
    if (event.key !== 'Enter' && event.code !== 'Enter' && event.keyCode !== 13) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const sent = sendNow();
    if (sent) {
      try {
        if (window.chrome && window.chrome.webview) {
          window.chrome.webview.postMessage('vsa-webai-sent');
        }
      } catch (e) {}
    }
  }, true);
})()
"""


class WebAIWindow:
    """独立网页 AI 窗口；登录和发送都由用户手动完成。"""

    def __init__(self, parent, initial_text='', provider=None, settings_callback=None,
                 container=None, focus_callback=None):
        self.parent = parent
        self._settings_callback = settings_callback
        self._embedded = container is not None
        self.container = container
        self._focus_callback = focus_callback
        if not provider:
            provider = str(app_config.get('web_ai.last_provider', DEFAULT_PROVIDER)
                           or DEFAULT_PROVIDER)
        provider = LEGACY_PROVIDER_ALIASES.get(str(provider), str(provider))
        if provider not in WEB_AI_PROVIDERS:
            provider = DEFAULT_PROVIDER
        self.provider_id = provider
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        self.provider_name = str(cfg['name'])
        self.url = str(cfg.get('url') or '')
        self.profile_dir = Path(cfg['profile'])
        self._local_ai_host = None
        self._local_ai_settings_job = None
        self._title_job = None
        self._pref_prefix = 'web_ai'
        self._web_generation = 0
        self._provider_names = {v['name']: k for k, v in WEB_AI_PROVIDERS.items()}
        self._text = str(initial_text or '')
        try:
            app_config.set('web_ai.last_provider', self.provider_id)
            app_config.save_config()
        except Exception:
            pass
        self._web = None
        self._closed = False
        self._creating = False
        self._filling = False
        self._auto_deadline = 0.0
        self._auto_status_shown = False
        self._queue = queue.Queue()
        self._auto_job = None
        self._poll_job = None
        self._start_job = None
        self._geometry_job = None
        self._geometry_ready = False
        self._last_geometry = ''
        self._last_zoomed = False
        self._restore_zoomed = False
        self._fill_generation = 0
        self._force_pending = False
        self._pending_fill = False
        self._fill_text = ''
        self._fill_raw = ''

        if self._embedded:
            # Hosted inside the legacy editor's lower-right Notebook tab.
            self.win = container
            self._topmost = False
            self._last_zoomed = False
            self._restore_zoomed = False
            self.win.configure(bg='#f4f7fb')
        else:
            self.win = tk.Toplevel(parent)
            self.win.withdraw()
            self.win.title(self._window_title())
            try:
                from ui.dpi import fit_window_size
                w, h = fit_window_size(self.win, 760, 560)
            except Exception:
                w, h = 760, 560
            self._restore_geometry(w, h)
            # 不限制最小尺寸：允许用户把窗口缩到很小。
            try:
                self.win.minsize(1, 1)
            except tk.TclError:
                pass
            self.win.configure(bg='#f4f7fb')
            self._topmost = bool(app_config.get(
                f'{self._pref_prefix}.topmost', True))
            set_window_icon(self.win)
            self.win.protocol('WM_DELETE_WINDOW', self.close)
            try:
                self.win.attributes('-topmost', self._topmost)
            except tk.TclError:
                pass

        self._build_ui()
        self._sync_provider_controls()
        if not self._embedded:
            self._schedule_title_poll()
            self.win.bind('<Configure>', self._on_configure, add='+')
            self.win.bind('<Control-Return>', self._send_shortcut_tk)
        self.win.bind('<Destroy>', self._on_destroy, add='+')
        if not self._embedded:
            self.win.deiconify()
            self.win.lift()
            try:
                self.win.focus_force()
            except tk.TclError:
                pass
            if self._restore_zoomed:
                try:
                    self.win.state('zoomed')
                    elog.log(f'[{self.provider_name}] 恢复最大化状态')
                except tk.TclError:
                    pass
        self._geometry_ready = not self._embedded
        self._poll_job = self.win.after(100, self._drain_queue)
        self._start_job = self.win.after(150, self._start_web)

    # ---------- UI ----------
    def _build_ui(self):
        # 极简顶部条：只保留一个不显眼的置顶钉子；复制/清除登录/日志移到右键菜单。
        # 不固定高度：125%/150% DPI 下让 Tk 按控件实际高度撑开，避免边框被裁切。
        topbar = tk.Frame(self.win, bg='#f4f7fb')
        topbar.pack(fill=tk.X)
        self.provider_var = tk.StringVar(value=self.provider_name)
        self.provider_combo = ttk.Combobox(
            topbar, textvariable=self.provider_var,
            values=[cfg['name'] for cfg in WEB_AI_PROVIDERS.values()],
            state='readonly', width=16,
            font=('Microsoft YaHei UI', 9))
        self.provider_combo.pack(side=tk.LEFT, padx=(6, 0), pady=2)
        self.provider_combo.bind('<<ComboboxSelected>>', self._on_provider_selected)
        if not self._embedded:
            self.topmost_var = tk.BooleanVar(value=self._topmost)
            self.topmost_check = ttk.Checkbutton(
                topbar, text='置顶窗口', variable=self.topmost_var,
                command=self._apply_topmost)
            self.topmost_check.pack(side=tk.LEFT, padx=(10, 0))
        self.attach_var = tk.BooleanVar(value=bool(app_config.get(
            f'{self._pref_prefix}.attach_prompts', False)))
        self.attach_check = ttk.Checkbutton(
            topbar, text='附带提示词', variable=self.attach_var,
            command=self._on_attach_toggle)
        self.attach_check.pack(side=tk.LEFT, padx=(10, 0))
        topbar.bind('<Button-3>', self._popup_actions)
        self.status_var = tk.StringVar(value='')

        body = tk.Frame(self.win, bg='#ffffff')
        body.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        self.web_frame = tk.Frame(body, bg='#ffffff')
        self.web_frame.pack(fill=tk.BOTH, expand=True)
        self.placeholder = tk.Label(
            self.web_frame, text=f'正在打开 {self.provider_name}…',
            bg='#ffffff', fg='#3f5366', font=('Microsoft YaHei UI', 11))
        self.placeholder.pack(expand=True)
        self.web_frame.bind('<Configure>', self._resize_web, add='+')

    def _window_title(self):
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        if cfg.get('local_ai'):
            try:
                model = str(app_config.get('ai.model', '') or '').strip()
            except Exception:
                model = ''
            return f'AI · {model}' if model else 'AI'
        return f'网页 AI - {self.provider_name}'

    def _sync_provider_controls(self):
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        check = getattr(self, 'attach_check', None)
        if check is None:
            return
        if cfg.get('local_ai'):
            check.pack_forget()
        elif not check.winfo_manager():
            check.pack(side=tk.LEFT, padx=(10, 0))

    def _schedule_title_poll(self):
        if self._embedded:
            return
        job = getattr(self, '_title_job', None)
        self._title_job = None
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        if not self._closed and WEB_AI_PROVIDERS[self.provider_id].get('local_ai'):
            try:
                self._title_job = self.win.after(1500, self._poll_window_title)
            except tk.TclError:
                self._title_job = None

    def _poll_window_title(self):
        self._title_job = None
        if self._closed or self._embedded:
            return
        try:
            self.win.title(self._window_title())
        except tk.TclError:
            return
        self._schedule_title_poll()

    def switch_provider(self, provider):
        self._switch_provider(str(provider or ''))

    def _on_provider_selected(self, _event=None):
        name = str(self.provider_var.get() or '')
        provider = self._provider_names.get(name)
        if provider and provider != self.provider_id:
            self._switch_provider(provider)

    def _switch_provider(self, provider):
        """直接切换网站：关闭旧 WebView2，用新网站 profile 重建，不弹确认。"""
        provider = LEGACY_PROVIDER_ALIASES.get(str(provider), str(provider))
        if provider == self.provider_id or provider not in WEB_AI_PROVIDERS:
            return
        elog.log(f'[WebAI] 切换 provider={provider}')
        self._auto_deadline = 0.0
        for job in (self._auto_job, self._start_job):
            if job is not None:
                try:
                    self.win.after_cancel(job)
                except tk.TclError:
                    pass
        self._auto_job = None
        self._start_job = None
        self._web_generation += 1
        self._filling = False
        self._force_pending = False
        self._pending_fill = False
        self._creating = False
        old_web, self._web = self._web, None
        if old_web is not None:
            try:
                old_web.close()
            except Exception:
                pass
        self._stop_local_ai_host()
        for child in self.web_frame.winfo_children():
            try:
                child.destroy()
            except tk.TclError:
                pass
        cfg = WEB_AI_PROVIDERS[provider]
        self.provider_id = provider
        self.provider_name = str(cfg['name'])
        self.url = str(cfg.get('url') or '')
        self.profile_dir = Path(cfg['profile'])
        self.provider_var.set(self.provider_name)
        if not self._embedded:
            self.win.title(self._window_title())
        self._sync_provider_controls()
        self._schedule_title_poll()
        try:
            app_config.set('web_ai.last_provider', provider)
            app_config.save_config()
        except Exception:
            pass
        self.placeholder = tk.Label(
            self.web_frame, text=f'正在打开 {self.provider_name}…',
            bg='#ffffff', fg='#3f5366', font=('Microsoft YaHei UI', 11))
        self.placeholder.pack(expand=True)
        self._set_status('')
        elog.log(f'[WebAI] 新 provider={provider} profile={self.profile_dir}')
        self._start_web()

    def _popup_actions(self, event):
        menu = tk.Menu(self.win, tearoff=0)
        menu.add_command(label='填入/覆盖原文', command=self.fill_now)
        menu.add_command(label='复制原文', command=self.copy_text)
        menu.add_separator()
        menu.add_command(label=('清除本地页面缓存' if WEB_AI_PROVIDERS[self.provider_id].get('local_ai') else '清除登录'), command=self.clear_login)
        menu.add_command(label='打开日志', command=self.open_log)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _restore_geometry(self, default_w, default_h):
        if self._embedded:
            return
        self._restore_zoomed = bool(app_config.get(f'{self._pref_prefix}.zoomed',
                                                   app_config.get('deepseek.zoomed', False)))
        raw = str(app_config.get(f'{self._pref_prefix}.geometry', '')
                  or app_config.get('deepseek.geometry', '') or '')
        try:
            from ui.dpi import parse_geometry
            parsed = parse_geometry(raw)
        except Exception:
            parsed = None
        if parsed:
            w, h, x, y = parsed
            try:
                from ui.dpi import geometry_visible, format_geometry
                visible = geometry_visible(self.win, x, y, w, h)
            except Exception:
                visible = False
            if w >= 120 and h >= 80 and visible:
                # 记录的位置和大小原样恢复（含屏幕边缘/负坐标副屏）
                raw = format_geometry(w, h, x, y)
                self.win.geometry(raw)
                self._last_geometry = raw
                elog.log(f'[{self.provider_name}] 恢复窗口位置: {raw}')
                return
        x = y = 24
        try:
            x = max(0, self.parent.winfo_rootx() + 24)
            y = max(0, self.parent.winfo_rooty() + 24)
        except tk.TclError:
            pass
        geom = f'{int(default_w)}x{int(default_h)}+{x}+{y}'
        self.win.geometry(geom)
        self._last_geometry = geom
        elog.log(f'[{self.provider_name}] 默认窗口位置: {geom}')

    def _on_configure(self, event=None):
        if self._embedded:
            return
        if (not self._geometry_ready or self._closed
                or getattr(event, 'widget', None) is not self.win):
            return
        if self._geometry_job is not None:
            try:
                self.win.after_cancel(self._geometry_job)
            except tk.TclError:
                pass
        try:
            self._geometry_job = self.win.after(400, self._save_geometry)
        except tk.TclError:
            self._geometry_job = None

    def _save_geometry(self, force=False):
        self._geometry_job = None
        if self._embedded:
            return
        if self._closed and not force:
            return
        try:
            state = self.win.state()
            if state == 'zoomed':
                if not self._last_zoomed:
                    self._last_zoomed = True
                    app_config.set(f'{self._pref_prefix}.zoomed', True)
                    app_config.save_config()
                    elog.log(f'[{self.provider_name}] 保存最大化状态')
                return
            if state != 'normal':
                return
            if self._last_zoomed:
                self._last_zoomed = False
                app_config.set(f'{self._pref_prefix}.zoomed', False)
                app_config.save_config()
                elog.log(f'[{self.provider_name}] 取消最大化状态')
            geom = self.win.geometry()
        except Exception as exc:
            elog.log(f'[{self.provider_name}] 读取窗口状态失败: {exc!r}')
            return
        try:
            from ui.dpi import parse_geometry, format_geometry
            parsed = parse_geometry(geom)
        except Exception:
            parsed = None
        if not parsed:
            return
        geom = format_geometry(*parsed)
        if geom == self._last_geometry:
            return
        self._last_geometry = geom
        try:
            app_config.set(f'{self._pref_prefix}.geometry', geom)
            app_config.save_config()
            elog.log(f'[{self.provider_name}] 保存窗口位置: {geom}')
        except Exception as exc:
            elog.log(f'[{self.provider_name}] 保存窗口位置失败: {exc!r}')

    def _apply_topmost(self):
        if self._embedded:
            return
        self._topmost = bool(self.topmost_var.get())
        elog.log(f'[{self.provider_name}] 置顶={self._topmost}')
        try:
            self.win.attributes('-topmost', self._topmost)
        except tk.TclError:
            pass
        try:
            app_config.set(f'{self._pref_prefix}.topmost', self._topmost)
            app_config.save_config()
        except Exception:
            pass

    # ---------- 附带提示词（复用 API AI 面板在 prompts.json 里的勾选） ----------
    def _checked_prompts(self):
        """只读：返回 prompts.json 中 checked=true 的提示词；读取失败按没有处理。"""
        try:
            path = settings_path('prompts.json')
            raw = json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            return []
        out = []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, dict) and item.get('checked'):
                text = str(item.get('text') or '').strip()
                if text:
                    out.append(text)
        return out

    def _compose_text(self, text):
        """勾选“附带提示词”时，在原文前拼上已勾选的提示词；否则原样返回。"""
        text = str(text or '')
        if not text or not self.attach_var.get():
            return text
        prompts = self._checked_prompts()
        if not prompts:
            return text
        return '\n\n'.join(prompts) + '\n\n' + text

    def _on_attach_toggle(self):
        on = bool(self.attach_var.get())
        elog.log(f'[{self.provider_name}] 附带提示词={on}')
        try:
            app_config.set(f'{self._pref_prefix}.attach_prompts', on)
            app_config.save_config()
        except Exception:
            pass
        if on and not self._checked_prompts():
            self._set_status('没有已勾选的提示词：请在查词助手的 AI 面板里勾选提示词。')
        if self._web is not None and self._text.strip():
            self._fill_async(auto=False)

    def _set_status(self, text):
        if self._closed:
            return
        try:
            self.status_var.set(str(text or ''))
        except tk.TclError:
            pass

    def _placeholder_text(self, text):
        if self._closed:
            return
        try:
            if self.placeholder is not None and self.placeholder.winfo_exists():
                self.placeholder.config(text=str(text))
        except tk.TclError:
            pass

    # ---------- 发送快捷键 ----------
    def _send_script(self):
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        script = (_SEND_JS
                  .replace('__WEB_AI_SEND_SELECTORS__',
                           json.dumps(cfg.get('send_selectors', [])))
                  .replace('__WEB_AI_INPUT_SELECTORS__',
                           json.dumps(cfg.get('selectors', DEFAULT_INPUT_SELECTORS))))
        return script

    def _send_shortcut_tk(self, _event=None):
        if self._closed or self._web is None:
            return 'break'
        web = self._web

        def work():
            try:
                web.focus_web()
                time.sleep(0.08)
                self.win.after(0, self._native_send_enter)
                elog.log(f'[WebAI] Tk 快捷键发送 provider={self.provider_id}')
            except Exception as exc:
                elog.log(f'[WebAI] Tk 快捷键发送失败: {exc!r}')

        threading.Thread(target=work, daemon=True).start()
        return 'break'

    def send_external(self):
        """编辑器/查词助手焦点下触发发送；短暂交给网页后恢复父窗口焦点。"""
        if self._closed or self._web is None:
            return
        web = self._web
        if not self._embedded:
            try:
                self.win.deiconify()
                self._ensure_on_screen()
                self.win.lift()
                self.win.focus_force()
                if self._topmost:
                    # 重新置顶，排到所有置顶窗口（含查词助手）之上
                    self.win.attributes('-topmost', False)
                    self.win.attributes('-topmost', True)
            except tk.TclError:
                pass

        def work():
            try:
                web.focus_web()
                time.sleep(0.08)
                result = web.execute_script(
                    'window.__vsaSendNow ? window.__vsaSendNow() : false',
                    timeout=4.0)
                elog.log(f'[WebAI] 外部发送 provider={self.provider_id} result={result!r}')
            except Exception as exc:
                elog.log(f'[WebAI] 外部发送失败: {exc!r}')
            try:
                self.win.after(350, self._restore_parent_focus)
            except tk.TclError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _ensure_on_screen(self):
        """窗口超出屏幕时挪回屏幕内（Tk 逻辑像素）。"""
        if self._embedded:
            return
        try:
            self.win.update_idletasks()
            if self.win.state() == 'zoomed':
                return
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            w, h = self.win.winfo_width(), self.win.winfo_height()
            x, y = self.win.winfo_x(), self.win.winfo_y()
            nx = max(0, min(x, sw - w)) if w <= sw else 0
            ny = max(0, min(y, sh - h - 40)) if h <= sh - 40 else 0
            if (nx, ny) != (x, y):
                self.win.geometry(f'{w}x{h}+{nx}+{ny}')
                elog.log(f'[WebAI] 窗口越界已矫正: {x},{y} -> {nx},{ny} '
                         f'(屏幕 {sw}x{sh}, 窗口 {w}x{h})')
        except tk.TclError:
            pass

    def _raise_no_activate(self):
        """把网页 AI 排到所有置顶窗口（含查词助手）之上，不抢焦点。"""
        if self._embedded or self._closed or not self._topmost:
            return
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.win.winfo_id(), 2)
            # HWND_TOPMOST=-1; SWP_NOSIZE|NOMOVE|NOACTIVATE = 0x0013
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0013)
        except Exception as exc:
            elog.log(f'[WebAI] 置顶抬升失败: {exc!r}')

    def _restore_parent_focus(self):
        if self._closed:
            return
        try:
            self.parent.focus_force()
        except tk.TclError:
            pass
        # 编辑器拿回键盘焦点后，网页 AI 仍需保持在最上面
        self._raise_no_activate()
        try:
            self.win.after(120, self._raise_no_activate)
        except tk.TclError:
            pass

    # ---------- WebView2 创建 ----------
    def _ensure_local_ai_host(self):
        """按需启动查词助手同源的本地 AI 页面（仅 HTTP 服务，不弹查词窗口）。"""
        if self._local_ai_host is not None:
            return self._local_ai_host
        try:
            from ui.editor.lookup_web import WebLookupHost
        except Exception as exc:
            elog.log(f'[WebAI] 导入本地 AI 页面失败: {exc!r}')
            raise
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        geom = self.profile_dir / 'ai_page_geometry.json'
        host = WebLookupHost(
            '', width=760, height=560, x=100, y=100, visible=True,
            geometry_file=geom, audio_enabled=False,
            open_ai_settings=lambda: self._open_ai_settings_from_page())
        host.ai_only = True
        # 与查词助手的本地服务错开端口，避免两个 WebLookupHost 抢 18765。
        host.start(server_only=True, ports=[0])
        if not host.url:
            raise RuntimeError('本地 AI 页面没有生成 URL')
        self._local_ai_host = host
        try:
            self._local_ai_settings_job = self.win.after(
                500, self._poll_local_ai_settings)
        except tk.TclError:
            pass
        elog.log(f'[WebAI] 本地 AI 页面已启动 url={host.url}')
        return host

    def _open_ai_settings_from_page(self):
        if self._closed:
            return
        callback = getattr(self, '_settings_callback', None)
        if callback is None:
            elog.log('[WebAI] 打开 AI 设置失败: 未提供 settings_callback')
            return
        try:
            self.win.after(0, callback)
        except Exception as exc:
            elog.log(f'[WebAI] 打开 AI 设置失败: {exc!r}')

    def _poll_local_ai_settings(self):
        self._local_ai_settings_job = None
        if self._closed:
            return
        host = self._local_ai_host
        if host is None:
            return
        if getattr(host, 'ai_settings_requested', False):
            host.ai_settings_requested = False
            self._open_ai_settings_from_page()
        try:
            self._local_ai_settings_job = self.win.after(
                500, self._poll_local_ai_settings)
        except tk.TclError:
            self._local_ai_settings_job = None

    def _stop_local_ai_host(self):
        job = getattr(self, '_local_ai_settings_job', None)
        self._local_ai_settings_job = None
        if job is not None:
            try:
                self.win.after_cancel(job)
            except tk.TclError:
                pass
        host = getattr(self, '_local_ai_host', None)
        self._local_ai_host = None
        if host is not None:
            try:
                host.stop()
                elog.log('[WebAI] 本地 AI 页面已停止')
            except Exception as exc:
                elog.log(f'[WebAI] 停止本地 AI 页面失败: {exc!r}')

    def _prepare_provider_url(self):
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        if not cfg.get('local_ai'):
            self.url = str(cfg.get('url') or '')
            return True
        host = self._ensure_local_ai_host()
        base = str(host.url or '')
        if not base:
            return False
        self.url = base + ('&' if '?' in base else '?') + 'only=ai'
        return True

    def _start_web(self):
        self._start_job = None
        if self._closed or self._web is not None or self._creating:
            return
        try:
            if not self._prepare_provider_url():
                self._set_status('本地 AI 页面启动失败')
                self._placeholder_text('本地 AI 页面启动失败')
                return
        except Exception as exc:
            elog.log(f'[WebAI] 准备本地 AI 页面失败: {exc!r}')
            self._set_status(f'本地 AI 页面启动失败：{exc}')
            self._placeholder_text(f'本地 AI 页面启动失败：\n{exc}')
            return
        self._creating = True
        self.win.update_idletasks()
        w = max(320, self.web_frame.winfo_width())
        h = max(200, self.web_frame.winfo_height())
        gen = self._web_generation
        url = str(self.url or '')
        elog.log(f'[WebAI] 创建 WebView2 provider={self.provider_id} url={url}')
        threading.Thread(
            target=self._create_web, args=(gen, w, h, url),
            daemon=True).start()

    def _create_web(self, gen, w, h, url):
        try:
            web = WinFormsWebView(
                url, w, h, user_data_folder=self.profile_dir,
                document_script=self._send_script(),
                message_handler=lambda msg: self._queue.put(('webmsg', msg)))
        except Exception as exc:
            self._queue.put(('error', gen, str(exc)))
            return
        self._queue.put(('web', gen, web))

    def _attach_web(self, web):
        self._creating = False
        if self._closed:
            try:
                web.close()
            except Exception:
                pass
            return
        self._web = web
        elog.log(f'[{self.provider_name}] WebView2 已就绪 profile={self.profile_dir}')
        try:
            if self.placeholder is not None and self.placeholder.winfo_exists():
                self.placeholder.destroy()
            self.placeholder = None
            self.win.update_idletasks()
            web.embed(self.web_frame.winfo_id(), 0, 0,
                      max(1, self.web_frame.winfo_width()),
                      max(1, self.web_frame.winfo_height()))
            if WEB_AI_PROVIDERS[self.provider_id].get('local_ai'):
                self._set_status('自定义API 已打开。请在 设置 → AI 确认 API Key / Base URL / 模型。')
            else:
                self._set_status('网页已打开。请手动登录；登录后点“填入原文”。')
        except Exception as exc:
            self._web = None
            try:
                web.close()
            except Exception:
                pass
            self._set_status(f'WebView2 嵌入失败：{exc}')
            self._placeholder_text(f'WebView2 嵌入失败：\n{exc}')
            return
        self._start_auto_wait()
        if self._embedded and callable(self._focus_callback):
            try:
                self._focus_callback()
            except Exception as exc:
                elog.log(f'[WebAI] 聚焦编辑器失败: {exc!r}')

    def _resize_web(self, _event=None):
        if self._closed or self._web is None:
            return
        try:
            w = max(1, self.web_frame.winfo_width())
            h = max(1, self.web_frame.winfo_height())
            self._web.resize(0, 0, w, h)
        except Exception:
            pass

    def _on_destroy(self, event):
        if event.widget is not self.win:
            return
        self._closed = True
        web, self._web = self._web, None
        if web is not None:
            try:
                web.close()
            except Exception:
                pass
        self._stop_local_ai_host()

    # ---------- 填入 ----------
    def set_text(self, text, focus=True):
        new_text = str(text or '')
        if self._closed:
            return
        if focus and not self._embedded:
            try:
                self.win.deiconify()
                self.win.lift()
                self.win.focus_force()
            except tk.TclError:
                pass
        if new_text == self._text:
            elog.log(f'[{self.provider_name}] 原文未变化，跳过自动填入 len={len(new_text)}')
            return
        self._text = new_text
        elog.log(f'[{self.provider_name}] 原文更新 len={len(self._text)} web={bool(self._web)}')
        if self._web is not None and self._text:
            self._start_auto_wait()

    def show(self, text=None):
        if self._closed:
            return
        if not self._embedded:
            try:
                self.win.deiconify()
                self.win.lift()
                self.win.focus_force()
            except tk.TclError:
                pass
        if text is not None:
            self.set_text(text)

    def fill_now(self):
        self._fill_async(auto=False)

    def _start_auto_wait(self):
        """登录页没有输入框；持续等待最多 3 分钟，登录后自动补填。"""
        if self._closed or self._web is None or not self._text.strip():
            return
        self._auto_deadline = time.time() + 180.0
        self._auto_status_shown = False
        if self._auto_job is not None:
            try:
                self.win.after_cancel(self._auto_job)
            except tk.TclError:
                pass
        self._auto_job = self.win.after(800, self._auto_fill)

    def _auto_fill(self):
        self._auto_job = None
        if (self._closed or self._web is None or not self._text.strip()
                or time.time() > self._auto_deadline):
            return
        if not self._filling:
            self._fill_async(auto=True)
        self._auto_job = self.win.after(2000, self._auto_fill)

    def _fill_async(self, auto=False):
        if self._closed:
            return
        if self._web is None:
            self._set_status(f'{self.provider_name} 网页还在打开，请稍候…')
            return
        if not self._text.strip():
            self._set_status('当前没有可填入的原文。')
            return
        if self._filling:
            self._pending_fill = True
            if not auto:
                self._force_pending = True
                self._set_status('当前正在填入，完成后会覆盖最新原文…')
            return
        self._filling = True
        force = True
        self._fill_raw = self._text                       # 过期判断用原文
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        if cfg.get('local_ai'):
            # 自定义API：正文只放字幕，提示词由本地 AI 页面按规则发送。
            self._fill_text = self._text
        else:
            self._fill_text = self._compose_text(self._text)
        self._pending_fill = False
        elog.log(f'[{self.provider_name}] 开始填入 auto={bool(auto)} force={force} '
                 f'len={len(self._fill_text)} raw={len(self._fill_raw)}')
        self._set_status('正在覆盖原文…')
        web = self._web
        gen = self._web_generation
        threading.Thread(
            target=self._do_fill,
            args=(web, gen, self._fill_text, bool(auto), force),
            daemon=True).start()

    def _do_fill(self, web, gen, text, auto, force=False):
        cfg = WEB_AI_PROVIDERS[self.provider_id]
        selectors = cfg.get('selectors', DEFAULT_INPUT_SELECTORS)
        script = _FILL_JS.replace('__DEEPSEEK_TEXT__', json.dumps(text))
        script = script.replace('__DEEPSEEK_FORCE__', 'true' if force else 'false')
        script = script.replace('__WEB_AI_SELECTORS__', json.dumps(selectors))
        raw = None
        try:
            raw = web.execute_script(script, timeout=6.0)
        except Exception as exc:
            self._queue.put(('fill', {'ok': False, 'reason': str(exc)}, auto, force, gen, text))
            return
        data = None
        try:
            value = raw
            for _ in range(3):
                if isinstance(value, str):
                    value = json.loads(value)
                else:
                    break
            if isinstance(value, dict):
                data = value
        except Exception:
            data = None
        elog.log(f'[{self.provider_name}] 填入结果 auto={bool(auto)} data={data}')
        self._queue.put(('fill', data or {'ok': False, 'reason': 'bad_result'}, auto, force, gen, text))

    def _on_fill_result(self, data, auto, force=False, gen=None, fill_text=''):
        if self._closed:
            return
        if gen is not None and gen != self._web_generation:
            return
        self._filling = False
        # 行切换可能发生在 execute_script 期间；旧结果不当作最新成功。
        if str(getattr(self, '_fill_raw', self._text) or '') != str(self._text or ''):
            self._pending_fill = False
            elog.log(f'[{self.provider_name}] 忽略过期填入结果 len={len(str(fill_text or ""))} current={len(self._text)}')
            self._fill_async(auto=True)
            return
        if self._force_pending or self._pending_fill:
            manual = self._force_pending
            self._force_pending = False
            self._pending_fill = False
            if not self._closed:
                self._fill_async(auto=not manual)
            return
        if data.get('ok'):
            self._auto_deadline = 0.0
            elog.log(f'[{self.provider_name}] 原文已填入 auto={bool(auto)} force={bool(force)} len={len(self._text)}')
            self._set_status(('原文已填入。请在 AI 页面点发送。' if WEB_AI_PROVIDERS[self.provider_id].get('local_ai') else '原文已填入/覆盖。请手动点击网页里的发送按钮。'))
            return
        reason = str(data.get('reason') or '')
        if reason == 'not_found':
            if auto:
                if not self._auto_status_shown:
                    self._auto_status_shown = True
                    self._set_status(('等待本地 AI 页面就绪；就绪后会自动填入原文。' if WEB_AI_PROVIDERS[self.provider_id].get('local_ai') else f'等待 {self.provider_name} 登录完成；登录后会自动填入原文。'))
            else:
                self._set_status(('本地 AI 页面尚未就绪；请检查 设置 → AI，或点“设置”。' if WEB_AI_PROVIDERS[self.provider_id].get('local_ai') else f'未找到输入框：请先登录 {self.provider_name}，登录后点“填入原文”。'))
        elif reason == 'user_text':
            self._auto_deadline = 0.0
            self._set_status('输入框已有内容，但本次强制覆盖未生效；请点“填入/覆盖原文”。')
        elif reason == 'empty':
            self._set_status('当前没有可填入的原文。')
        else:
            if not auto:
                self._set_status(f'填入失败：{reason[:120]}；可点“复制原文”手动粘贴。')
    # ---------- 其他 ----------
    def open_log(self):
        try:
            from help_manager import open_log_file
            open_log_file(self.win)
            self._set_status('已打开日志目录。')
            elog.log(f'[{self.provider_name}] 打开日志 path={elog.LOG_PATH}')
        except Exception as exc:
            self._set_status(f'打开日志失败：{exc}')

    def copy_text(self):
        text = self._text.strip()
        if not text:
            self._set_status('当前没有可复制的原文。')
            return
        try:
            self.win.clipboard_clear()
            self.win.clipboard_append(text)
            self.win.update_idletasks()
            self._set_status('原文已复制到剪贴板。')
        except tk.TclError as exc:
            self._set_status(f'复制失败：{exc}')

    def clear_login(self):
        local = bool(WEB_AI_PROVIDERS[self.provider_id].get('local_ai'))
        elog.log(f'[{self.provider_name}] 用户请求清除本地页面数据')
        if local:
            ok = messagebox.askyesno(
                self.provider_name,
                '清除本地页面缓存和浏览器数据？\n\n'
                '不会删除 设置 → AI 中的 API Key / Base URL / 模型。继续吗？',
                parent=self.win)
            done_text = '本地页面缓存已清除，下次打开会重新加载。'
        else:
            ok = messagebox.askyesno(
                f'{self.provider_name} 网页',
                f'清除后需要重新登录 {self.provider_name}。\n\n'
                f'会删除本机保存的 {self.provider_name} 登录 Cookie 和缓存。继续吗？',
                parent=self.win)
            done_text = '登录数据已清除，下次打开需要重新登录。'
        if not ok:
            return
        self.close()
        try:
            shutil.rmtree(self.profile_dir, ignore_errors=True)
        except Exception:
            pass
        try:
            messagebox.showinfo(self.provider_name, done_text, parent=self.parent)
        except tk.TclError:
            pass

    def _handle_web_message(self, text):
        text = str(text or '')
        if text == 'vsa-send-enter':
            self._native_send_enter()
        elif text == 'vsa-webai-sent':
            if self._embedded and callable(self._focus_callback):
                try:
                    self._focus_callback()
                except Exception as exc:
                    elog.log(f'[WebAI] 发送后聚焦编辑器失败: {exc!r}')
        else:
            elog.log(f'[WebAI] web message: {text[:120]}')

    def _native_send_enter(self, _tries=0):
        """网页找不到发送按钮时的兜底：向当前焦点网页发送真实 Enter。"""
        if self._closed or self._web is None:
            return
        # 防抖：合成的 Enter 会被页面当成新的 Ctrl+Enter，再次触发本函数形成循环。
        if _tries == 0:
            now = time.monotonic()
            if now - getattr(self, '_last_native_enter', 0.0) < 1.5:
                return
            self._last_native_enter = now
        try:
            user32 = ctypes.windll.user32
            root = user32.GetAncestor(self.win.winfo_id(), 2)
            fg = user32.GetAncestor(user32.GetForegroundWindow(), 2)
            if root != fg:
                # 编辑器已拿回焦点时再发 Enter，会漏到编辑器并重新打开查词助手。
                elog.log('[WebAI] 原生 Enter 跳过：网页 AI 不是前台窗口')
                return
            # 用户还按着 Ctrl 时发 Enter，网页收到的是 Ctrl+Enter，不会发送。
            # 等 Ctrl 松开再发，最多 300ms（早于 350ms 的编辑器焦点恢复）。
            if (user32.GetAsyncKeyState(0x11) & 0x8000) and _tries < 10:
                self.win.after(30, lambda: self._native_send_enter(_tries + 1))
                return
        except Exception:
            pass
        try:
            user32 = ctypes.windll.user32
            VK_RETURN = 0x0D
            KEYEVENTF_KEYUP = 0x0002
            user32.keybd_event(VK_RETURN, 0, 0, 0)
            time.sleep(0.03)
            user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)
            elog.log(f'[WebAI] 原生 Enter 发送 provider={self.provider_id}')
        except Exception as exc:
            elog.log(f'[WebAI] 原生 Enter 失败: {exc!r}')

    def _drain_queue(self):
        self._poll_job = None
        if self._closed:
            return
        while True:
            try:
                kind, *payload = self._queue.get_nowait()
            except queue.Empty:
                break
            if kind == 'web':
                gen, web = payload[0], payload[1]
                if gen != self._web_generation:
                    try:
                        web.close()
                    except Exception:
                        pass
                else:
                    self._attach_web(web)
            elif kind == 'error':
                gen, msg = payload[0], str(payload[1] or '')
                if gen != self._web_generation:
                    continue
                self._creating = False
                self._set_status(f'WebView2 启动失败：{msg}')
                self._placeholder_text(
                    '无法启动 WebView2。\n\n'
                    '请确认系统已安装 Microsoft Edge WebView2 Runtime。\n'
                    f'{msg}')
            elif kind == 'webmsg':
                self._handle_web_message(payload[0])
            elif kind == 'fill':
                gen = payload[3] if len(payload) > 3 else None
                fill_text = payload[4] if len(payload) > 4 else ''
                self._on_fill_result(payload[0], payload[1],
                                     payload[2] if len(payload) > 2 else False,
                                     gen, fill_text)
        try:
            self._poll_job = self.win.after(100, self._drain_queue)
        except tk.TclError:
            self._poll_job = None

    @property
    def alive(self):
        if self._closed:
            return False
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def close(self):
        if self._closed:
            return
        self._save_geometry(force=True)
        self._closed = True
        job = getattr(self, '_title_job', None)
        self._title_job = None
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
        try:
            if self._poll_job is not None:
                self.win.after_cancel(self._poll_job)
        except Exception:
            pass
        try:
            if self._auto_job is not None:
                self.win.after_cancel(self._auto_job)
        except Exception:
            pass
        self._auto_job = None
        try:
            if self._start_job is not None:
                self.win.after_cancel(self._start_job)
        except Exception:
            pass
        self._start_job = None
        try:
            if self._geometry_job is not None:
                self.win.after_cancel(self._geometry_job)
        except Exception:
            pass
        self._geometry_job = None
        web, self._web = self._web, None
        if web is not None:
            try:
                web.close()
            except Exception:
                pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass


# 兼容旧导入名；新代码可用 WebAIWindow。
DeepSeekWebWindow = WebAIWindow
