"""
app.py — 3DEditor 主程序。

纯 Python 标准库 + tkinter，无第三方依赖。
启动：python app.py
"""

import json
import math
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

# 允许直接 python app.py 运行
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from core.math3d import (Vec3, Quat, rad, deg, OrbitCamera, clamp)
from core.mesh import (make_primitive, export_obj, export_stl, import_obj,
                       Mesh, PRIMITIVES)
from core.scene import (Scene, SceneObject, Material, MATERIAL_PRESETS,
                        create_primitive, create_light, create_camera,
                        create_empty, default_scene, create_optic,
                        default_optics_scene)

_PARENT = os.path.dirname(_HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)
import optics_format
from core.render import render_raster
from core.imageio import save_png
from core.history import (History, AddCmd, RemoveCmd, collect_subtree_dicts,
                          SceneSwapCmd, PropCmd, RenameCmd)
from ui.viewport import Viewport
from ui.panels import OutlinerPanel, PropertiesPanel

APP_NAME = "3DEditor"
FILE_EXT = ".3ded"
BG = "#1e222a"
PANEL = "#232630"
FG = "#d6dae2"
FG_DIM = "#8f96a3"
ACCENT = "#4f8ef7"


class EditorApp(tk.Tk):

    def __init__(self):
        tk.Tk.__init__(self)
        # DPI 缩放因子：4K 屏 250% 时约 2.5。所有硬编码像素尺寸都要乘它，
        # 否则面板会挤成一团（字号用 pt 会自动缩放，像素宽度不会）。
        try:
            self.scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.scale = 1.0
        s = self.scale
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        W = min(int(1380 * s), int(sw * 0.92))
        H = min(int(880 * s), int(sh * 0.92))
        self.title("3DEditor — 未命名场景")
        self.geometry("%dx%d+%d+%d" % (W, H, max(0, (sw - W) // 2),
                                       max(0, (sh - H) // 3)))
        self.minsize(int(960 * s), int(600 * s))
        self.configure(bg=BG)

        self.scene = default_optics_scene()
        self.camera = OrbitCamera(target=(0.0, 1.0, 0.0), distance=13.5,
                                  yaw=rad(-34.0), pitch=rad(19.0),
                                  fov=rad(42.0))
        self.history = History(self.scene)
        self.history.on_change = self._on_history
        self.material_presets = MATERIAL_PRESETS
        self.current_path = None
        self._dirty = False
        self._render_job = None
        self.on_viewport_stats = self._on_vp_stats

        self._init_style()
        self._build_menu()
        self._build_toolbar()
        self._build_body()
        self._build_status()
        self._bind_keys()

        self.protocol("WM_DELETE_WINDOW", self.cmd_quit)
        self.after(60, self._first_render)

    # ---------------------------------------------------------- 样式
    def _init_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=PANEL, foreground=FG,
                     fieldbackground="#15181e", bordercolor="#333846",
                     focuscolor=ACCENT)
        st.configure("TFrame", background=PANEL)
        st.configure("TLabel", background=PANEL, foreground=FG)
        st.configure("TButton", background="#2c313d", foreground=FG,
                     borderwidth=0, padding=(8, 4))
        st.map("TButton",
               background=[("active", "#3a4150"), ("pressed", "#454d5e")],
               foreground=[("disabled", "#5b6270")])
        st.configure("TEntry", fieldbackground="#15181e", foreground=FG,
                     insertcolor=FG, borderwidth=1)
        st.configure("TCombobox", fieldbackground="#15181e", foreground=FG,
                     background="#2c313d", arrowcolor=FG)
        st.map("TCombobox",
               fieldbackground=[("readonly", "#15181e")],
               foreground=[("readonly", FG)])
        st.configure("TCheckbutton", background=PANEL, foreground=FG)
        st.map("TCheckbutton", background=[("active", PANEL)])
        st.configure("TSeparator", background="#333846")
        st.configure("Treeview", background="#1a1d24", fieldbackground="#1a1d24",
                     foreground=FG, borderwidth=0, rowheight=21)
        st.map("Treeview", background=[("selected", "#3a4a66")],
               foreground=[("selected", "#ffffff")])
        st.configure("TNotebook", background=PANEL, borderwidth=0)
        st.configure("TNotebook.Tab", background="#2c313d", foreground=FG_DIM,
                     padding=(10, 4))
        st.map("TNotebook.Tab", background=[("selected", PANEL)],
               foreground=[("selected", FG)])
        st.configure("Vertical.TScrollbar", background="#2c313d",
                     troughcolor="#161a20", arrowcolor=FG_DIM, borderwidth=0,
                     bordercolor="#161a20", lightcolor="#2c313d",
                     darkcolor="#2c313d", arrowsize=12)
        st.map("Vertical.TScrollbar",
               background=[("active", "#3a4150")])
        st.configure("Scale", background=PANEL, troughcolor="#15181e")
        # clam 主题下 Scale 的滑块颜色取自 background，轨道取自 troughcolor
        st.configure("Panel.Horizontal.TScale", background="#8f97a5",
                     troughcolor="#12151a", bordercolor="#12151a",
                     lightcolor="#8f97a5", darkcolor="#6b7280")
        st.map("Panel.Horizontal.TScale",
               background=[("active", ACCENT), ("pressed", ACCENT)])

    # ---------------------------------------------------------- 菜单
    def _build_menu(self):
        mb = tk.Menu(self)
        m_file = tk.Menu(mb, tearoff=0)
        m_file.add_command(label="新建场景", accelerator="Ctrl+N", command=self.cmd_new)
        m_file.add_command(label="打开…", accelerator="Ctrl+O", command=self.cmd_open)
        m_file.add_separator()
        m_file.add_command(label="保存", accelerator="Ctrl+S", command=self.cmd_save)
        m_file.add_command(label="另存为…", accelerator="Ctrl+Shift+S",
                           command=self.cmd_save_as)
        m_file.add_separator()
        m_file.add_command(label="导入 OBJ…", command=self.cmd_import_obj)
        m_file.add_command(label="导出 OBJ…", command=self.cmd_export_obj)
        m_file.add_command(label="导出 STL…", command=self.cmd_export_stl)
        m_file.add_separator()
        m_file.add_command(label="导入光学场景 TOML…",
                           command=self.cmd_import_optics)
        m_file.add_command(label="导出光学场景 TOML…",
                           command=self.cmd_export_optics)
        m_file.add_separator()
        m_file.add_command(label="渲染图片…", accelerator="F12",
                           command=self.cmd_render_image)
        m_file.add_separator()
        m_file.add_command(label="退出", command=self.cmd_quit)
        mb.add_cascade(label="文件", menu=m_file)

        m_edit = tk.Menu(mb, tearoff=0)
        m_edit.add_command(label="撤销", accelerator="Ctrl+Z", command=self.cmd_undo)
        m_edit.add_command(label="重做", accelerator="Ctrl+Y", command=self.cmd_redo)
        m_edit.add_separator()
        m_edit.add_command(label="复制对象", accelerator="Ctrl+D",
                           command=self.cmd_duplicate)
        m_edit.add_command(label="删除", accelerator="Delete", command=self.cmd_delete)
        m_edit.add_separator()
        m_edit.add_command(label="全选", accelerator="Ctrl+A", command=self.cmd_select_all)
        m_edit.add_command(label="取消选择", accelerator="Esc",
                           command=self.cmd_deselect)
        mb.add_cascade(label="编辑", menu=m_edit)

        m_add = tk.Menu(mb, tearoff=0)
        for kind, label in (("cube", "立方体"), ("sphere", "球体"),
                            ("cylinder", "圆柱"), ("cone", "圆锥"),
                            ("torus", "圆环"), ("plane", "平面"),
                            ("capsule", "胶囊"), ("pyramid", "棱锥")):
            m_add.add_command(label=label,
                              command=lambda k=kind: self.cmd_add(k))
        m_add.add_separator()
        m_add.add_command(label="球镜 (optic)",
                          command=lambda: self.cmd_add("optic_sphere"))
        m_add.add_command(label="棱镜 (optic)",
                          command=lambda: self.cmd_add("optic_prism"))
        m_add.add_command(label="变折射率柱 (optic)",
                          command=lambda: self.cmd_add("optic_grin"))
        m_add.add_command(label="黑洞 (optic)",
                          command=lambda: self.cmd_add("optic_blackhole"))
        m_add.add_command(label="观测点 (optic)",
                          command=lambda: self.cmd_add("optic_observer"))
        m_add.add_separator()
        m_add.add_command(label="点光", command=lambda: self.cmd_add("light_point"))
        m_add.add_command(label="方向光", command=lambda: self.cmd_add("light_dir"))
        m_add.add_command(label="聚光", command=lambda: self.cmd_add("light_spot"))
        m_add.add_command(label="相机", command=lambda: self.cmd_add("camera"))
        m_add.add_command(label="空物体", command=lambda: self.cmd_add("empty"))
        mb.add_cascade(label="添加", menu=m_add)

        m_view = tk.Menu(mb, tearoff=0)
        for name, label, acc in (("front", "前视图", "Num1"), ("back", "后视图", ""),
                                 ("left", "左视图", ""), ("right", "右视图", "Num3"),
                                 ("top", "顶视图", "Num7"), ("bottom", "底视图", ""),
                                 ("persp", "透视图", "Num5")):
            m_view.add_command(label=label, accelerator=acc,
                               command=lambda n=name: self.viewport.set_view(n))
        m_view.add_separator()
        m_view.add_command(label="正交/透视切换", accelerator="Space",
                           command=lambda: self.viewport.toggle_ortho())
        m_view.add_command(label="框选全体", accelerator="F",
                           command=lambda: self.viewport.frame_all())
        m_view.add_command(label="框选选中", accelerator="Shift+F",
                           command=lambda: self.viewport.frame_selection())
        m_view.add_separator()
        m_view.add_command(label="实体", command=lambda: self._set_shading("solid"))
        m_view.add_command(label="线框", command=lambda: self._set_shading("wire"))
        m_view.add_command(label="实体+线框",
                           command=lambda: self._set_shading("solid_wire"))
        m_view.add_separator()
        m_view.add_command(label="显示网格", command=self._toggle_grid)
        m_view.add_command(label="显示阴影", command=self._toggle_shadow)
        mb.add_cascade(label="视图", menu=m_view)

        m_help = tk.Menu(mb, tearoff=0)
        m_help.add_command(label="快捷键", command=self.cmd_help)
        m_help.add_command(label="关于", command=self.cmd_about)
        mb.add_cascade(label="帮助", menu=m_help)

        self.config(menu=mb)

    # ---------------------------------------------------------- 工具栏
    def _build_toolbar(self):
        s = self.scale
        bar = tk.Frame(self, bg="#191c22", height=int(40 * s))
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)

        def sep():
            tk.Frame(bar, bg="#2e3440", width=1).pack(side="left", fill="y",
                                                      padx=6, pady=8)

        self._tool_btns = {}
        for tool, label, key in (("select", "选择", "Q"), ("move", "移动", "W"),
                                 ("rotate", "旋转", "E"), ("scale", "缩放", "R")):
            b = tk.Button(bar, text=label, bd=0, relief="flat",
                          bg="#2c313d", fg=FG, activebackground="#3a4150",
                          activeforeground="#fff", padx=12, pady=5,
                          font=("Segoe UI", 9),
                          command=lambda t=tool: self._set_tool(t))
            b.pack(side="left", padx=(6 if tool == "select" else 2, 0), pady=6)
            self._tool_btns[tool] = b
        sep()

        self.space_btn = tk.Button(bar, text="全局坐标", bd=0, relief="flat",
                                   bg="#2c313d", fg=FG, padx=10, pady=5,
                                   font=("Segoe UI", 9),
                                   command=self._toggle_space)
        self.space_btn.pack(side="left", padx=2, pady=6)

        self.snap_btn = tk.Button(bar, text="吸附 0.5", bd=0, relief="flat",
                                  bg="#2c313d", fg=FG, padx=10, pady=5,
                                  font=("Segoe UI", 9),
                                  command=self._toggle_snap)
        self.snap_btn.pack(side="left", padx=2, pady=6)
        sep()

        for kind, label in (("cube", "立方"), ("sphere", "球"),
                            ("cylinder", "柱"), ("torus", "环")):
            b = tk.Button(bar, text=label, bd=0, relief="flat", bg="#2c313d",
                          fg=FG, padx=9, pady=5, font=("Segoe UI", 9),
                          command=lambda k=kind: self.cmd_add(k))
            b.pack(side="left", padx=2, pady=6)
        sep()

        self.shade_btn = tk.Button(bar, text="实体", bd=0, relief="flat",
                                   bg="#2c313d", fg=FG, padx=10, pady=5,
                                   font=("Segoe UI", 9),
                                   command=self._cycle_shading)
        self.shade_btn.pack(side="left", padx=2, pady=6)

        self.ortho_btn = tk.Button(bar, text="透视", bd=0, relief="flat",
                                   bg="#2c313d", fg=FG, padx=10, pady=5,
                                   font=("Segoe UI", 9),
                                   command=lambda: self.viewport.toggle_ortho())
        self.ortho_btn.pack(side="left", padx=2, pady=6)

        right = tk.Frame(bar, bg="#191c22")
        right.pack(side="right", padx=8)
        tk.Button(right, text="渲染图片", bd=0, relief="flat", bg=ACCENT,
                  fg="#ffffff", activebackground="#3f7ce0", activeforeground="#fff",
                  padx=12, pady=5, font=("Segoe UI", 9, "bold"),
                  command=self.cmd_render_image).pack(side="right", pady=6)

    # ---------------------------------------------------------- 主体
    def _build_body(self):
        s = self.scale
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True)

        self.left = tk.Frame(body, bg=PANEL, width=int(230 * s))
        self.left.pack(side="left", fill="y")
        self.left.pack_propagate(False)
        # 面板与视口之间压一条深色分隔线，顺便盖掉 ttk 边框露出的浅色描边
        tk.Frame(body, bg="#0e1116", width=max(1, int(s))).pack(
            side="left", fill="y")

        self.right = tk.Frame(body, bg=PANEL, width=int(272 * s))
        self.right.pack(side="right", fill="y")
        self.right.pack_propagate(False)

        self.center = tk.Frame(body, bg=BG)
        self.center.pack(side="left", fill="both", expand=True)

        self.viewport = Viewport(self.center, self)
        self.viewport.pack(fill="both", expand=True)

        self.outliner = OutlinerPanel(self.left, self)
        # 先压一条深色竖条，再让大纲填满剩余空间：ttk.Treeview 在 Windows
        # 下会画一道系统色的细边框，深色主题里看得很扎眼，直接盖掉。
        tk.Frame(self.left, bg="#12151a", width=max(2, int(5 * s))).pack(
            side="right", fill="y")
        self.outliner.pack(fill="both", expand=True)

        # 右侧：属性 + 标签页
        nb = ttk.Notebook(self.right)
        nb.pack(fill="both", expand=True, padx=2, pady=2)

        prop_wrap = ttk.Frame(nb)
        canvas = tk.Canvas(prop_wrap, bg=PANEL, highlightthickness=0)
        self.properties = PropertiesPanel(canvas, self)
        self.prop_canvas = canvas
        canvas.create_window((0, 0), window=self.properties, anchor="nw",
                             width=int(258 * s))
        canvas.pack(side="left", fill="both", expand=True)

        def _prop_wheel(e):
            canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
            return "break"

        canvas.bind("<MouseWheel>", _prop_wheel)
        self.properties.bind("<MouseWheel>", _prop_wheel)

        def _on_prop_conf(_e):
            canvas.configure(scrollregion=canvas.bbox("all"))
        self.properties.bind("<Configure>", _on_prop_conf)
        nb.add(prop_wrap, text="属性")

        # 渲染设置页
        rs = ttk.Frame(nb, padding=8)
        ttk.Label(rs, text="离屏渲染（z-buffer 光栅化）",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(rs)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="分辨率").pack(side="left")
        self.render_res = ttk.Combobox(row, state="readonly", width=12,
                                       values=["640 x 480", "960 x 720",
                                               "1280 x 960", "1600 x 1200",
                                               "1920 x 1440"])
        self.render_res.set("960 x 720")
        self.render_res.pack(side="right")
        ttk.Button(rs, text="渲染并保存 PNG",
                   command=self.cmd_render_image).pack(fill="x", pady=(12, 0))
        ttk.Label(rs, text="纯 Python 光栅化（z-buffer），无网格线与投影阴影，"
                           "输出的是干净成品图。1080p 约需数秒。",
                  foreground=FG_DIM, wraplength=240).pack(anchor="w", pady=(8, 0))
        nb.add(rs, text="渲染")

        self.outliner.refresh()
        self.properties.refresh()

    # ---------------------------------------------------------- 状态栏
    def _build_status(self):
        s = self.scale
        bar = tk.Frame(self, bg="#191c22", height=int(24 * s))
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.status_left = tk.Label(bar, text="就绪", bg="#191c22", fg=FG_DIM,
                                    font=("Segoe UI", 8), anchor="w")
        self.status_left.pack(side="left", padx=10)
        self.status_right = tk.Label(bar, text="", bg="#191c22", fg=FG_DIM,
                                     font=("Segoe UI", 8), anchor="e")
        self.status_right.pack(side="right", padx=10)
        self._update_status()

    # ---------------------------------------------------------- 快捷键
    def _bind_keys(self):
        b = self.bind
        b("<Control-n>", lambda e: self.cmd_new())
        b("<Control-o>", lambda e: self.cmd_open())
        b("<Control-s>", lambda e: self.cmd_save())
        b("<Control-Shift-S>", lambda e: self.cmd_save_as())
        b("<Control-z>", lambda e: self.cmd_undo())
        b("<Control-y>", lambda e: self.cmd_redo())
        b("<Control-Shift-Z>", lambda e: self.cmd_redo())
        b("<Control-d>", lambda e: self.cmd_duplicate())
        b("<Control-a>", lambda e: self.cmd_select_all())
        b("<Delete>", lambda e: self.cmd_delete())
        b("<Escape>", lambda e: self.cmd_deselect())
        b("<F12>", lambda e: self.cmd_render_image())
        b("<KeyPress-q>", lambda e: self._set_tool("select"))
        b("<KeyPress-w>", lambda e: self._set_tool("move"))
        b("<KeyPress-e>", lambda e: self._set_tool("rotate"))
        b("<KeyPress-r>", lambda e: self._set_tool("scale"))
        b("<KeyPress-g>", lambda e: self._set_tool("move"))
        b("<KeyPress-s>", lambda e: self._set_tool("scale"))
        b("<KeyPress-f>", lambda e: self.viewport.frame_all())
        b("<Shift-F>", lambda e: self.viewport.frame_selection())
        b("<space>", lambda e: self.viewport.toggle_ortho())
        b("<KeyPress-z>", lambda e: self._cycle_shading())
        b("<KP_1>", lambda e: self.viewport.set_view("front"))
        b("<KP_3>", lambda e: self.viewport.set_view("right"))
        b("<KP_7>", lambda e: self.viewport.set_view("top"))
        b("<KP_5>", lambda e: self.viewport.set_view("persp"))
        b("<KeyPress-x>", lambda e: self.cmd_delete())

    # ---------------------------------------------------------- 状态更新
    def _update_status(self):
        st = self.scene.stats()
        sel = len(self.scene.selection)
        txt = "%d 对象 · %d 面 · %d 顶点 · 选中 %d · 灯光 %d" % (
            st["objects"], st["tris"], st["verts"], sel, st["lights"])
        self.status_left.config(text=txt)
        name = os.path.basename(self.current_path) if self.current_path else "未命名场景"
        star = "*" if self._dirty else ""
        self.title("3DEditor — %s%s" % (name, star))

    def _on_vp_stats(self, ms, fps):
        self.status_right.config(text="%.1f ms/帧 · %s" % (
            ms, "正交" if self.viewport.ortho else "透视"))

    def _on_history(self):
        self._dirty = True
        self._update_status()

    # ---------------------------------------------------------- 回调：视口
    def on_selection_changed(self, from_outliner=False):
        if not from_outliner:
            self.outliner.refresh()
        self.properties.refresh()
        self.viewport.request_render()
        self._update_status()

    def on_scene_changed(self, light=False):
        self._dirty = True
        self.viewport.request_render()
        if light:
            self.properties.sync_transform()
        else:
            self.outliner.refresh()
            self.properties.refresh()
        self._update_status()

    # ---------------------------------------------------------- 工具切换
    def _set_tool(self, tool):
        self.viewport.set_tool(tool)
        for t, btn in self._tool_btns.items():
            if t == tool:
                btn.config(bg=ACCENT, fg="#ffffff")
            else:
                btn.config(bg="#2c313d", fg=FG)

    def _toggle_space(self):
        self.viewport.space = "local" if self.viewport.space == "global" else "global"
        self.space_btn.config(text="局部坐标" if self.viewport.space == "local"
                              else "全局坐标")
        self.viewport.request_render(quick=True)

    def _toggle_snap(self):
        self.viewport.snap = not self.viewport.snap
        self.snap_btn.config(text=("吸附 0.5" if self.viewport.snap else "吸附 关"),
                             fg=ACCENT if self.viewport.snap else FG)

    def _set_shading(self, mode):
        self.viewport.set_shading(mode)
        label = {"solid": "实体", "wire": "线框", "solid_wire": "实体+线框"}[mode]
        self.shade_btn.config(text=label)

    def _cycle_shading(self):
        order = ["solid", "solid_wire", "wire"]
        cur = self.viewport.shading
        nxt = order[(order.index(cur) + 1) % len(order)]
        self._set_shading(nxt)

    def _toggle_grid(self):
        self.viewport.show_grid = not self.viewport.show_grid
        self.viewport.request_render()

    def _toggle_shadow(self):
        self.viewport.show_shadow = not self.viewport.show_shadow
        self.viewport.request_render()

    # ---------------------------------------------------------- 编辑命令
    def cmd_add(self, kind):
        scene = self.scene
        cam = self.camera
        # 放在相机前方 6 米、地面之上
        fwd = cam.forward()
        pos = cam.eye() + fwd * 7.5
        pos = Vec3(pos.x, max(0.9, pos.y * 0.35 + 0.9), pos.z)

        if kind.startswith("optic_"):
            okind = kind[len("optic_"):]
            kw = {"center": (pos.x, pos.y, pos.z)}
            if okind == "observer":
                kw = {"eye": (pos.x, pos.y, pos.z),
                      "target": (0.0, 0.8, 0.0)}
            obj = create_optic(okind, **kw)
        elif kind.startswith("light_"):
            lt = {"light_point": "point", "light_dir": "directional",
                  "light_spot": "spot"}[kind]
            obj = create_light({"point": "点光", "directional": "方向光",
                                "spot": "聚光"}[lt], lt)
            obj.position = Vec3(3.8, 6.2, 3.2)
        elif kind == "camera":
            obj = create_camera()
            obj.position = pos + Vec3(0.0, 2.2, 0.0)
        elif kind == "empty":
            obj = create_empty()
            obj.position = pos
            obj.position.y = 1.4
        else:
            obj = create_primitive(kind)
            obj.position = pos

        obj.name = self._unique_name(obj.name.split(" ")[0])
        self.history.record(AddCmd([obj.to_dict()]))
        self.scene.select(obj.uid)
        self.on_selection_changed()
        self.status_left.config(text="已添加 %s" % obj.name)
        return obj

    def _unique_name(self, base):
        existing = {o.name for o in self.scene.objects.values()}
        i = 1
        while True:
            cand = "%s %d" % (base, i)
            if cand not in existing:
                return cand
            i += 1

    def cmd_delete(self):
        objs = self.scene.selected_objects()
        if not objs:
            return
        dicts = []
        for o in objs:
            # 顶层对象才需要完整子树；子对象单独处理
            dicts.extend(collect_subtree_dicts(self.scene, o))
        # 去重（子对象可能被重复收集）
        seen = set()
        uniq = []
        for d in dicts:
            if d["uid"] in seen:
                continue
            seen.add(d["uid"])
            uniq.append(d)
        self.history.record(RemoveCmd(uniq))
        self.scene.clear_selection()
        self.on_selection_changed()
        self.status_left.config(text="已删除 %d 个对象" % len(objs))

    def cmd_duplicate(self):
        objs = self.scene.selected_objects()
        if not objs:
            return
        new_dicts = []
        new_uids = []
        for o in objs:
            dup = self.scene.duplicate(o)
            if dup is None:
                continue
            for d in collect_subtree_dicts(self.scene, dup):
                new_dicts.append(d)
            new_uids.append(dup.uid)
            self.scene.remove(dup)
        if not new_dicts:
            return
        self.history.record(AddCmd(new_dicts))
        self.scene.selection = new_uids
        self.scene.active_uid = new_uids[0] if new_uids else None
        self.on_selection_changed()

    def cmd_select_all(self):
        self.scene.select_all()
        self.on_selection_changed()

    def cmd_deselect(self):
        self.scene.clear_selection()
        self.on_selection_changed()

    def cmd_toggle_visible(self):
        objs = self.scene.selected_objects()
        if not objs:
            return
        target = not objs[0].visible
        cmd = PropCmd([o.uid for o in objs], "visible", not target, target, "显示/隐藏")
        self.history.record(cmd, execute=False)
        cmd.do(self.scene)
        self.outliner.refresh()
        self.viewport.request_render()

    def cmd_unparent(self):
        objs = [o for o in self.scene.selected_objects() if o.parent is not None]
        for o in objs:
            self.scene.set_parent(o, None, keep_world=True)
        self.on_scene_changed()

    def cmd_undo(self):
        if self.history.undo():
            self.on_scene_changed()
            self.status_left.config(text="撤销")
        else:
            self.status_left.config(text="没有可撤销的操作")

    def cmd_redo(self):
        if self.history.redo():
            self.on_scene_changed()
            self.status_left.config(text="重做")
        else:
            self.status_left.config(text="没有可重做的操作")

    # ---------------------------------------------------------- 文件
    def cmd_new(self):
        if not self._confirm_discard():
            return
        before = self.scene.to_dict()
        after = default_optics_scene().to_dict()
        self.history.record(SceneSwapCmd(before, after), execute=False)
        SceneSwapCmd(before, after).do(self.scene)
        self.history.clear()
        self.current_path = None
        self._dirty = False
        self.on_scene_changed()
        self.viewport.frame_all()

    def _confirm_discard(self):
        if not self._dirty:
            return True
        return messagebox.askyesno("未保存", "当前场景有未保存修改，确定放弃？")

    def cmd_open(self):
        if not self._confirm_discard():
            return
        path = filedialog.askopenfilename(
            title="打开场景", filetypes=[("3DEditor 场景", "*" + FILE_EXT),
                                       ("JSON", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            new_scene = Scene.from_dict(data)
        except Exception as ex:
            messagebox.showerror("打开失败", str(ex))
            return
        # 替换当前场景内容
        for uid in list(self.scene.objects.keys()):
            self.scene.remove(self.scene.get(uid))
        self.scene.objects = new_scene.objects
        self.scene.roots = new_scene.roots
        self.scene.name = new_scene.name
        self.scene.selection = []
        self.scene.active_uid = None
        self.scene.update_transforms()
        self.scene.invalidate_lights()
        self.history.clear()
        self.current_path = path
        self._dirty = False
        self.on_scene_changed()
        self.viewport.frame_all()
        self.status_left.config(text="已打开 %s" % os.path.basename(path))

    def cmd_save(self):
        if not self.current_path:
            return self.cmd_save_as()
        return self._write(self.current_path)

    def cmd_save_as(self):
        path = filedialog.asksaveasfilename(
            title="保存场景", defaultextension=FILE_EXT,
            filetypes=[("3DEditor 场景", "*" + FILE_EXT)])
        if not path:
            return False
        return self._write(path)

    def _write(self, path):
        try:
            data = self.scene.to_dict()
            cam = self.camera
            data["camera"] = cam.to_dict()
            data["viewport"] = {"ortho": self.viewport.ortho,
                                "shading": self.viewport.shading,
                                "grid": self.viewport.show_grid,
                                "shadow": self.viewport.show_shadow}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except Exception as ex:
            messagebox.showerror("保存失败", str(ex))
            return False
        self.current_path = path
        self._dirty = False
        self._update_status()
        self.status_left.config(text="已保存 %s" % os.path.basename(path))
        return True

    # ---------------------------------------------------------- 光学场景 TOML
    def _scene_to_optics(self):
        """把场景里带 meta.optic 的对象转成光学场景 dict。"""
        from core.math3d import mat4_mul_point
        sc = optics_format.default_scene()
        sc["meta"]["title"] = self.scene.name
        sc["observer"] = []
        sc["sphere"] = []
        sc["prism"] = []
        sc["grin"] = []
        sc["blackhole"] = []
        for o in self.scene.all_objects():
            optic = o.meta.get("optic")
            if not optic:
                continue
            wp = o.world_position()
            center = [float(wp.x), float(wp.y), float(wp.z)]
            if optic == "observer":
                fwd = o.forward()
                sc["observer"].append({
                    "name": o.name,
                    "eye": center,
                    "target": [center[0]+fwd.x, center[1]+fwd.y, center[2]+fwd.z],
                    "up": [0.0, 1.0, 0.0],
                    "fov": float(o.meta.get("fov", 48.0)),
                    "roll": float(o.meta.get("roll", 0.0)),
                })
            elif optic == "sphere":
                r = float(o.prim_params.get("radius", 1.0)) * max(
                    abs(o.scale.x), abs(o.scale.y), abs(o.scale.z))
                sc["sphere"].append({"name": o.name, "center": center,
                                     "radius": r,
                                     "ior": float(o.meta.get("ior", 1.52))})
            elif optic == "prism":
                pts = []
                for v in o.mesh.verts:
                    h = mat4_mul_point(o.world, v)
                    pts.append([float(h[0]), float(h[1]), float(h[2])])
                faces = [list(f.indices()) for f in o.mesh.faces]
                sides, surfs = optics_format.faces_to_topology(pts, faces)
                sc["prism"].append({"name": o.name, "ior": float(o.meta.get("ior", 1.52)),
                                    "points": pts, "sides": sides, "surfaces": surfs})
            elif optic == "grin":
                sc["grin"].append({
                    "name": o.name, "center": center,
                    "radius": float(o.meta.get("radius", 2.0)),
                    "length": float(o.meta.get("length", 5.0)),
                    "n0": float(o.meta.get("n0", 1.55)),
                    "g": float(o.meta.get("g", 0.28)),
                })
            elif optic == "blackhole":
                sc["blackhole"].append({
                    "name": o.name, "center": center,
                    "mass": float(o.meta.get("mass", 0.55)),
                })
        return sc

    def cmd_export_optics(self):
        path = filedialog.asksaveasfilename(
            title="导出光学场景 (TOML)", defaultextension=".toml",
            filetypes=[("Optical Scene TOML", "*.toml")],
            initialfile="optics_%s.toml" % time.strftime("%H%M%S"))
        if not path:
            return
        try:
            sc = self._scene_to_optics()
            errs = optics_format.validate(sc)
            if errs:
                messagebox.showerror("导出失败", "; ".join(errs))
                return
            optics_format.save(sc, path)
            n = sum(len(sc[k]) for k in optics_format.COLLECTIONS)
            self.status_left.config(text="已导出光学场景: %s (%d 器材)" %
                                    (os.path.basename(path), n))
        except Exception as exc:
            messagebox.showerror("导出失败", repr(exc))

    def cmd_import_optics(self):
        path = filedialog.askopenfilename(
            title="导入光学场景 (TOML)",
            filetypes=[("Optical Scene TOML", "*.toml"), ("全部", "*.*")])
        if not path:
            return
        try:
            sc = optics_format.load(path)
        except Exception as exc:
            messagebox.showerror("导入失败", repr(exc))
            return
        errs = optics_format.validate(sc)
        if errs:
            messagebox.showerror("场景格式错误", "; ".join(errs))
            return

        # 清空当前，按 TOML 重建器材
        for uid in list(self.scene.objects.keys()):
            self.scene.remove(self.scene.get(uid))
        self.scene.name = sc["meta"].get("title", "光学场景")
        for ob in sc.get("observer", []):
            o = create_optic("observer", ob.get("name", "观测点"),
                             eye=ob.get("eye", (0, 0, -9)),
                             target=ob.get("target", (0, 0, 0)),
                             fov=ob.get("fov", 48.0), roll=ob.get("roll", 0.0))
            self.scene.add(o)
        for sp in sc.get("sphere", []):
            self.scene.add(create_optic(
                "sphere", sp.get("name", "球镜"),
                center=sp.get("center", (0, 0, 0)),
                radius=sp.get("radius", 1.0), ior=sp.get("ior", 1.52)))
        for pr in sc.get("prism", []):
            faces = optics_format.topology_to_faces(pr.get("sides", []),
                                                    pr.get("surfaces", []))
            o = SceneObject(pr.get("name", "棱镜"), "mesh")
            from core.mesh import Mesh
            m = Mesh("prism")
            for v in pr.get("points", []):
                m.add_vert(v)
            for f in faces:
                if len(f) == 3:
                    m.add_face(f[0], f[1], f[2])
            m.build()
            o.mesh = m
            o.primitive = "prism"
            o.meta = {"optic": "prism", "ior": float(pr.get("ior", 1.52))}
            o.material = Material((0.80, 0.86, 0.92), 0.0, 0.15, opacity=0.55)
            self.scene.add(o)
        for g in sc.get("grin", []):
            self.scene.add(create_optic(
                "grin", g.get("name", "变折射率柱"), center=g.get("center", (0, 0, 1.5)),
                radius=g.get("radius", 2.0), length=g.get("length", 5.0),
                n0=g.get("n0", 1.55), g=g.get("g", 0.28)))
        for b in sc.get("blackhole", []):
            self.scene.add(create_optic(
                "blackhole", b.get("name", "黑洞"),
                center=b.get("center", (0, 0, 0)), mass=b.get("mass", 0.55)))
        self.scene.clear_selection()
        self.scene.update_transforms()
        self.history.clear()
        self.current_path = path
        self._dirty = False
        self.on_scene_changed()
        self.viewport.frame_all()
        self.status_left.config(text="已导入光学场景: %s" % os.path.basename(path))

    def cmd_import_obj(self):
        path = filedialog.askopenfilename(
            title="导入 OBJ", filetypes=[("Wavefront OBJ", "*.obj")])
        if not path:
            return
        try:
            mesh = import_obj(path)
        except Exception as ex:
            messagebox.showerror("导入失败", str(ex))
            return
        if not mesh.verts:
            messagebox.showwarning("导入", "文件里没有顶点数据")
            return
        # 归一化尺寸到 2 米并落到地面
        box = mesh.aabb()
        ext = max(box.extent(), 1e-6)
        scale = 2.2 / ext
        c = box.center()
        mesh = mesh.transformed(
            lambda v: Vec3((v.x - c.x) * scale, (v.y - c.y) * scale + box.extent() * scale * 0.5,
                           (v.z - c.z) * scale))
        obj = SceneObject(os.path.basename(path).rsplit(".", 1)[0], "mesh", mesh)
        obj.material = Material((0.74, 0.76, 0.80), 0.05, 0.45)
        obj.position = Vec3(0.0, 0.0, 0.0)
        self.history.record(AddCmd([obj.to_dict()]))
        self.scene.select(obj.uid)
        self.on_selection_changed()
        self.status_left.config(text="已导入 %s（%d 面）" % (obj.name, mesh.tri_count()))

    def cmd_export_obj(self):
        objs = self.scene.mesh_objects()
        if not objs:
            messagebox.showinfo("导出", "场景里没有网格对象")
            return
        path = filedialog.asksaveasfilename(
            title="导出 OBJ", defaultextension=".obj",
            filetypes=[("Wavefront OBJ", "*.obj")])
        if not path:
            return
        items = [{"mesh": o.mesh, "matrix": o.world, "name": o.name} for o in objs]
        v, f = export_obj(items, path)
        self.status_left.config(text="已导出 OBJ：%d 顶点 / %d 面" % (v, f))

    def cmd_export_stl(self):
        objs = self.scene.mesh_objects()
        if not objs:
            messagebox.showinfo("导出", "场景里没有网格对象")
            return
        path = filedialog.asksaveasfilename(
            title="导出 STL", defaultextension=".stl",
            filetypes=[("STL 二进制", "*.stl")])
        if not path:
            return
        items = [{"mesh": o.mesh, "matrix": o.world} for o in objs]
        n = export_stl(items, path)
        self.status_left.config(text="已导出 STL：%d 三角面" % n)

    # ---------------------------------------------------------- 渲染图片
    def cmd_render_image(self):
        res = self.render_res.get() if hasattr(self, "render_res") else "960 x 720"
        try:
            w, h = [int(t.strip()) for t in res.lower().split("x")]
        except ValueError:
            w, h = 960, 720
        path = filedialog.asksaveasfilename(
            title="保存渲染图", defaultextension=".png",
            filetypes=[("PNG 图片", "*.png")])
        if not path:
            return
        snapshot = Scene.from_dict(self.scene.to_dict())
        cam = self.camera.copy()
        cam.ortho = self.viewport.ortho
        opts = {"grid": False}
        self.status_left.config(text="渲染中 %dx%d …" % (w, h))
        self.update_idletasks()

        def work():
            t0 = time.time()
            try:
                fb = render_raster(snapshot, cam, w, h, opts)
                save_png(path, fb.rgb, w, h)
                dt = time.time() - t0
                self.after(0, lambda: self._render_done(path, w, h, dt, None))
            except Exception as ex:
                err = str(ex)
                self.after(0, lambda: self._render_done(path, w, h, 0.0, err))

        threading.Thread(target=work, daemon=True).start()

    def _render_done(self, path, w, h, dt, err):
        if err:
            self.status_left.config(text="渲染失败：%s" % err)
            messagebox.showerror("渲染失败", err)
            return
        self.status_left.config(text="已渲染 %dx%d，用时 %.1fs → %s" % (
            w, h, dt, os.path.basename(path)))

    # ---------------------------------------------------------- 帮助
    def cmd_help(self):
        txt = """鼠标
  左键点击      选择对象
  左键拖动      gizmo 轴向变换 / 空白处框选
  中键拖动      环绕旋转
  右键拖动      平移视图
  滚轮          缩放
  Shift + 左键  加选

键盘
  Q / W / E / R     选择 / 移动 / 旋转 / 缩放
  Alt+W/E/R         别名（同移动/旋转/缩放）
  空格              正交 / 透视切换
  F / Shift+F       聚焦全体 / 聚焦选中
  Z                 循环着色模式
  Delete / X        删除选中
  Ctrl+D            复制
  Ctrl+A            全选
  Ctrl+Z / Ctrl+Y   撤销 / 重做
  Ctrl+S / Ctrl+O   保存 / 打开
  F12               渲染图片
  小键盘 1/3/7/5    前 / 右 / 顶 / 透视视图"""
        messagebox.showinfo("快捷键", txt)

    def cmd_about(self):
        messagebox.showinfo("关于",
                            "3DEditor\n\n纯 Python 标准库 + tkinter 实现，"
                            "无 numpy / OpenGL / PIL。\n"
                            "双后端渲染：Canvas 画家算法（交互） + "
                            "z-buffer 光栅化（成品）。\n\n"
                            "数学 / 网格 / 场景 / 渲染 / 历史 五层解耦。")

    def cmd_quit(self):
        if self._confirm_discard():
            self.destroy()

    # ---------------------------------------------------------- 启动
    def _first_render(self):
        self._set_tool("move")
        self.viewport.frame_all()
        self.viewport.request_render()
        self._update_status()


def _enable_dpi_awareness():
    """
    声明 DPI 感知。不做这一步，Windows 会把整个窗口当位图拉伸，
    高 DPI 下界面发虚、视口按逻辑像素渲染再被放大，构图全部错位。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # 1 = SYSTEM_DPI_AWARE，对 Tk 最稳；per-monitor 会让字体尺寸跳变
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main():
    _enable_dpi_awareness()
    app = EditorApp()
    app.mainloop()


if __name__ == "__main__":
    main()
