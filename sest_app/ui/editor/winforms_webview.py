#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""在 Tk 窗口内嵌 WinForms WebView2。

WebView2 必须在 STA 线程上创建和销毁；Tk 仍在主线程。WinForms 用一个
屏幕外的 Form 承载 UserControl，随后把 UserControl 的 HWND SetParent 到
Tk Frame，避免 pywebview 子进程和跨进程窗口操作。
"""

import ctypes
from ctypes import wintypes
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Optional


class WinFormsWebViewError(RuntimeError):
    pass


def _assembly_dir() -> Optional[Path]:
    try:
        import webview  # pywebview 已打包；复用其 WebView2 DLL
        p = Path(webview.__file__).resolve().parent / 'lib'
        if (p / 'Microsoft.Web.WebView2.WinForms.dll').exists():
            return p
    except Exception:
        pass
    try:
        p = Path(sys._MEIPASS) / 'webview' / 'lib'
        if (p / 'Microsoft.Web.WebView2.WinForms.dll').exists():
            return p
    except Exception:
        pass
    return None


class WinFormsWebView:
    def __init__(self, url: str, width: int = 560, height: int = 420,
                 user_data_folder=None, document_script=None,
                 message_handler=None):
        self.url = url
        self.width = max(200, int(width))
        self.height = max(120, int(height))
        self.user_data_folder = str(user_data_folder or '')
        self.document_script = str(document_script or '')
        self.message_handler = message_handler
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._error = ''
        self._handle = 0
        self._form_handle = 0
        self._form = None
        self._uc = None
        self._wv = None
        self._parent_hwnd = 0
        self._closed = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(12):
            raise WinFormsWebViewError('WebView2 初始化超时')
        if self._error:
            raise WinFormsWebViewError(self._error)
        if not self._handle:
            raise WinFormsWebViewError('WebView2 窗口句柄创建失败')

    def _run(self):
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 2)  # STA
        except Exception:
            pass
        try:
            import clr
            clr.AddReference('System.Windows.Forms')
            clr.AddReference('System.Drawing')
            lib = _assembly_dir()
            if lib is None:
                raise WinFormsWebViewError('找不到 WebView2 DLL')
            sys.path.insert(0, str(lib))
            clr.AddReference(str(lib / 'Microsoft.Web.WebView2.Core.dll'))
            clr.AddReference(str(lib / 'Microsoft.Web.WebView2.WinForms.dll'))
            from System.Windows.Forms import (
                Application, DockStyle, Form, FormBorderStyle,
                FormStartPosition, UserControl,
            )
            from System.Drawing import Color, Point, Size
            from Microsoft.Web.WebView2.WinForms import (
                WebView2, CoreWebView2CreationProperties,
            )
            # WebView2 的 GPU 合成在部分显卡/驱动上会偶发黑色矩形或整块
            # 不重绘；查词窗口是纯文字页面，关掉 GPU 合成更稳定。
            os.environ.setdefault(
                'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',
                '--disable-gpu --disable-gpu-compositing '
                '--autoplay-policy=no-user-gesture-required')

            form = Form()
            form.BackColor = Color.White
            form.FormBorderStyle = getattr(FormBorderStyle, 'None')
            form.ShowInTaskbar = False
            form.StartPosition = FormStartPosition.Manual
            form.Location = Point(-20000, -20000)
            form.Size = Size(self.width, self.height)
            uc = UserControl()
            uc.BackColor = Color.White
            uc.Dock = DockStyle.Fill
            wv = WebView2()
            wv.Dock = DockStyle.Fill
            try:
                wv.DefaultBackgroundColor = Color.White
            except Exception:
                pass
            try:
                profile_dir = (Path(self.user_data_folder) if self.user_data_folder
                               else Path.home() / '.video_subtitle_app' / 'webview2')
                profile_dir.mkdir(parents=True, exist_ok=True)
                props = CoreWebView2CreationProperties()
                props.UserDataFolder = str(profile_dir)
                wv.CreationProperties = props
            except Exception:
                # 拿不到这个属性时继续用默认目录，不影响查词功能
                pass
            uc.Controls.Add(wv)
            form.Controls.Add(uc)
            form.Show()
            # 不要让 WinForms 的 Dock 布局继续管理 UserControl；它已经被
            # SetParent 到 Tk Frame，尺寸由 Tk/Python 这边控制。
            uc.Dock = getattr(DockStyle, 'None')
            self._form = form
            self._uc = uc
            self._wv = wv
            self._app = Application
            self._handle = int(uc.Handle.ToInt64())
            self._form_handle = int(form.Handle.ToInt64())

            def on_web_message(sender, args):
                try:
                    text = args.TryGetWebMessageAsString()
                except Exception:
                    try:
                        text = str(args.WebMessageAsJson or '')
                    except Exception:
                        text = ''
                if self.message_handler:
                    try:
                        self.message_handler(text)
                    except Exception:
                        pass

            def init_done(sender, args):
                try:
                    if not args.IsSuccess:
                        self._error = str(args.InitializationException)
                    else:
                        try:
                            wv.CoreWebView2.WebMessageReceived += on_web_message
                        except Exception:
                            pass
                        try:
                            wv.CoreWebView2.Settings.AreDevToolsEnabled = False
                            wv.CoreWebView2.Settings.AreDefaultContextMenusEnabled = False
                            # 隐藏 WebView2 底部的链接目标状态栏（MDX 词典里的
                            # sound:// 锚点悬浮时会显示 127.0.0.1 URL）。
                            try:
                                wv.CoreWebView2.Settings.IsStatusBarEnabled = False
                            except Exception:
                                pass
                        except Exception:
                            pass
                        if self.document_script:
                            try:
                                wv.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(
                                    self.document_script)
                            except Exception:
                                pass
                        wv.CoreWebView2.Navigate(self.url)
                except Exception as e:
                    self._error = str(e)
                self._ready.set()

            def form_shown(sender, args):
                try:
                    wv.EnsureCoreWebView2Async(None)
                except Exception as e:
                    self._error = str(e)
                    self._ready.set()

            wv.CoreWebView2InitializationCompleted += init_done
            form.Shown += form_shown
            Application.Run(form)
        except Exception as e:
            self._error = str(e)
            self._ready.set()
        finally:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass

    @property
    def hwnd(self) -> int:
        return self._handle

    def navigate(self, url: str):
        """复用预热好的 WebView2 时，切换到真正的本地查词地址。"""
        if self._form is None or self._wv is None or not url:
            return
        box = {}
        done = threading.Event()

        def work():
            try:
                self._wv.CoreWebView2.Navigate(url)
            except Exception as e:
                box['error'] = str(e)
            finally:
                done.set()

        try:
            from System import Action
            self._form.BeginInvoke(Action(work))
        except Exception:
            return
        done.wait(5.0)

    def embed(self, parent_hwnd: int, x: int = 0, y: int = 0,
              width: int = 560, height: int = 420):
        if os.name != 'nt' or not parent_hwnd or not self._handle:
            return
        self._parent_hwnd = int(parent_hwnd)
        user32 = ctypes.windll.user32
        GWL_STYLE = -16
        WS_CHILD = 0x40000000
        WS_POPUP = 0x80000000
        try:
            user32.SetParent(self._handle, parent_hwnd)
            style = user32.GetWindowLongW(self._handle, GWL_STYLE)
            user32.SetWindowLongW(
                self._handle, GWL_STYLE,
                (int(style) | WS_CHILD) & ~WS_POPUP)
            self.resize(x, y, width, height)
            user32.ShowWindow(self._handle, 5)
        except Exception:
            pass

    def _physical_client_size(self, logical_w=0, logical_h=0):
        """Tk 进程通常是 DPI-unaware；临时切到 Per-Monitor 查询真实像素。"""
        if os.name != 'nt' or not self._parent_hwnd:
            return None
        user32 = ctypes.windll.user32
        try:
            from ui.dpi import is_process_dpi_aware
            process_aware = is_process_dpi_aware()
        except Exception:
            process_aware = False
        old = None
        try:
            try:
                old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                old = None
            rect = wintypes.RECT()
            if not user32.GetClientRect(self._parent_hwnd, ctypes.byref(rect)):
                return None
            w = int(rect.right - rect.left)
            h = int(rect.bottom - rect.top)
            if w <= 0 or h <= 0:
                return None
            # 125%/150% 缩放下，DPI-unaware 的 Tk 客户区可能仍是逻辑像素，
            # 而 WebView2 需要物理像素；只有查询值等于 Tk 逻辑值时补缩放。
            scale = 1.0
            try:
                dpi = int(user32.GetDpiForWindow(self._parent_hwnd))
                if dpi <= 96:
                    try:
                        hmon = user32.MonitorFromWindow(self._parent_hwnd, 2)
                        dx, dy = ctypes.c_uint(), ctypes.c_uint()
                        if ctypes.windll.shcore.GetDpiForMonitor(
                                hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                            dpi = int(dx.value)
                    except Exception:
                        pass
                if dpi > 96:
                    scale = dpi / 96.0
            except Exception:
                scale = 1.0
            if (not process_aware and scale > 1.01 and logical_w
                    and abs(w - int(logical_w)) <= 2):
                w = int(round(w * scale))
                h = int(round(h * scale))
            return w, h
        except Exception:
            return None
        finally:
            if old:
                try:
                    user32.SetThreadDpiAwarenessContext(old)
                except Exception:
                    pass

    def resize(self, x: int = 0, y: int = 0, width: int = 560, height: int = 420):
        if not self._handle:
            return
        user32 = ctypes.windll.user32
        size = self._physical_client_size(width, height)
        if size is not None:
            width, height = size
        old = None
        try:
            try:
                old = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except Exception:
                old = None
            user32.MoveWindow(
                self._handle, int(x), int(y),
                max(1, int(width)), max(1, int(height)), True)
        except Exception:
            pass
        finally:
            if old:
                try:
                    user32.SetThreadDpiAwarenessContext(old)
                except Exception:
                    pass

    def focus_web(self):
        """把键盘焦点交给 WebView2（用于 Tk 快捷键触发网页发送）。"""
        if self._form is None or self._wv is None:
            return False
        try:
            from System import Action
            self._form.BeginInvoke(Action(lambda: self._wv.Focus()))
            return True
        except Exception:
            return False

    def execute_script(self, script: str, timeout: float = 5.0):
        """调试用：在 WebView2 UI 线程执行脚本并返回结果。"""
        if self._form is None or self._wv is None:
            return None
        box = {}
        done = threading.Event()

        def work():
            try:
                box['task'] = self._wv.CoreWebView2.ExecuteScriptAsync(script)
            except Exception as e:
                box['error'] = str(e)
            finally:
                done.set()

        try:
            from System import Action
            self._form.BeginInvoke(Action(work))
        except Exception as e:
            return None
        if not done.wait(timeout):
            return None
        task = box.get('task')
        if task is None:
            return box.get('error')
        try:
            if not task.Wait(int(timeout * 1000)):
                return None
            return task.Result
        except Exception as e:
            return str(e)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._form is not None:
                from System import Action
                form = self._form
                app = getattr(self, '_app', None)
                form.BeginInvoke(Action(form.Close))
                if app is not None:
                    form.BeginInvoke(Action(app.Exit))
                return
        except Exception:
            pass
        try:
            if self._form_handle:
                ctypes.windll.user32.PostMessageW(self._form_handle, 0x0010, 0, 0)
        except Exception:
            pass
