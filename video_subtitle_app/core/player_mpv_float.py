#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
悬浮 MPV 播放器（常驻进程模式）

与 MPVPlayer 的区别：
- 使用 mpv 自己的窗口，照常读取 mpv/portable_config 下的 mpv.conf、脚本和按键配置
- mpv 进程常驻，每次播放通过 IPC 发送 loadlist，不再新开进程
- keep-open=yes：播放结束后停在最后一帧，窗口不会自动关闭
- 窗口挂在主程序窗口名下（owner），只悬浮在本程序之上，不遮挡其他软件
- 用户在 mpv 窗口里手动关闭（q / 关闭按钮）后，下次播放会自动重新启动

其余逻辑（播放列表、字幕、重复次数）完全沿用 MPVPlayer，
仅重写 _launch；任何环节失败都会回退为 MPVPlayer 的独立窗口模式。
"""

import atexit
import ctypes
import itertools
import json
import msvcrt
import os
import subprocess
import threading
import time
from ctypes import wintypes
from typing import List, Optional

from core.player_mpv import MPVPlayer, get_mpv_path
from core import debug_trace as dt
from core import mpv_window_memory as wm

_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
_kernel32.PeekNamedPipe.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.PeekNamedPipe.restype = wintypes.BOOL

_pipe_counter = itertools.count(1)


def _ts() -> str:
    """毫秒级时间戳，用于排查双击响应延迟"""
    t = time.time()
    return time.strftime('%H:%M:%S', time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"

_user32 = ctypes.WinDLL('user32', use_last_error=True)
_user32.SetWindowLongPtrW.restype = ctypes.c_void_p
_user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
_GWLP_HWNDPARENT = -8
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.GetForegroundWindow.restype = wintypes.HWND
_SW_RESTORE = 9
_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _find_window_of_pid(pid: int, timeout: float = 6.0) -> Optional[int]:
    """等待并返回某进程的可见顶层窗口句柄"""
    found = []

    def cb(hwnd, _):
        wpid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and _user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    enum = _ENUM_PROC(cb)
    deadline = time.time() + timeout
    while time.time() < deadline:
        _user32.EnumWindows(enum, 0)
        if found:
            return found[0]
        time.sleep(0.05)
    return None


class _PersistentProc:
    """模拟 subprocess.Popen 的最小接口，供 MPVPlayer._monitor_playback / stop 使用"""

    def __init__(self, engine: "_MpvEngine", total_entries: int):
        self.engine = engine
        self.pid = engine.proc.pid
        self.total_entries = max(1, total_entries)
        self.armed = False          # 收到 start-file 后才响应结束事件，避免旧事件干扰
        self.cancelled = False      # 被新播放替换或被用户停止；监控线程据此跳过回调和状态清理
        self.returncode: Optional[int] = None
        self._done = threading.Event()

    def finish(self, returncode: int):
        if not self._done.is_set():
            self.returncode = returncode
            self._done.set()

    def wait(self, timeout: Optional[float] = None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired('mpv', timeout)
        return self.returncode

    def poll(self):
        return self.returncode if self._done.is_set() else None

    def terminate(self):
        """停止：暂停在当前帧，不关闭窗口"""
        if not self._done.is_set():
            self.cancelled = True
        self.engine.pause_active(self)

    kill = terminate


class _MpvEngine:
    """常驻 mpv 进程 + JSON IPC（Windows 命名管道）"""

    def __init__(self, owner_hwnd: Optional[int], volume: int, audio_only: bool = False,
                 geometry_owner: str = "main", log_file: Optional[str] = None,
                 log_level: Optional[str] = None, embed_hwnd: Optional[int] = None):
        self.owner_hwnd = owner_hwnd
        self.audio_only = bool(audio_only)
        self.embed_hwnd = int(embed_hwnd) if embed_hwnd else 0
        self.embedded = bool(self.embed_hwnd)
        self.geometry_owner = str(geometry_owner or "main")
        self.closing_by_us = False   # 程序主动关闭时为 True；False 表示用户自己关的（Q / 关闭窗口）
        self.hwnd: Optional[int] = None
        self.active: Optional[_PersistentProc] = None
        self._lock = threading.Lock()
        self._pipe = None
        self._playlist_pos = 0
        self._time_pos = None        # 当前这一段的播放位置（秒，相对本段起点）；用于列表高亮
        self._duration = None        # 当前媒体时长（秒）；用于自定义播放进度条
        self.secondary_sid = None    # 次字幕轨 id；仅用于诊断
        self.sub_text = None         # 当前字幕文本；仅用于诊断
        self.sub_visible = None
        self._load_gen = 0           # 每次 load() 递增，调用方据此判断位置是否属于自己这一次播放
        self.alive = False
        self.file_loaded = False
        self.fullscreen = False
        self._geometry_applied = False
        self.osc_visible = None
        self.on_osc_change = None
        self.on_osc_mode_change = None

        pipe_name = rf"\\.\pipe\vsa_mpv_{os.getpid()}_{next(_pipe_counter)}"
        if self.audio_only:
            # F6 音频专用：不创建视频窗口、不加载字幕/OSC，只保留 IPC + 音频。
            cmd = [
                get_mpv_path(),
                "--idle=yes",
                "--keep-open=no",
                "--no-video",
                "--no-sub",
                "--no-osc",
                "--no-config",
                "--no-terminal",
                f"--input-ipc-server={pipe_name}",
                "--volume-max=1000",
                f"--volume={volume}",
            ]
        else:
            cmd = [
                get_mpv_path(),
                "--idle=yes",
                "--keep-open=yes",
                "--force-window=yes",
                f"--input-ipc-server={pipe_name}",
                "--no-terminal",
                "--input-default-bindings=yes",
                "--volume-max=1000",
                f"--volume={volume}",
                "--sub-file-paths=.:subtitles:subs",
            ]
            if self.embedded:
                cmd.append(f"--wid={self.embed_hwnd}")
                cmd.append("--no-border")
            else:
                geo = wm.geometry_arg(self.geometry_owner)
                if geo:
                    cmd.append(f"--geometry={geo}")
        if log_file:
            # 排查“画面正常但短暂无声”：保留 mpv 自身 AO/设备错误日志
            cmd.append(f"--log-file={log_file}")
        if log_level:
            cmd.append(f"--msg-level={log_level}")
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            self._connect(pipe_name)
        except Exception:
            self.shutdown()
            raise

        self.alive = True
        # 不改动任何按键：用户的 mpv.conf / input.conf / 脚本照常生效
        self.command("observe_property", 1, "eof-reached")
        self.command("observe_property", 2, "playlist-pos")
        self.command("observe_property", 4, "pause")  # 仅用于调试日志
        self.command("observe_property", 5, "time-pos")  # 播放位置，仅供界面高亮当前字幕行，不写调试日志
        self.command("observe_property", 6, "fullscreen")
        self.command("observe_property", 7, "osc")
        self.command("observe_property", 8, "secondary-sid")
        self.command("observe_property", 9, "sub-text")
        self.command("observe_property", 10, "sub-visibility")
        self.command("observe_property", 28, "osd-dimensions")
        self.command("observe_property", 29, "user-data/osc/visibility")
        # 音频诊断状态：只在变化时写 trace，不改变播放行为
        self.command("observe_property", 30, "mute")
        self.command("observe_property", 31, "volume")
        self.command("observe_property", 32, "aid")
        self.command("observe_property", 33, "audio-device")
        self.command("observe_property", 34, "current-ao")
        self.command("observe_property", 35, "audio-out-params")
        self.command("observe_property", 36, "audio-params")
        self.command("observe_property", 37, "duration")

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        dt.trace('MPV', 'process_started', pid=self.proc.pid, cmd=" ".join(cmd[1:]))
        if not self.audio_only and not self.embedded:
            self._attach_to_owner()
            dt.snapshot_mpv_window('after_attach', self.hwnd)
        print(f"[悬浮窗] 常驻 MPV 已启动: PID={self.proc.pid}")

    def _attach_to_owner(self):
        """把 mpv 窗口挂到主程序窗口名下：始终在主窗口之上，但不盖住其他软件"""
        if not self.owner_hwnd:
            return
        hwnd = _find_window_of_pid(self.proc.pid)
        self.hwnd = hwnd
        if hwnd:
            _user32.SetWindowLongPtrW(hwnd, _GWLP_HWNDPARENT, self.owner_hwnd)
            wm.apply_geometry(hwnd, self.geometry_owner)
        else:
            print("[悬浮窗] 未找到 mpv 窗口，跳过悬浮设置")

    def _schedule_shared_geometry(self):
        """首个文件加载后再校正一次窗口几何：mpv 加载视频时可能按视频比例重排窗口。"""
        if self.audio_only or self.embedded or self._geometry_applied:
            return
        self._geometry_applied = True
        t = threading.Timer(0.35, self._apply_shared_geometry)
        t.daemon = True
        t.start()

    def _apply_shared_geometry(self):
        if not self.alive or self.embedded:
            return
        hwnd = self.hwnd
        try:
            if not (hwnd and _user32.IsWindow(ctypes.c_void_p(int(hwnd)))):
                hwnd = _find_window_of_pid(self.proc.pid, timeout=1.5)
                self.hwnd = hwnd
        except Exception:
            hwnd = None
        if hwnd:
            wm.apply_geometry(hwnd, self.geometry_owner)

    # ---------- IPC ----------
    def _connect(self, pipe_name: str, timeout: float = 8.0):
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"mpv 启动后立即退出 (code={self.proc.returncode})")
            try:
                self._pipe = open(pipe_name, 'r+b', buffering=0)
                self._handle = msvcrt.get_osfhandle(self._pipe.fileno())
                return
            except OSError as e:
                last_err = e
                time.sleep(0.1)
        raise RuntimeError(f"无法连接 mpv IPC: {last_err}")

    def command(self, *args) -> bool:
        if args and args[0] != 'observe_property':
            dt.trace('MPV', 'send', cmd=list(args))
        data = (json.dumps({"command": list(args)}, ensure_ascii=False) + "\n").encode('utf-8')
        try:
            with self._lock:
                view = memoryview(data)
                while view:
                    n = self._pipe.write(view)
                    view = view[n:]
            return True
        except Exception as e:
            print(f"[悬浮窗] IPC 写入失败: {e}")
            return False

    def _available(self) -> int:
        avail = wintypes.DWORD(0)
        ok = _kernel32.PeekNamedPipe(self._handle, None, 0, None, ctypes.byref(avail), None)
        if not ok:
            raise OSError("pipe closed")
        return avail.value

    def _read_loop(self):
        """用 PeekNamedPipe 轮询，避免同步管道上读写互相阻塞"""
        buf = b''
        try:
            while True:
                if self.proc.poll() is not None:
                    break
                n = self._available()
                if n == 0:
                    time.sleep(0.02)
                    continue
                with self._lock:
                    chunk = self._pipe.read(n)
                if not chunk:
                    break
                buf += chunk
                while b'\n' in buf:
                    line, buf = buf.split(b'\n', 1)
                    if line.strip():
                        try:
                            self._on_message(json.loads(line.decode('utf-8', 'replace')))
                        except Exception as e:
                            print(f"[悬浮窗] 处理 IPC 消息出错: {e}")
        except Exception:
            pass
        finally:
            try:
                if not self.embedded:
                    wm.capture_geometry(self.hwnd, self.fullscreen, self.geometry_owner)
            except Exception:
                pass
            self.alive = False
            proc = self.active
            if proc:
                proc.finish(-1)
            print("[悬浮窗] 常驻 MPV 已退出")
            if not self.closing_by_us:
                self._return_focus_to_owner()

    def _return_focus_to_owner(self):
        """用户在 mpv 里按 Q / 关闭窗口后，让主程序窗口回到前台
        （否则 Windows 会把前台交给别的窗口，主程序被盖住，看起来像消失或最小化）"""
        owner = self.owner_hwnd
        if not owner or not _user32.IsWindow(owner):
            return
        try:
            dt.trace('WIN', 'owner_before_restore', minimized=bool(_user32.IsIconic(owner)),
                     visible=bool(_user32.IsWindowVisible(owner)),
                     fg_role=dt.foreground()['role'])
            if _user32.IsIconic(owner):
                _user32.ShowWindow(owner, _SW_RESTORE)
            _user32.SetForegroundWindow(owner)
            time.sleep(0.3)
            dt.trace('WIN', 'owner_after_restore', minimized=bool(_user32.IsIconic(owner)),
                     fg_is_owner=(_user32.GetForegroundWindow() == owner),
                     fg_role=dt.foreground()['role'])
        except Exception as e:
            print(f"[悬浮窗] 归还焦点失败: {e}")

    def _on_message(self, msg: dict):
        event = msg.get("event")
        proc = self.active
        if event:
            if event == 'property-change':
                if msg.get('name') != 'time-pos':      # time-pos 每秒推送多次，不写日志
                    dt.trace('MPV', 'prop', name=msg.get('name'), data=msg.get('data'))
            elif event not in ('audio-reconfig', 'video-reconfig'):
                extra = {k: v for k, v in msg.items() if k != 'event'}
                dt.trace('MPV', 'event', name=event, **extra)
            if event in ('start-file', 'file-loaded', 'playback-restart'):
                dt.snapshot_mpv_window(event, self.hwnd)
        elif msg.get('error') not in (None, 'success'):
            dt.trace('MPV', 'reply_error', **msg)
        if event == "start-file":
            self.file_loaded = False
            self._duration = None
            if proc:
                proc.armed = True
                t0 = getattr(self, '_t_load', None)
                if t0 and not getattr(proc, '_logged_start', False):
                    proc._logged_start = True
                    print(f"[悬浮窗 {_ts()}] mpv 开始加载 (loadlist 后 {int((time.time() - t0) * 1000)}ms)")
        elif event == "property-change":
            name, data = msg.get("name"), msg.get("data")
            if name == "time-pos":
                self._time_pos = data if isinstance(data, (int, float)) else None
            elif name == "duration":
                self._duration = (float(data)
                                  if isinstance(data, (int, float)) and data > 0 else None)
            elif name == "playlist-pos" and isinstance(data, int):
                self._playlist_pos = data
            elif name == "secondary-sid":
                self.secondary_sid = data
            elif name == "sub-text":
                self.sub_text = data
            elif name == "sub-visibility":
                self.sub_visible = data
            elif name == "osd-dimensions":
                self.osd_dimensions = data if isinstance(data, dict) else None
            elif name == "fullscreen":
                self.fullscreen = bool(data)
            elif name == "osc":
                visible = str(data).lower() in ("yes", "true", "1")
                self.osc_visible = visible
                cb = getattr(self, 'on_osc_change', None)
                if cb is not None:
                    try:
                        cb(visible)
                    except Exception:
                        pass
            elif name == "user-data/osc/visibility":
                cb = getattr(self, 'on_osc_mode_change', None)
                if cb is not None:
                    try:
                        cb(str(data or ''))
                    except Exception:
                        pass
            elif name in ("eof-reached", "playlist-pos"):
                dt.trace('REPEAT', 'mpv_prop', name=name, data=data,
                         playlist_pos=self._playlist_pos, load_gen=self._load_gen)
                if name == "eof-reached" and data is True:
                    pass
            if name == "eof-reached" and data is True:
                # 最后一个条目播完（keep-open 停在最后一帧）
                if proc and proc.armed and self._playlist_pos >= proc.total_entries - 1:
                    proc.finish(0)
        elif event == "file-loaded":
            self.file_loaded = True
            self._schedule_shared_geometry()
        elif event == "shutdown":
            if not self.embedded:
                wm.capture_geometry(self.hwnd, self.fullscreen, self.geometry_owner)
        elif event == "end-file":
            dt.trace('REPEAT', 'end_file', reason=msg.get("reason"),
                     playlist_entry_id=msg.get("playlist_entry_id"),
                     total_entries=getattr(self.active, 'total_entries', None))
            # 文件加载失败（reason=stop 是被新播放替换，quit 是进程退出，均忽略）
            if proc and proc.armed and msg.get("reason") == "error":
                proc.finish(1)

    # ---------- 播放控制 ----------
    def load(self, playlist_file: str, props: dict, total_entries: int) -> _PersistentProc:
        old = self.active
        if old:
            if not old._done.is_set():
                old.cancelled = True
            old.finish(1)
        proc = _PersistentProc(self, total_entries)
        self.active = proc
        self._load_gen += 1
        self._time_pos = None
        self._duration = None
        self.osd_dimensions = None
        dt.trace('PLAYER', 'engine_load', entries=total_entries, props=props, playlist=playlist_file)
        dt.trace('REPEAT', 'engine_load', total_entries=total_entries, load_gen=self._load_gen,
                 geometry_owner=self.geometry_owner)
        print(f"[悬浮窗 {_ts()}] 发出 loadlist ({total_entries} 项)")
        self._t_load = time.time()
        for name, value in props.items():
            self.command("set_property", name, value)
        self.command("loadlist", playlist_file, "replace")
        # 必须在 loadlist 之后取消暂停：keep-open 会在上一段播完时把 mpv 置为暂停，
        # 先取消再载入会被覆盖，表现为画面跳转但不播放
        self.command("set_property", "pause", False)
        return proc

    def get_position(self):
        """返回 (本段播放位置秒 或 None, 播放代号)。代号随每次 load() 递增"""
        return self._time_pos, self._load_gen

    def get_duration(self):
        """返回当前媒体时长（秒）；未知或直播流为 None。"""
        return self._duration

    def pause_active(self, proc: _PersistentProc):
        dt.trace('PLAYER', 'engine_pause', is_active=(self.active is proc))
        if self.active is proc:
            self.command("set_property", "pause", True)
            proc.finish(1)

    def shutdown(self):
        self.closing_by_us = True
        if not self.audio_only and not self.embedded:
            wm.capture_geometry(self.hwnd, self.fullscreen, self.geometry_owner)
        self.alive = False
        try:
            if self._pipe:
                self.command("quit")
        except Exception:
            pass
        try:
            if self.proc.poll() is None:
                try:
                    self.proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
        except Exception:
            pass
        try:
            if self._pipe:
                self._pipe.close()
        except Exception:
            pass
        proc = self.active
        if proc:
            proc.finish(-1)


class FloatingMPVPlayer(MPVPlayer):
    """使用 mpv 自身窗口、悬浮在主程序之上的常驻 MPV 播放器"""

    def __init__(self):
        super().__init__()
        self._owner_hwnd: Optional[int] = None
        self._engine: Optional[_MpvEngine] = None
        self._engine_lock = threading.Lock()
        atexit.register(self.shutdown_engine)
        print("MPV悬浮窗播放器初始化完成（常驻进程模式）")

    def set_owner_hwnd(self, hwnd: Optional[int]):
        """设置主程序窗口句柄（mpv 窗口将悬浮在它之上）"""
        self._owner_hwnd = hwnd

    # ---------- 重写启动逻辑 ----------
    def _launch(self, cmd):
        from core import player_lease
        if player_lease.editor_busy():
            raise RuntimeError("字幕编辑器正在使用播放器")
        t0 = time.time()
        try:
            r = self._launch_persistent(cmd)
            dt.trace('PLAYER', 'launch_done', ms=round((time.time() - t0) * 1000))
            return r
        except Exception as e:
            dt.trace('PLAYER', 'launch_failed', error=str(e))
            print(f"[悬浮窗] 常驻模式失败，回退为独立窗口: {e}")
            return super()._launch(cmd)

    def _launch_persistent(self, cmd: List[str]):
        opts = {}
        playlist_file = None
        sub_files = []
        for arg in cmd[1:]:
            if not arg.startswith("--") or "=" not in arg:
                continue
            key, value = arg[2:].split("=", 1)
            if key == "playlist":
                playlist_file = value
            elif key == "sub-file":
                sub_files.append(value)
            else:
                opts[key] = value
        if not playlist_file:
            raise RuntimeError("命令中没有播放列表")

        with open(playlist_file, 'r', encoding='utf-8') as f:
            total = sum(1 for line in f if line.strip() and not line.startswith('#'))

        dt.trace('REPEAT', 'persistent_launch', playlist=playlist_file, lines=total,
                 repeat=getattr(self, 'repeat_count', None), sub_files=sub_files)
        with self._engine_lock:
            eng = self._engine
            if eng is None or not eng.alive or eng.proc.poll() is not None:
                if eng is not None:
                    eng.shutdown()
                eng = self._engine = _MpvEngine(self._owner_hwnd, self.volume)

        props = {
            "volume": float(opts.get("volume", self.volume)),
            "sub-auto": opts.get("sub-auto", "fuzzy"),
            "sub-visibility": opts.get("sub-visibility", "yes") == "yes",
            "sub-delay": float(opts.get("sub-delay", 0)),
            "sub-files": sub_files,
        }
        return eng.load(playlist_file, props, total)

    def _monitor_playback(self):
        """监控一次播放；只处理属于自己的那一次，不覆盖后来的播放状态"""
        proc = self.current_process
        if not isinstance(proc, _PersistentProc):
            return super()._monitor_playback()
        try:
            proc.wait()
            dt.trace('PLAYER', 'monitor_end', rc=proc.returncode, cancelled=proc.cancelled,
                     still_current=(self.current_process is proc))
            if proc.cancelled:
                return  # 被新播放替换或被用户停止，状态由 stop() / 新播放负责
            rc = proc.returncode
            dt.trace('REPEAT', 'persistent_monitor_end', rc=rc, total_entries=getattr(proc, 'total_entries', None), repeat=getattr(self, 'repeat_count', None), playlist_pos=getattr(self._engine, '_playlist_pos', None))
            print(f"MPV播放结束: 返回码={rc}")
            if self.current_process is not proc:
                return
            self.is_playing = False
            self.current_segment = None
            self.current_process = None
            if hasattr(self, 'batch_queue'):
                delattr(self, 'batch_queue')
            self._notify_end("播放完成" if rc == 0 else "播放被中断")
        except Exception as e:
            print(f"监控播放异常: {e}")

    def set_ui_dispatcher(self, dispatcher):
        """dispatcher(func) 把函数交给 UI 主线程执行（如 root.after(0, func)）"""
        self._ui_dispatch = dispatcher

    def _notify_end(self, message: str):
        cb = self.on_play_end
        if not cb:
            return
        dispatch = getattr(self, '_ui_dispatch', None)
        try:
            if dispatch:
                dispatch(lambda: cb(message))
            else:
                cb(message)
        except Exception as e:
            print(f"播放结束回调失败: {e}")

    def stop(self):
        """停止播放：常驻模式下只暂停，立即返回，不等待监控线程"""
        proc = self.current_process
        dt.trace('PLAYER', 'stop', persistent=isinstance(proc, _PersistentProc), is_playing=self.is_playing)
        if isinstance(proc, _PersistentProc):
            print("停止播放（暂停在当前帧）...")
            self.is_playing = False
            self.current_segment = None
            self.current_process = None
            proc.terminate()
            return
        super().stop()

    def get_play_position(self):
        """返回 (播放位置秒 或 None, 播放代号)；引擎未启动时返回 (None, 0)。供界面高亮当前字幕行"""
        eng = self._engine
        if eng is None or not eng.alive:
            return None, 0
        return eng.get_position()

    def shutdown_engine(self):
        """真正结束常驻 mpv（关闭悬浮窗 / 退出程序时调用）"""
        with self._engine_lock:
            eng, self._engine = self._engine, None
        if eng is not None:
            eng.shutdown()

    def cleanup(self):
        super().cleanup()
        self.shutdown_engine()
