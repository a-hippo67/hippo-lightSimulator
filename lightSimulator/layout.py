"""layout.py — 可拖拽分栏 + 可互换模块插槽。

只依赖 tkinter。布局树用嵌套元组描述：
    ("leaf", "main")
    ("h", 0.2, left_node, right_node)
    ("v", 0.8, top_node, bottom_node)

每个叶节点是一个 Slot，可通过标题栏下拉与其他 Slot 互换模块（分屏模式）。
"""
import tkinter as tk
from tkinter import ttk

SASH = 5
C_BG = "#161a20"
C_HEAD = "#20252e"
C_TEXT = "#9fb0c8"
C_SASH = "#39414f"
C_HOVER = "#5d6a7e"


class Slot(tk.Frame):
    """一个模块插槽：底部标题栏带模块下拉，用于位置互换。"""

    def __init__(self, master, names, on_swap, **kw):
        tk.Frame.__init__(self, master, bg=C_BG, **kw)
        self.names = list(names)
        self.on_swap = on_swap
        self.module_name = None

        self.body = tk.Frame(self, bg=C_BG)
        self.body.pack(fill="both", expand=True)

        head = tk.Frame(self, bg=C_HEAD, height=24)
        head.pack(fill="x", side="bottom")
        head.pack_propagate(False)

        self.var = tk.StringVar()
        self.combo = ttk.Combobox(head, textvariable=self.var, values=self.names,
                                  state="readonly", width=11, font=("Segoe UI", 8))
        self.combo.pack(side="left", padx=4, pady=2)
        self.combo.bind("<<ComboboxSelected>>", self._selected)
        self.hint = tk.Label(head, text="", bg=C_HEAD, fg="#6f7d90",
                             font=("Segoe UI", 8))
        self.hint.pack(side="left")

    def _selected(self, _e=None):
        if self.on_swap:
            self.on_swap(self, self.var.get())

    def attach(self, name, widget):
        self.module_name = name
        self.var.set(name)
        for ch in list(self.body.winfo_children()):
            ch.pack_forget()
        widget.pack(in_=self.body, fill="both", expand=True)

    def set_hint(self, text):
        self.hint.config(text=text)


class SplitPane(tk.Frame):
    """两路分栏，中间 sash 可拖拽。比例存 0~1。"""

    def __init__(self, master, orient="h", ratio=0.5, **kw):
        tk.Frame.__init__(self, master, bg=C_BG, **kw)
        self.orient = orient
        self.ratio = float(ratio)
        self.a = tk.Frame(self, bg=C_BG)
        self.b = tk.Frame(self, bg=C_BG)
        self.sash = tk.Frame(self, bg=C_SASH, cursor="sb_h_double_arrow" if orient == "h"
                             else "sb_v_double_arrow")
        self.sash.bind("<ButtonPress-1>", self._press)
        self.sash.bind("<B1-Motion>", self._drag)
        self.sash.bind("<Enter>", lambda e: self.sash.config(bg=C_HOVER))
        self.sash.bind("<Leave>", lambda e: self.sash.config(bg=C_SASH))
        self._apply()

    def _press(self, _e):
        pass

    def _drag(self, _e):
        if self.orient == "h":
            pos = self.winfo_pointerx() - self.winfo_rootx()
            total = max(1, self.winfo_width())
        else:
            pos = self.winfo_pointery() - self.winfo_rooty()
            total = max(1, self.winfo_height())
        self.set_ratio(pos / total)

    def set_ratio(self, r):
        self.ratio = max(0.08, min(0.92, float(r)))
        self._apply()

    def _apply(self):
        r = self.ratio
        if self.orient == "h":
            self.a.place(relx=0, rely=0, relwidth=r, relheight=1)
            self.b.place(relx=r, rely=0, relwidth=1 - r, relheight=1)
            self.sash.place(relx=r, rely=0, relwidth=0, relheight=1,
                            width=SASH, anchor="nw")
        else:
            self.a.place(relx=0, rely=0, relwidth=1, relheight=r)
            self.b.place(relx=0, rely=r, relwidth=1, relheight=1 - r)
            self.sash.place(relx=0, rely=r, relwidth=1, relheight=0,
                            height=SASH, anchor="nw")


def build(node, master, names, on_swap, out):
    """按布局树创建控件，叶节点 Slot 追加到 out。返回根控件。"""
    if node[0] == "leaf":
        slot = Slot(master, names, on_swap)
        slot.pack(fill="both", expand=True)
        out.append(slot)
        return slot
    orient, ratio, left, right = node
    pane = SplitPane(master, orient, ratio)
    pane.pack(fill="both", expand=True)
    build(left, pane.a, names, on_swap, out)
    build(right, pane.b, names, on_swap, out)
    return pane


# ---------------------------------------------------------------- 四种模式
# 模块名：data(数据区) / files(文件区) / main(主视角) / third(第三人称) / editor3d(3D编辑)
# 布局树 ("h"/"v", ratio, 左/上, 右/下)，ratio = 左(上)侧占比。
# 主视角必须占主体；数据/文件是窄边栏。
LAYOUTS = {
    "viewer": ("h", 0.62,
               ("v", 0.16, ("leaf", "data"), ("leaf", "main")),
               ("leaf", "third")),
    "previewer": ("h", 0.62,
                  ("v", 0.16, ("leaf", "data"), ("leaf", "main")),
                  ("leaf", "third")),
    "editor": ("h", 0.62,
               ("v", 0.16, ("leaf", "data"), ("leaf", "main")),
               ("v", 0.22, ("leaf", "files"), ("leaf", "editor3d"))),
    "split": ("h", 0.50,
              ("v", 0.30,
               ("h", 0.5, ("leaf", "data"), ("leaf", "files")),
               ("leaf", "main")),
              ("v", 0.50, ("leaf", "editor3d"), ("leaf", "third"))),
}

MODE_LABELS = [
    ("查看器", "viewer"),
    ("预览器", "previewer"),
    ("编辑器", "editor"),
    ("分屏", "split"),
]

# 各模式默认模块摆放。分屏可在运行时互换。
DEFAULTS = {
    "viewer": ["data", "main", "third"],
    "previewer": ["data", "main", "third"],
    "editor": ["data", "main", "files", "editor3d"],
    "split": ["data", "files", "main", "editor3d", "third"],
}

HAS_THIRD = ("viewer", "previewer", "split")
HAS_EDITOR = ("editor", "split")
HAS_FILES = ("editor", "split")
