# -*- coding: utf-8 -*-
"""自定义标记管理与多标记筛选对话框。"""
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk


def _scale(value):
    try:
        from ui.dpi import scale_px
        return scale_px(value)
    except Exception:
        return value


def _ask_mark_name(parent, editor, title, initial=''):
    """带应用图标的命名对话框，替代原生 simpledialog（原生图标是羽毛）。"""
    dlg = tk.Toplevel(parent)
    dlg.withdraw()
    dlg.title(title)
    dlg.transient(parent)
    dlg.resizable(False, False)
    try:
        from icon_manager import set_window_icon
        set_window_icon(dlg)
    except Exception:
        pass
    body = ttk.Frame(dlg, padding=14)
    body.pack(fill=tk.BOTH, expand=True)
    ttk.Label(body, text="标记名称：").pack(anchor="w")
    var = tk.StringVar(value=initial)
    entry = ttk.Entry(body, textvariable=var, width=28)
    entry.pack(fill=tk.X, pady=(5, 12))
    result = {'value': None}
    btns = ttk.Frame(body)
    btns.pack(fill=tk.X)
    def ok(_e=None):
        result['value'] = var.get().strip()
        dlg.destroy()
    def cancel(_e=None):
        dlg.destroy()
    ttk.Button(btns, text="确定", command=ok).pack(side=tk.RIGHT)
    ttk.Button(btns, text="取消", command=cancel).pack(side=tk.RIGHT, padx=(0, 6))
    entry.bind("<Return>", ok)
    dlg.bind("<Escape>", cancel)
    dlg.update_idletasks()
    w = max(_scale(340), dlg.winfo_reqwidth())
    h = max(_scale(150), dlg.winfo_reqheight())
    sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()
    w = min(w, sw - 30)
    h = min(h, sh - 80)
    try:
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
    except tk.TclError:
        x, y = (sw - w) // 2, (sh - h) // 2
    x = max(0, min(x, max(0, sw - w)))
    y = max(0, min(y, max(0, sh - h)))
    dlg.geometry(f"{w}x{h}+{x}+{y}")
    dlg.deiconify()
    dlg.lift()
    dlg.grab_set()
    dlg.after(30, lambda: (entry.focus_set(), entry.select_range(0, tk.END)))
    dlg.wait_window()
    try:
        if parent.winfo_exists():
            parent.grab_set()
    except tk.TclError:
        pass
    return result['value']


class _MarkDialogBase(tk.Toplevel):
    def __init__(self, editor, title, width, height):
        super().__init__(editor.win)
        self.withdraw()
        self.editor = editor
        self._desired_size = (_scale(width), _scale(height))
        self.title(title)
        self.transient(editor.win)
        self.resizable(False, False)
        try:
            from icon_manager import set_window_icon
            set_window_icon(self)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())

    def _finish_dialog(self):
        """先把内容排好、定位好，再一次性显示，避免小窗口先闪一下再变大。"""
        try:
            self.update_idletasks()
            reqw = int(self.winfo_reqwidth())
            reqh = int(self.winfo_reqheight())
        except tk.TclError:
            reqw, reqh = self._desired_size
        w = max(self._desired_size[0], reqw)
        h = max(self._desired_size[1], reqh)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(w, max(320, sw - 40))
        h = min(h, max(240, sh - 100))
        try:
            parent = self.editor.win
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            if pw <= 1 or ph <= 1:
                raise tk.TclError
            x = px + (pw - w) // 2
            y = py + (ph - h) // 2
        except tk.TclError:
            x = (sw - w) // 2
            y = (sh - h) // 2
        x = max(0, min(x, max(0, sw - w)))
        y = max(0, min(y, max(0, sh - h)))
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after(30, self.focus_force)

    def close(self):
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class MarkManagerDialog(_MarkDialogBase):
    def __init__(self, editor):
        super().__init__(editor, "管理标记", 460, 430)
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)
        ttk.Label(root, text="自定义标记（可多选添加到字幕行）",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        body = ttk.Frame(root)
        body.pack(fill=tk.BOTH, expand=True, pady=(8, 8))
        self.listbox = tk.Listbox(
            body, exportselection=False, activestyle="none",
            font=("Microsoft YaHei UI", 10), selectbackground="#0f5c8f",
            selectforeground="#ffffff")
        sb = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.rename())

        row = ttk.Frame(root)
        row.pack(fill=tk.X, pady=(0, 4))
        for text, cmd in (("新增", self.add), ("重命名", self.rename),
                          ("上移", lambda: self.move(-1)),
                          ("下移", lambda: self.move(1)),
                          ("删除", self.delete)):
            ttk.Button(row, text=text, command=cmd).pack(side=tk.LEFT, padx=(0, 5))
        foot = ttk.Frame(root)
        foot.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(foot, text="删除标记时，会同时从所有字幕行移除。",
                  foreground="#666666").pack(side=tk.LEFT)
        self._refresh()
        self._finish_dialog()

    def close(self):
        if getattr(self.editor, '_mark_manager_dlg', None) is self:
            self.editor._mark_manager_dlg = None
        super().close()

    def _names(self):
        return [m["name"] for m in self.editor._custom_marks]

    def _selected_index(self):
        sel = self.listbox.curselection()
        return int(sel[0]) if sel else -1

    def _selected_id(self):
        i = self._selected_index()
        marks = self.editor._custom_marks
        return marks[i]["id"] if 0 <= i < len(marks) else ""

    def _refresh(self, select=-1):
        self.listbox.delete(0, tk.END)
        for name in self._names():
            self.listbox.insert(tk.END, name)
        if 0 <= select < self.listbox.size():
            self.listbox.selection_set(select)
            self.listbox.activate(select)

    def add(self):
        name = _ask_mark_name(self, self.editor, "新增标记")
        if name is None:
            return
        if not self.editor.add_custom_mark(name):
            messagebox.showwarning("新增标记", "名称为空、重复或标记数量已满。", parent=self)
            return
        self._refresh(self.listbox.size())

    def rename(self):
        mid = self._selected_id()
        if not mid:
            return
        i = self._selected_index()
        old = self._names()[i]
        name = _ask_mark_name(self, self.editor, "重命名标记", old)
        if name is None:
            return
        if not self.editor.rename_custom_mark(mid, name):
            messagebox.showwarning("重命名标记", "名称为空或与已有标记重复。", parent=self)
            return
        self._refresh(i)

    def delete(self):
        mid = self._selected_id()
        if not mid:
            return
        i = self._selected_index()
        name = self._names()[i]
        if not messagebox.askyesno(
                "删除标记", f"删除“{name}”？\n所有字幕行上的这个标记也会移除。",
                parent=self):
            return
        self.editor.delete_custom_mark(mid)
        self._refresh(min(i, self.listbox.size() - 1))

    def move(self, delta):
        mid = self._selected_id()
        if not mid:
            return
        i = self._selected_index()
        if self.editor.move_custom_mark(mid, delta):
            self._refresh(max(0, min(i + delta, self.listbox.size() - 1)))


class MarkFilterDialog(_MarkDialogBase):
    def __init__(self, editor):
        super().__init__(editor, "筛选标记", 420, 500)
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)
        ttk.Label(root, text="学习状态", font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")
        self.learned_var = tk.StringVar(value=editor._learned_filter)
        learned = ttk.Frame(root)
        learned.pack(fill=tk.X, pady=(4, 10))
        for value, text in (("all", "全部"), ("learned", "已掌握"), ("unmastered", "未掌握")):
            ttk.Radiobutton(learned, text=text, value=value,
                            variable=self.learned_var).pack(side=tk.LEFT, padx=(0, 14))

        head = ttk.Frame(root)
        head.pack(fill=tk.X)
        ttk.Label(head, text="自定义标记",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side=tk.LEFT)
        ttk.Button(head, text="管理…", command=self._manage).pack(side=tk.RIGHT)

        box = ttk.Frame(root)
        box.pack(fill=tk.BOTH, expand=True, pady=(5, 8))
        canvas = tk.Canvas(box, highlightthickness=0, height=_scale(150))
        sb = ttk.Scrollbar(box, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.mark_vars = {}
        if not editor._custom_marks:
            ttk.Label(inner, text="还没有自定义标记，点“管理…”新增。",
                      foreground="#666666").pack(anchor="w", padx=4, pady=4)
        else:
            for m in editor._custom_marks:
                var = tk.BooleanVar(value=(m["id"] in editor._mark_filter_ids))
                self.mark_vars[m["id"]] = var
                ttk.Checkbutton(inner, text=m["name"], variable=var).pack(
                    anchor="w", padx=4, pady=1)

        ttk.Label(root, text="多个标记的匹配方式",
                  font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(4, 0))
        self.mode_var = tk.StringVar(value=editor._mark_filter_mode)
        mode = ttk.Frame(root)
        mode.pack(fill=tk.X, pady=(4, 8))
        ttk.Radiobutton(mode, text="满足任意一个", value="any",
                        variable=self.mode_var).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Radiobutton(mode, text="同时满足所有", value="all",
                        variable=self.mode_var).pack(side=tk.LEFT)
        ttk.Label(root, text="学习状态和自定义标记之间是“同时满足”。",
                  foreground="#666666").pack(anchor="w")

        foot = ttk.Frame(root)
        foot.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(foot, text="清除", command=self.clear).pack(side=tk.LEFT)
        self.applied_label = ttk.Label(foot, text="", foreground="#256b2e")
        self.applied_label.pack(side=tk.LEFT, padx=(10, 0))
        ttk.Button(foot, text="取消", command=self.close).pack(side=tk.RIGHT)
        ttk.Button(foot, text="应用", command=self.apply).pack(side=tk.RIGHT, padx=(0, 6))
        self._finish_dialog()

    def close(self):
        if getattr(self.editor, '_mark_filter_dlg', None) is self:
            self.editor._mark_filter_dlg = None
        super().close()

    def _manage(self):
        # 先关掉筛选面板，避免两个 grab_set 叠加；管理完再按最新标记重建。
        self.close()
        dlg = MarkManagerDialog(self.editor)
        self.editor._mark_manager_dlg = dlg
        dlg.wait_window()
        new_dlg = MarkFilterDialog(self.editor)
        self.editor._mark_filter_dlg = new_dlg

    def apply(self):
        ids = [mid for mid, var in self.mark_vars.items() if var.get()]
        try:
            self.editor.apply_mark_filter(self.learned_var.get(), ids, self.mode_var.get())
            if getattr(self, 'applied_label', None) is not None:
                self.applied_label.config(
                    text=f"已应用：显示 {len(self.editor._visible_rows())} 行")
        except Exception as exc:
            messagebox.showerror('筛选标记', str(exc), parent=self)

    def clear(self):
        # 清空筛选条件并立即应用，但保留窗口，方便继续调整标记。
        self.learned_var.set("all")
        for var in self.mark_vars.values():
            var.set(False)
        self.mode_var.set("any")
        self.apply()
