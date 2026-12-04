import tkinter as tk
from tkinter import ttk, messagebox
import os
import shutil
import json
import tempfile
from pathlib import Path

from database.manager import db_manager
from database.backup_manager import (
    DEFAULT_BACKUP_KEEP,
    list_db_backups,
    restore_db_backup,
    validate_db_file,
)
from config.settings import app_config
from config import runtime_paths

# 导入图标管理器
try:
    from icon_manager import set_window_icon
    ICON_AVAILABLE = True
except ImportError:
    ICON_AVAILABLE = False
    def set_window_icon(window):
        pass
from utils.file_utils import FileUtils


class _ParentedMessageBox:
    """存储管理内所有消息框统一挂到存储窗口，避免错误框抢到主窗口后把本窗口压到后面。"""

    def __init__(self, owner):
        self._owner = owner

    def __getattr__(self, name):
        func = getattr(messagebox, name)

        def call(*args, **kwargs):
            kwargs.setdefault('parent', self._owner.dialog)
            return func(*args, **kwargs)

        return call

class StorageDialog:
    """存储管理对话框"""
    
    def __init__(self, parent, main_window=None):
        self.parent = parent
        self.main_window = main_window
        self.messagebox = _ParentedMessageBox(self)

        # 配置文件路径
        self.config_file = os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'storage_dialog_config.json')

        # 默认配置
        self.default_config = {
            'column_widths': {
                'ID': 50,
                '项目名称': 250,  # 增加宽度以容纳类型标签
                '片段数': 80,
                '创建时间': 150,
                '视频路径': 600
            },
            'items_per_page': 20
        }

        # 加载配置
        self.config = self.load_config()

        self.create_dialog()
        self.refresh_stats()

    def load_config(self):
        """加载配置"""
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                # 合并默认配置，确保所有必要的键都存在
                for key, value in self.default_config.items():
                    if key not in config:
                        config[key] = value
                    elif isinstance(value, dict):
                        for sub_key, sub_value in value.items():
                            if sub_key not in config[key]:
                                config[key][sub_key] = sub_value
                return config
            else:
                return self.default_config.copy()
        except Exception as e:
            print(f"加载存储对话框配置失败: {e}")
            return self.default_config.copy()

    def save_config(self):
        """保存配置"""
        try:
            # 确保配置目录存在
            config_dir = os.path.dirname(self.config_file)
            os.makedirs(config_dir, exist_ok=True)

            # 保存当前列宽
            if hasattr(self, 'project_tree'):
                for col in self.config['column_widths'].keys():
                    try:
                        width = self.project_tree.column(col, 'width')
                        self.config['column_widths'][col] = width
                    except:
                        pass

            # 保存每页显示数量
            if hasattr(self, 'page_size_var'):
                try:
                    self.config['items_per_page'] = int(self.page_size_var.get())
                except:
                    pass

            tmp = self.config_file + '.tmp'
            try:
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self.config, f, indent=2, ensure_ascii=False)
                    f.flush()
                os.replace(tmp, self.config_file)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        except Exception as e:
            print(f"保存存储对话框配置失败: {e}")
    
    def create_dialog(self):
        """创建对话框"""
        self.dialog = tk.Toplevel(self.parent)
        self.dialog.withdraw()          # 先隐藏，界面和位置准备好后再显示，避免先出现在左上角再跳到中间
        self.dialog.title("存储管理")
        self.dialog.resizable(True, True)
        try:
            from ui.dpi import scale_px
            self.dialog.minsize(scale_px(720), scale_px(560))
        except Exception:
            self.dialog.minsize(720, 560)

        # 模态对话框；不设 transient，保留 Windows 原生的最小化/最大化/关闭三个标题栏按钮
        # （和帮助窗口一致。grab_set 在窗口显示之后再设置）

        # 设置窗口图标
        if ICON_AVAILABLE:
            set_window_icon(self.dialog)

        # 居中显示
        self.center_dialog()
        
        # 创建内容
        self.create_content()
        
        # 绑定事件
        self.dialog.protocol("WM_DELETE_WINDOW", self.close)

        # 界面和位置都准备好了，再显示窗口，并设置模态锁定
        self.dialog.deiconify()
        self.dialog.grab_set()
    
    def center_dialog(self):
        """居中显示对话框"""
        self.dialog.update_idletasks()

        # 使用设定的窗口尺寸；小屏幕按可用高度压缩，保证首次弹出时底部按钮可见
        screen_width = self.dialog.winfo_screenwidth()
        screen_height = self.dialog.winfo_screenheight()
        try:
            from ui.dpi import scale_px
            base_w, base_h = scale_px(720), scale_px(560)
            max_w, max_h = scale_px(850), scale_px(750)
        except Exception:
            base_w, base_h, max_w, max_h = 720, 560, 850, 750
        dialog_width = min(max_w, max(base_w, screen_width - 60))
        dialog_height = min(max_h, max(base_h, screen_height - 100))

        # 计算居中位置
        x = (screen_width - dialog_width) // 2
        y = (screen_height - dialog_height) // 2

        # 确保窗口不会超出屏幕
        if y < 0:
            y = 0
        if x < 0:
            x = 0

        self.dialog.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
    
    def create_content(self):
        """创建对话框内容"""
        main_frame = ttk.Frame(self.dialog)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=20, pady=(12, 12))

        # 项目管理区域（移除缓存详情和统计信息，让项目管理界面更大）
        # 先 pack 右下角的管理/备份区，把它需要的高度占住；否则窗口在小屏幕上
        # 被最大化、客户区高度不足时，后 pack 的“恢复最近备份 / 打开备份目录”会被裁掉。
        self.create_management_and_storage_section(main_frame)
        self.create_project_management_section(main_frame)

    def create_management_and_storage_section(self, parent):
        """创建管理操作和存储信息区域"""
        container_frame = ttk.Frame(parent)
        container_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, 15))

        # 左侧：管理操作
        management_frame = ttk.LabelFrame(container_frame, text="管理操作")
        management_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))

        # 管理操作按钮
        buttons_frame = ttk.Frame(management_frame)
        buttons_frame.pack(fill=tk.X, padx=10, pady=10)

        ttk.Button(buttons_frame, text="清空数据库", command=self.clear_database).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(buttons_frame, text="清空所有缓存", command=self.clear_all_cache).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(buttons_frame, text="清理临时文件", command=self.clean_temp_files).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(buttons_frame, text="导出数据库", command=self.export_database).pack(side=tk.LEFT)

        # 数据库备份：自动保留最近若干份，可一键恢复到最近一次同步前
        backup_frame = ttk.LabelFrame(management_frame, text="数据库备份")
        backup_frame.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.backup_info_var = tk.StringVar(value="正在读取备份...")
        ttk.Label(backup_frame, textvariable=self.backup_info_var,
                  foreground="#666666", wraplength=500,
                  justify=tk.LEFT).pack(anchor=tk.W, padx=8, pady=(6, 2))
        backup_btn_row = ttk.Frame(backup_frame)
        backup_btn_row.pack(fill=tk.X, padx=8, pady=(0, 8))
        self.restore_backup_btn = ttk.Button(
            backup_btn_row, text="恢复最近备份", command=self.restore_latest_backup)
        self.restore_backup_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(backup_btn_row, text="打开备份目录",
                   command=self.open_backup_dir).pack(side=tk.LEFT)

        # 右侧：存储信息
        storage_frame = ttk.LabelFrame(container_frame, text="存储信息")
        storage_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(10, 0))

        # 存储信息内容
        self.storage_content = ttk.Frame(storage_frame)
        self.storage_content.pack(fill=tk.BOTH, padx=10, pady=10)

        # 这里会动态创建存储信息标签
    


    def create_project_management_section(self, parent):
        """创建项目管理区域：恢复原来的单行操作布局，底部操作区预留高度。"""
        project_frame = ttk.LabelFrame(parent, text="项目管理")
        project_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(0, 15))
        project_frame.grid_columnconfigure(0, weight=1)
        project_frame.grid_rowconfigure(0, weight=1)

        # 项目列表（占满剩余高度）
        list_frame = ttk.Frame(project_frame)
        list_frame.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10, 5))

        columns = ("ID", "项目名称", "片段数", "创建时间", "视频路径")
        self.project_tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=12)

        for cid, title in (("ID", "ID"), ("项目名称", "项目名称"), ("片段数", "片段数"),
                           ("创建时间", "创建时间"), ("视频路径", "视频路径")):
            self.project_tree.heading(cid, text=title)

        column_widths = self.config['column_widths']
        self.project_tree.column("ID", width=column_widths['ID'], minwidth=50, stretch=False)
        self.project_tree.column("项目名称", width=column_widths['项目名称'], minwidth=100, stretch=False)
        self.project_tree.column("片段数", width=column_widths['片段数'], minwidth=60, stretch=False)
        self.project_tree.column("创建时间", width=column_widths['创建时间'], minwidth=100, stretch=False)
        self.project_tree.column("视频路径", width=column_widths['视频路径'], minwidth=200, stretch=False)

        self.project_tree.tag_configure('missing_video', foreground='#8b0000', background='#fff1f1')
        self.project_tree.tag_configure('missing_subtitle', foreground='#8a5a00', background='#fff8e8')
        self.project_tree.bind('<Button-1>', self.on_column_click)
        self.project_tree.bind('<ButtonRelease-1>', self.on_column_release)
        self.project_tree.bind('<B1-Motion>', self.on_column_drag)
        self.project_tree.bind('<Button-3>', self.on_project_right_click)

        project_v_scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.project_tree.yview)
        project_h_scrollbar = ttk.Scrollbar(list_frame, orient=tk.HORIZONTAL, command=self.project_tree.xview)
        self.project_tree.configure(yscrollcommand=project_v_scrollbar.set,
                                    xscrollcommand=project_h_scrollbar.set)

        self.project_tree.grid(row=0, column=0, sticky="nsew")
        project_v_scrollbar.grid(row=0, column=1, sticky="ns")
        project_h_scrollbar.grid(row=1, column=0, sticky="ew")
        list_frame.grid_rowconfigure(0, weight=1)
        list_frame.grid_columnconfigure(0, weight=1)

        # 分页变量
        self.current_page = 1
        self.page_size = self.config['items_per_page']
        self.total_projects = 0
        self.total_pages = 1

        # 分页控制区域（保留原来的单行布局，收紧左右间距）
        pagination_frame = ttk.Frame(project_frame)
        pagination_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 5))
        ttk.Button(pagination_frame, text="首页", command=self.go_first_page).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(pagination_frame, text="上页", command=self.go_prev_page).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Label(pagination_frame, text="第").pack(side=tk.LEFT, padx=(5, 2))
        self.page_var = tk.StringVar(value="1")
        page_entry = ttk.Entry(pagination_frame, textvariable=self.page_var, width=4)
        page_entry.pack(side=tk.LEFT, padx=(0, 2))
        page_entry.bind('<Return>', self.go_to_page)
        self.page_info_label = ttk.Label(pagination_frame, text="/1页")
        self.page_info_label.pack(side=tk.LEFT, padx=(2, 6))
        ttk.Button(pagination_frame, text="跳转", command=self.go_to_page).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(pagination_frame, text="下页", command=self.go_next_page).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(pagination_frame, text="末页", command=self.go_last_page).pack(side=tk.LEFT)

        ttk.Label(pagination_frame, text="每页").pack(side=tk.LEFT, padx=(6, 2))
        self.page_size_var = tk.StringVar(value=str(self.config['items_per_page']))
        page_size_entry = ttk.Entry(pagination_frame, textvariable=self.page_size_var, width=4)
        page_size_entry.pack(side=tk.LEFT, padx=(0, 2))
        page_size_entry.bind('<Return>', self.change_page_size)
        page_size_entry.bind('<FocusOut>', self.change_page_size)
        ttk.Label(pagination_frame, text="条").pack(side=tk.LEFT, padx=(2, 0))

        # 项目操作按钮（保留原来的单行排列，只收紧间距）
        project_buttons_frame = ttk.Frame(project_frame)
        project_buttons_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=(5, 10))
        for text, cmd in (
                ("刷新项目列表", self.refresh_project_list),
                ("删除选中项目", self.delete_selected_project),
                ("查看项目详情", self.show_project_details),
                ("打开输入目录", self.open_input_directory),
                ("全选", self.select_all),
                ("取消全选", self.deselect_all),
                ("反选", self.invert_selection)):
            ttk.Button(project_buttons_frame, text=text, command=cmd).pack(
                side=tk.LEFT, padx=(0, 6))

        ttk.Label(
            project_frame,
            text='红色：视频/音频路径失效（可能已移动、改名或删除）；橙色：字幕路径失效',
            foreground='#8a5a00').grid(row=3, column=0, sticky='w', padx=10, pady=(0, 6))

        self.refresh_project_list()

    def on_column_click(self, event):
        """列点击事件"""
        # 记录点击位置，用于检测是否在调整列宽
        self.column_resize_start = event.x

    def on_column_drag(self, event):
        """列拖拽事件"""
        # 检测是否在调整列宽
        pass

    def on_column_release(self, event):
        """列释放事件 - 保存列宽"""
        try:
            # 延迟保存，确保列宽已更新
            self.dialog.after(100, self.save_column_widths)
        except:
            pass

    def save_column_widths(self):
        """保存当前列宽"""
        try:
            if hasattr(self, 'project_tree'):
                for col in self.config['column_widths'].keys():
                    try:
                        width = self.project_tree.column(col, 'width')
                        self.config['column_widths'][col] = width
                    except:
                        pass
                self.save_config()
        except Exception as e:
            print(f"保存列宽失败: {e}")
    

    
    def refresh_stats(self):
        """刷新存储信息"""
        try:
            # 清空现有内容
            for widget in self.storage_content.winfo_children():
                widget.destroy()

            # 获取数据库统计
            db_stats = db_manager.get_database_stats()

            # 获取缓存目录统计
            cache_dir = app_config.cache_dir
            cache_size = FileUtils.get_directory_size(str(cache_dir)) if cache_dir.exists() else 0

            # 只显示数据库大小和缓存大小
            storage_info = [
                ("数据库大小", FileUtils.format_size(db_stats['db_size'])),
                ("缓存大小", FileUtils.format_size(cache_size))
            ]

            for label, value in storage_info:
                row_frame = ttk.Frame(self.storage_content)
                row_frame.pack(fill=tk.X, pady=3)

                ttk.Label(row_frame, text=f"{label}:", width=12).pack(side=tk.LEFT)
                ttk.Label(row_frame, text=value, foreground="blue", font=("", 9, "bold")).pack(side=tk.LEFT, padx=(5, 0))

            self.refresh_backup_info()

        except Exception as e:
            self.messagebox.showerror("错误", f"刷新存储信息失败：{e}")

    def refresh_backup_info(self):
        """刷新“数据库备份”的最近时间/数量/保留策略。"""
        if not hasattr(self, 'backup_info_var'):
            return
        try:
            backups = list_db_backups(db_manager.db_path)
            if not backups:
                self.backup_info_var.set("暂无备份；同步回主程序项目时会自动备份")
                self.restore_backup_btn.config(state=tk.DISABLED)
                return
            latest = backups[0]
            total = sum(b.size for b in backups)
            self.backup_info_var.set(
                f"最近：{latest.label} · 共 {len(backups)} 份 / {FileUtils.format_size(total)}"
                f"（最多保留 {DEFAULT_BACKUP_KEEP} 份）")
            self.restore_backup_btn.config(state=tk.NORMAL)
        except Exception as e:
            self.backup_info_var.set(f"读取备份失败：{e}")
            self.restore_backup_btn.config(state=tk.DISABLED)

    def open_backup_dir(self):
        """打开数据库备份所在目录。"""
        try:
            backup_dir = Path(db_manager.db_path).parent
            if not backup_dir.exists():
                self.messagebox.showwarning("警告", "备份目录不存在")
                return
            if os.name == 'nt':
                os.startfile(str(backup_dir))
            else:
                import subprocess
                subprocess.run(['open' if os.uname().sysname == 'Darwin' else 'xdg-open',
                                str(backup_dir)])
        except Exception as e:
            self.messagebox.showerror("错误", f"打开备份目录失败：{e}")

    def restore_latest_backup(self):
        """一键恢复最近一份数据库备份（同步前快照）。"""
        try:
            backups = list_db_backups(db_manager.db_path)
            if not backups:
                self.messagebox.showwarning("恢复备份", "没有可用的数据库备份")
                return
            latest = backups[0]
            if not validate_db_file(latest.path):
                self.messagebox.showerror(
                    "备份损坏",
                    f"最近一份备份无法通过完整性检查，已取消恢复：\n\n{latest.name}")
                return

            # 编辑器里有未同步修改时不能直接换库
            mw = self.main_window
            editor = getattr(mw, '_editor_window', None) if mw is not None else None
            if editor is not None:
                try:
                    editor_alive = bool(editor.win.winfo_exists())
                except Exception:
                    editor_alive = True
                if editor_alive:
                    self.messagebox.showwarning(
                        "先关闭字幕编辑器",
                        "字幕编辑器还开着，里面可能有尚未同步的修改。\n\n"
                        "请先关闭编辑器，再恢复数据库备份。")
                    return

            if not self.messagebox.askyesno(
                    "恢复最近备份",
                    f"将把数据库恢复到最近一份备份：\n\n{latest.label}\n{latest.name}\n\n"
                    "注意：这是整个数据库的快照，备份之后的所有改动都会回退"
                    "（包括其他项目）。\n\n"
                    "恢复前会先把当前数据库另存为 app.db.before_restore_*。\n"
                    "恢复完成后主界面会自动刷新。继续吗？",
                    icon='warning', default=messagebox.NO):
                return

            safety = restore_db_backup(latest.path, db_manager.db_path)

            # 数据库文件已替换：刷新本窗口和主界面（刷新失败不影响“已恢复”的事实）
            try:
                self.refresh_stats()
                self.refresh_project_list()
                if mw is not None:
                    mw.load_projects()
                    mw.update_stats()
            except Exception as e:
                print(f"[存储管理] 恢复后刷新界面失败: {e}")

            self.messagebox.showinfo(
                "恢复完成",
                f"已恢复到：{latest.label}\n\n"
                f"恢复前的数据库另存为：\n{os.path.basename(safety)}\n\n"
                "主界面已刷新；如果之前正在播放，请重新选择项目。")
        except Exception as e:
            self.messagebox.showerror("恢复失败", f"恢复数据库备份失败：\n{e}")
    

    
    def open_cache_dir(self):
        """打开缓存目录"""
        try:
            cache_dir = app_config.cache_dir
            if cache_dir.exists():
                os.startfile(str(cache_dir))
            else:
                self.messagebox.showwarning("警告", "缓存目录不存在")
        except Exception as e:
            self.messagebox.showerror("错误", f"打开缓存目录失败：{e}")
    
    def clean_temp_files(self):
        """清理临时文件（包括播放器临时文件、波形图、字幕缓存等）"""
        try:
            temp_files = []
            total_size = 0

            # 1. 清理缓存目录中的临时文件
            cache_dir = app_config.cache_dir
            if cache_dir.exists():
                for root, dirs, files in os.walk(cache_dir):
                    for file in files:
                        if file.startswith('temp_') or file.endswith('.tmp'):
                            file_path = os.path.join(root, file)
                            temp_files.append(file_path)
                            try:
                                total_size += os.path.getsize(file_path)
                            except:
                                pass

            # 2. 清理系统Temp目录中的播放器临时文件
            system_temp_dir = Path(tempfile.gettempdir())
            if system_temp_dir.exists():
                # 播放器临时文件：字幕、播放列表、合并视频/音频、波形图
                patterns = [
                    'tmp*.srt',      # 批量播放字幕
                    'tmp*.m3u',      # MPV播放列表
                    'tmp*.txt',      # FFmpeg concat列表
                    'tmp*.mp4',      # 临时合并视频
                    'tmp*.mp3',      # 临时合并音频
                    'waveform_*.png',      # 单段波形图
                    'multi_waveform_*.png', # 多段波形图
                    'temp_audio_*.wav'     # 临时音频（波形生成用）
                ]

                for pattern in patterns:
                    for file_path in system_temp_dir.glob(pattern):
                        temp_files.append(str(file_path))
                        try:
                            total_size += file_path.stat().st_size
                        except:
                            pass

            # 3. 清理专用字幕缓存目录
            subtitle_cache_dir = runtime_paths.subtitle_cache_dir()
            if subtitle_cache_dir.exists():
                for file_path in subtitle_cache_dir.glob("*.srt"):
                    temp_files.append(str(file_path))
                    try:
                        total_size += file_path.stat().st_size
                    except:
                        pass

            # 4. 清理关键帧缓存
            keyframe_cache_dir = cache_dir / "keyframes"
            if keyframe_cache_dir.exists():
                for file_path in keyframe_cache_dir.glob("*.json"):
                    temp_files.append(str(file_path))
                    try:
                        total_size += file_path.stat().st_size
                    except:
                        pass

            # 5. 清理预加载缓存
            preload_cache_dir = cache_dir / "preload"
            if preload_cache_dir.exists():
                for file_path in preload_cache_dir.rglob("*"):
                    if file_path.is_file():
                        temp_files.append(str(file_path))
                        try:
                            total_size += file_path.stat().st_size
                        except:
                            pass

            if not temp_files:
                self.messagebox.showinfo("信息", "没有找到临时文件")
                return

            # 显示确认对话框（包含大小信息）
            size_text = FileUtils.format_size(total_size)
            result = self.messagebox.askyesno(
                "确认清理临时文件",
                f"找到 {len(temp_files)} 个临时文件（总计 {size_text}）：\n\n"
                f"• 缓存目录临时文件\n"
                f"• 播放器临时文件 (.srt, .m3u, .txt, .mp4, .mp3)\n"
                f"• 波形图文件 (.png, .wav)\n"
                f"• 字幕缓存文件\n"
                f"• 关键帧缓存 (.json)\n"
                f"• 预加载缓存\n\n"
                f"是否删除？"
            )

            if result:
                deleted_count = 0
                failed_count = 0
                for temp_file in temp_files:
                    try:
                        os.remove(temp_file)
                        deleted_count += 1
                    except Exception:
                        failed_count += 1

                if failed_count == 0:
                    self.messagebox.showinfo("完成", f"已清理 {deleted_count} 个临时文件（{size_text}）")
                else:
                    self.messagebox.showwarning(
                        "部分成功",
                        f"已清理 {deleted_count} 个临时文件（{size_text}）\n"
                        f"失败 {failed_count} 个文件（可能正在使用）"
                    )

                self.refresh_stats()

        except Exception as e:
            self.messagebox.showerror("错误", f"清理临时文件失败：{e}")

    def clear_all_cache(self):
        """清空所有缓存（包括主缓存和字幕缓存）"""
        try:
            cache_dir = app_config.cache_dir

            # 字幕缓存目录（MPV播放器使用）
            subtitle_cache_dir = runtime_paths.subtitle_cache_dir()

            # 计算总缓存大小
            total_size = 0
            main_cache_size = 0
            subtitle_cache_size = 0

            if cache_dir.exists():
                main_cache_size = FileUtils.get_directory_size(str(cache_dir))
                total_size += main_cache_size

            if subtitle_cache_dir.exists():
                subtitle_cache_size = FileUtils.get_directory_size(str(subtitle_cache_dir))
                total_size += subtitle_cache_size

            if total_size == 0:
                self.messagebox.showinfo("信息", "缓存目录不存在或已为空，无需清理")
                return

            # 格式化大小显示
            total_size_text = FileUtils.format_size(total_size)
            main_cache_text = FileUtils.format_size(main_cache_size)
            subtitle_cache_text = FileUtils.format_size(subtitle_cache_size)

            # 第一次确认
            result = self.messagebox.askyesno(
                "确认清空缓存",
                f"这将删除所有缓存文件（总计 {total_size_text}）：\n\n"
                f"• 主缓存：{main_cache_text}\n"
                f"• 字幕缓存：{subtitle_cache_text}\n\n"
                "删除后需要重新导入视频才能播放片段。\n\n"
                "确定要继续吗？"
            )

            if result:
                # 第二次确认
                result2 = self.messagebox.askyesno(
                    "最终确认",
                    f"即将清空 {total_size_text} 的缓存数据！\n\n"
                    "此操作不可恢复，请再次确认！"
                )

                if not result2:
                    return

                deleted_count = 0

                # 删除主缓存目录内容
                if cache_dir.exists():
                    for item in cache_dir.iterdir():
                        try:
                            if item.is_file():
                                item.unlink()
                                deleted_count += 1
                            elif item.is_dir():
                                shutil.rmtree(item)
                                deleted_count += 1
                        except Exception as e:
                            print(f"删除缓存项失败 {item}: {e}")

                # 删除字幕缓存目录内容
                if subtitle_cache_dir.exists():
                    for item in subtitle_cache_dir.iterdir():
                        try:
                            if item.is_file():
                                item.unlink()
                                deleted_count += 1
                            elif item.is_dir():
                                shutil.rmtree(item)
                                deleted_count += 1
                        except Exception as e:
                            print(f"删除字幕缓存项失败 {item}: {e}")

                self.messagebox.showinfo("完成", f"已清空缓存（{total_size_text}）\n共删除 {deleted_count} 个文件/文件夹")
                self.refresh_stats()

        except Exception as e:
            self.messagebox.showerror("错误", f"清空缓存失败：{e}")

    def clear_database(self):
        """清空数据库"""
        try:
            # 获取统计信息
            stats = db_manager.get_database_stats()

            # 确认删除
            result = self.messagebox.askyesno(
                "确认清空数据库",
                f"这将删除所有数据库记录：\n"
                f"• {stats['project_count']} 个项目\n"
                f"• {stats['segment_count']} 个片段\n"
                f"• {stats['export_count']} 个导出记录\n\n"
                "此操作不可恢复，确定要继续吗？"
            )

            if result:
                # 再次确认
                result2 = self.messagebox.askyesno(
                    "最终确认",
                    "数据库清空后无法恢复，请再次确认！"
                )

                if result2:
                    db_manager.clear_all_data()
                    self.messagebox.showinfo("完成", "数据库已清空")
                    self.refresh_stats()

        except Exception as e:
            self.messagebox.showerror("错误", f"清空数据库失败：{e}")

    def export_database(self):
        """导出数据库"""
        try:
            from tkinter import filedialog

            # 选择导出位置
            export_path = filedialog.asksaveasfilename(
                title="导出数据库",
                defaultextension=".db",
                filetypes=[("数据库文件", "*.db"), ("所有文件", "*.*")],
                parent=self.dialog
            )

            if export_path:
                # 复制数据库文件
                db_path = app_config.db_file
                if db_path.exists():
                    shutil.copy2(str(db_path), export_path)
                    self.messagebox.showinfo("完成", f"数据库已导出到：\n{export_path}")
                else:
                    self.messagebox.showerror("错误", "数据库文件不存在")

        except Exception as e:
            self.messagebox.showerror("错误", f"导出数据库失败：{e}")

    @staticmethod
    def _project_file_tags(video_path, subtitle_path):
        """只做显示标记；不修改项目路径，也不隐藏项目。"""
        if not video_path or not os.path.exists(video_path):
            return ('missing_video',)
        if subtitle_path and not os.path.exists(subtitle_path):
            return ('missing_subtitle',)
        return ()

    def refresh_project_list(self):
        """刷新项目列表（分页显示）"""
        try:
            # 清空现有项目列表
            for item in self.project_tree.get_children():
                self.project_tree.delete(item)

            # 获取所有项目
            all_projects = db_manager.get_all_projects()
            self.total_projects = len(all_projects)

            # 计算总页数
            self.total_pages = max(1, (self.total_projects + self.page_size - 1) // self.page_size)

            # 确保当前页在有效范围内
            if self.current_page > self.total_pages:
                self.current_page = self.total_pages
            if self.current_page < 1:
                self.current_page = 1

            # 计算当前页的项目范围
            start_index = (self.current_page - 1) * self.page_size
            end_index = min(start_index + self.page_size, self.total_projects)

            # 显示当前页的项目
            current_projects = all_projects[start_index:end_index]

            for project in current_projects:
                # 获取项目的片段数量
                segment_count = db_manager.get_segment_count(project.id)

                # 格式化创建时间
                created_time = project.created_at.strftime("%Y-%m-%d %H:%M") if project.created_at else "未知"

                # 判断项目类型并添加类型标签
                is_audio = FileUtils.is_audio_file(project.video_path)
                media_type = "[音频]" if is_audio else "[视频]"
                project_name_with_type = f"{media_type} {project.name}"

                # 插入项目数据（使用带类型标签的项目名称）
                self.project_tree.insert("", "end", values=(
                    project.id,
                    project_name_with_type,  # 使用带类型标签的项目名称
                    segment_count,
                    created_time,
                    project.video_path
                ), tags=self._project_file_tags(project.video_path, project.subtitle_path))

            # 更新分页信息
            self.update_pagination_info()

        except Exception as e:
            self.messagebox.showerror("错误", f"刷新项目列表失败：{e}")

    def on_project_right_click(self, event):
        """项目列表右键：一级菜单“打开编辑器”"""
        item = self.project_tree.identify_row(event.y)
        if not item:
            return
        if item not in self.project_tree.selection():
            self.project_tree.selection_set(item)
        try:
            project_id = int(self.project_tree.item(item)['values'][0])
        except (IndexError, TypeError, ValueError):
            return
        m = tk.Menu(self.dialog, tearoff=0)
        m.add_command(label="打开编辑器", command=lambda: self.open_project_editor(project_id))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def open_project_editor(self, project_id):
        mw = self.main_window
        if mw is not None and hasattr(mw, 'open_project_editor'):
            mw.open_project_editor(project_id)
        else:
            self.messagebox.showinfo("打开编辑器", "找不到主窗口，无法打开项目编辑器。", parent=self.dialog)

    def update_pagination_info(self):
        """更新分页信息显示"""
        self.page_var.set(str(self.current_page))
        self.page_info_label.config(text=f"/{self.total_pages}页 · {self.total_projects}项")

    def go_first_page(self):
        """跳转到首页"""
        self.current_page = 1
        self.refresh_project_list()

    def go_prev_page(self):
        """跳转到上一页"""
        if self.current_page > 1:
            self.current_page -= 1
            self.refresh_project_list()

    def go_next_page(self):
        """跳转到下一页"""
        if self.current_page < self.total_pages:
            self.current_page += 1
            self.refresh_project_list()

    def go_last_page(self):
        """跳转到末页"""
        self.current_page = self.total_pages
        self.refresh_project_list()

    def go_to_page(self, event=None):
        """跳转到指定页"""
        try:
            page = int(self.page_var.get())
            if 1 <= page <= self.total_pages:
                self.current_page = page
                self.refresh_project_list()
            else:
                self.messagebox.showwarning("提示", f"页码必须在1-{self.total_pages}之间")
                self.page_var.set(str(self.current_page))
        except ValueError:
            self.messagebox.showerror("错误", "请输入有效的页码")
            self.page_var.set(str(self.current_page))

    def change_page_size(self, event=None):
        """改变每页显示数量"""
        try:
            new_size = int(self.page_size_var.get())
            if new_size <= 0:
                raise ValueError("页面大小必须大于0")
            if new_size > 1000:
                raise ValueError("页面大小不能超过1000")

            self.page_size = new_size
            self.current_page = 1  # 重置到第一页

            # 保存配置
            self.config['items_per_page'] = new_size
            self.save_config()

            self.refresh_project_list()
        except ValueError as e:
            if "页面大小" in str(e):
                self.messagebox.showwarning("提示", str(e), parent=self.dialog)
            else:
                self.messagebox.showwarning("提示", "请输入有效的数字", parent=self.dialog)
            self.page_size_var.set(str(self.page_size))

    def select_all(self):
        """全选所有项目"""
        try:
            # 获取所有项目
            all_items = self.project_tree.get_children()
            # 选中所有项目
            self.project_tree.selection_set(all_items)
        except Exception as e:
            self.messagebox.showerror("错误", f"全选失败：{e}")

    def deselect_all(self):
        """取消全选"""
        try:
            # 清除所有选中项
            self.project_tree.selection_remove(self.project_tree.selection())
        except Exception as e:
            self.messagebox.showerror("错误", f"取消全选失败：{e}")

    def invert_selection(self):
        """反选"""
        try:
            # 获取所有项目
            all_items = self.project_tree.get_children()
            # 获取当前选中的项目
            selected_items = self.project_tree.selection()

            # 计算需要选中的项目（未选中的项目）
            items_to_select = [item for item in all_items if item not in selected_items]

            # 先清除所有选中
            for item in selected_items:
                self.project_tree.selection_remove(item)

            # 选中之前未选中的项目
            for item in items_to_select:
                self.project_tree.selection_add(item)
        except Exception as e:
            self.messagebox.showerror("错误", f"反选失败：{e}")

    def delete_selected_project(self):
        """删除选中的项目（支持多选）"""
        try:
            selected_items = self.project_tree.selection()
            if not selected_items:
                self.messagebox.showwarning("提示", "请先选择要删除的项目", parent=self.dialog)
                return

            # 获取所有选中项目的信息
            projects_to_delete = []
            total_segments = 0

            for selected_item in selected_items:
                values = self.project_tree.item(selected_item)['values']
                project_id = values[0]
                project_name_with_type = values[1]  # 包含类型标签的项目名称
                segment_count = values[2]

                # 提取纯项目名称（去掉类型标签）
                if project_name_with_type.startswith('[音频] '):
                    project_name = project_name_with_type[4:]  # 去掉 '[音频] '（4个字符）
                elif project_name_with_type.startswith('[视频] '):
                    project_name = project_name_with_type[4:]  # 去掉 '[视频] '（4个字符）
                else:
                    project_name = project_name_with_type  # 兜底处理

                projects_to_delete.append({
                    'id': project_id,
                    'name': project_name,
                    'segments': segment_count
                })
                total_segments += segment_count

            # 构建确认信息
            if len(projects_to_delete) == 1:
                # 单个项目删除
                project = projects_to_delete[0]
                confirm_msg = (
                    f"确定要删除项目 '{project['name']}' 吗？\n\n"
                    f"项目ID: {project['id']}\n"
                    f"片段数: {project['segments']}\n\n"
                    f"此操作将删除：\n"
                    f"• 项目记录\n"
                    f"• 所有字幕片段数据\n"
                    f"• 相关导出记录\n\n"
                    f"此操作不可恢复！"
                )
            else:
                # 多个项目删除
                project_list = "\n".join([f"  • {p['name']} (ID: {p['id']}, 片段数: {p['segments']})"
                                         for p in projects_to_delete[:5]])  # 最多显示5个
                if len(projects_to_delete) > 5:
                    project_list += f"\n  • ... 等共 {len(projects_to_delete)} 个项目"

                confirm_msg = (
                    f"确定要删除以下 {len(projects_to_delete)} 个项目吗？\n\n"
                    f"{project_list}\n\n"
                    f"总片段数: {total_segments}\n\n"
                    f"此操作将删除：\n"
                    f"• 所有项目记录\n"
                    f"• 所有字幕片段数据\n"
                    f"• 所有相关导出记录\n\n"
                    f"此操作不可恢复！"
                )

            # 确认删除
            result = self.messagebox.askyesno("确认删除项目", confirm_msg, parent=self.dialog)

            if result:
                # 执行删除
                success_count = 0
                failed_projects = []

                for project in projects_to_delete:
                    success = db_manager.delete_project_completely(project['id'])
                    if success:
                        success_count += 1
                    else:
                        failed_projects.append(project['name'])

                # 显示结果
                if success_count == len(projects_to_delete):
                    self.messagebox.showinfo("成功", f"已成功删除 {success_count} 个项目", parent=self.dialog)
                elif success_count > 0:
                    failed_msg = "、".join(failed_projects)
                    self.messagebox.showwarning(
                        "部分成功",
                        f"成功删除 {success_count} 个项目\n"
                        f"失败 {len(failed_projects)} 个项目：{failed_msg}",
                        parent=self.dialog
                    )
                else:
                    self.messagebox.showerror("失败", "删除所有项目失败", parent=self.dialog)

                # 刷新列表和统计
                self.refresh_project_list()
                self.refresh_stats()

        except Exception as e:
            self.messagebox.showerror("错误", f"删除项目失败：{e}", parent=self.dialog)

    def show_project_details(self):
        """显示项目详情"""
        try:
            selected_items = self.project_tree.selection()
            if not selected_items:
                self.messagebox.showwarning("提示", "请先选择要查看的项目")
                return

            # 获取选中项目的信息
            selected_item = selected_items[0]
            values = self.project_tree.item(selected_item)['values']
            project_id = values[0]

            # 获取项目详细信息
            projects = db_manager.get_all_projects()
            project = None
            for p in projects:
                if p.id == project_id:
                    project = p
                    break

            if not project:
                self.messagebox.showerror("错误", "项目不存在")
                return

            # 获取项目统计信息
            segment_count = db_manager.get_segment_count(project.id)
            project_exports = db_manager.get_export_records(project.id)

            # 显示详情对话框
            detail_info = f"""项目详细信息：

基本信息：
• 项目ID: {project.id}
• 项目名称: {project.name}
• 创建时间: {project.created_at.strftime('%Y-%m-%d %H:%M:%S') if project.created_at else '未知'}

文件信息：
• 视频路径: {project.video_path}
• 字幕路径: {project.subtitle_path}
• 缓存目录: {project.cache_dir}

统计信息：
• 字幕片段数: {segment_count}
• 导出记录数: {len(project_exports)}

文件状态：
• 视频文件存在: {'是' if os.path.exists(project.video_path) else '否'}
• 字幕文件存在: {'是' if os.path.exists(project.subtitle_path) else '否'}
• 缓存目录存在: {'是' if os.path.exists(project.cache_dir) else '否'}"""

            self.messagebox.showinfo(f"项目详情 - {project.name}", detail_info)

        except Exception as e:
            self.messagebox.showerror("错误", f"显示项目详情失败：{e}")

    def open_input_directory(self):
        """打开输入目录（视频/音频文件所在目录）"""
        try:
            selected_items = self.project_tree.selection()
            if not selected_items:
                self.messagebox.showwarning("提示", "请先选择要打开目录的项目")
                return

            # 获取选中项目的信息
            selected_item = selected_items[0]
            values = self.project_tree.item(selected_item)['values']
            project_id = values[0]
            video_path = values[4]  # 视频路径在第5列

            # 检查视频路径是否存在
            if not os.path.exists(video_path):
                self.messagebox.showerror("错误", f"视频/音频文件不存在：\n{video_path}")
                return

            # 获取文件所在目录
            input_dir = os.path.dirname(video_path)

            # 检查目录是否存在
            if not os.path.exists(input_dir):
                self.messagebox.showerror("错误", f"目录不存在：\n{input_dir}")
                return

            # 打开目录并选中该文件。explorer /select 的退出码总是 1，不能用来判断成败
            try:
                import subprocess
                subprocess.run(['explorer', '/select,', os.path.abspath(video_path)])
            except Exception:
                os.startfile(input_dir)      # 回退：至少打开所在文件夹

        except Exception as e:
            self.messagebox.showerror("错误", f"打开输入目录失败：{e}")

    def close(self):
        """关闭对话框"""
        # 保存配置
        self.save_config()

        if self.dialog:
            self.dialog.grab_release()
            self.dialog.destroy()
            self.dialog = None

    def show(self):
        """显示对话框"""
        self.dialog.wait_window()
