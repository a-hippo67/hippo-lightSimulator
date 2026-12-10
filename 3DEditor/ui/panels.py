"""
panels.py — 大纲树与属性面板。

属性改动一律经 History 记录，保证 Ctrl+Z 能退。
数值输入框支持回车提交、上下键步进、失焦提交。
"""

import math
import tkinter as tk
from tkinter import ttk, colorchooser

from core.math3d import Vec3, Quat, rad, deg

PANEL_BG = "#232630"
FG = "#d6dae2"
FG_DIM = "#8f96a3"
ACCENT = "#4f8ef7"


def fmt_num(v):
    if abs(v) < 1e-9:
        return "0"
    if abs(v - round(v)) < 1e-6:
        return "%d" % round(v)
    return ("%.4f" % v).rstrip("0").rstrip(".")


class NumberField(ttk.Frame):
    """标签 + 输入框。commit 回调接收 float。"""

    def __init__(self, master, label, value=0.0, step=0.25, width=8,
                 on_commit=None, suffix=""):
        ttk.Frame.__init__(self, master)
        self.step = step
        self.on_commit = on_commit
        self.suffix = suffix
        self._lock = False
        self.var = tk.StringVar(value=fmt_num(value))
        if label:
            ttk.Label(self, text=label, width=3).pack(side="left")
        self.entry = ttk.Entry(self, textvariable=self.var, width=width,
                               justify="right")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self._commit)
        self.entry.bind("<FocusOut>", self._commit)
        self.entry.bind("<Up>", lambda e: self._nudge(1))
        self.entry.bind("<Down>", lambda e: self._nudge(-1))
        self.entry.bind("<Escape>", lambda e: self.entry.selection_clear())

    def _nudge(self, sign):
        try:
            v = float(self.var.get())
        except ValueError:
            return "break"
        self.var.set(fmt_num(v + sign * self.step))
        self._commit(None)
        return "break"

    def _commit(self, _e):
        if self._lock:
            return
        try:
            v = float(self.var.get())
        except ValueError:
            return
        if self.on_commit:
            self.on_commit(v)

    def set_value(self, v):
        self._lock = True
        self.var.set(fmt_num(v))
        self._lock = False

    def set_step(self, step):
        self.step = step


class SliderRow(ttk.Frame):
    """滑块 + 标题 + 当前值。"""

    def __init__(self, master, label, value, lo, hi, on_change, res=0.01):
        ttk.Frame.__init__(self, master)
        self.on_change = on_change
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text=label).pack(side="left")
        self.val_lbl = ttk.Label(top, text=fmt_num(value), foreground=FG_DIM)
        self.val_lbl.pack(side="right")
        self.var = tk.DoubleVar(value=value)
        self.scale = ttk.Scale(self, from_=lo, to=hi, orient="horizontal",
                               variable=self.var, command=self._changed,
                               style="Panel.Horizontal.TScale")
        self.scale.pack(fill="x", pady=(1, 3))

    def _changed(self, v=None):
        try:
            val = float(v) if v is not None else self.var.get()
        except (TypeError, ValueError):
            return
        self.val_lbl.config(text=fmt_num(val))
        if self.on_change:
            self.on_change(val)

    def set_value(self, v):
        self.var.set(v)
        self.val_lbl.config(text=fmt_num(v))


class OutlinerPanel(ttk.Frame):
    """对象层级树。支持重命名、显示可见性、拖拽改父级。"""

    def __init__(self, master, app):
        ttk.Frame.__init__(self, master, padding=(0, 0, 0, 0))
        self.app = app
        self._building = False
        sc = max(1.0, float(getattr(app, "scale", 1.0)))

        head = ttk.Frame(self)
        head.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(head, text="大纲", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.count_lbl = ttk.Label(head, text="", foreground=FG_DIM)
        self.count_lbl.pack(side="right")

        style = ttk.Style()
        sc = getattr(app, "scale", 1.0)
        style.configure("Treeview", rowheight=int(20 * sc),
                        font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 8))

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, show="tree", selectmode="extended")
        # 不挂滚动条：Windows 下 tk/ttk 的 Scrollbar 走系统原生样式，
        # 深色主题里会露出浅色槽，像一条白线划在面板边缘。改用滚轮。
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<MouseWheel>",
                       lambda e: self.tree.yview_scroll(
                           -1 if e.delta > 0 else 1, "units"))

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-3>", self._on_right)
        self._editing = None

        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="重命名", command=self._rename_selected)
        self.menu.add_command(label="复制", command=lambda: self.app.cmd_duplicate())
        self.menu.add_command(label="删除", command=lambda: self.app.cmd_delete())
        self.menu.add_separator()
        self.menu.add_command(label="显示/隐藏",
                              command=lambda: self.app.cmd_toggle_visible())
        self.menu.add_command(label="解除父级",
                              command=lambda: self.app.cmd_unparent())

    def refresh(self):
        self._building = True
        tree = self.tree
        tree.delete(*tree.get_children())
        scene = self.app.scene
        stats = scene.stats()
        self.count_lbl.config(text="%d 项 · %d 面" % (stats["objects"], stats["tris"]))

        def add_node(obj, parent):
            icon = {"light": "◈", "camera": "▣", "empty": "◇"}.get(obj.kind, "")
            label = ("%s %s" % (icon, obj.name)).strip()
            if not obj.visible:
                label = "(%s)" % label
            iid = tree.insert(parent, "end", iid=obj.uid, text=label,
                              open=True)
            for ch in obj.children:
                add_node(ch, iid)

        for r in scene.roots:
            add_node(r, "")

        for uid in scene.selection:
            if tree.exists(uid):
                tree.selection_add(uid)
        self._building = False

    def _on_select(self, _e=None):
        if self._building:
            return
        sel = list(self.tree.selection())
        scene = self.app.scene
        scene.selection = [u for u in sel if scene.get(u) is not None]
        scene.active_uid = scene.selection[0] if scene.selection else None
        self.app.on_selection_changed(from_outliner=True)

    def _on_double(self, e):
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        self._begin_rename(iid)

    def _begin_rename(self, iid):
        obj = self.app.scene.get(iid)
        if obj is None:
            return
        bbox = self.tree.bbox(iid)
        if not bbox:
            return
        x, y, w, h = bbox
        ent = tk.Entry(self.tree, font=("Segoe UI", 9))
        ent.insert(0, obj.name)
        ent.select_range(0, "end")
        ent.place(x=x, y=y, width=max(80, w), height=h)
        ent.focus_set()

        def done(_e=None):
            new = ent.get().strip()
            ent.destroy()
            if new and new != obj.name:
                from core.history import RenameCmd
                self.app.history.record(RenameCmd(obj.uid, obj.name, new))
                self.app.on_scene_changed()
                self.refresh()
        ent.bind("<Return>", done)
        ent.bind("<FocusOut>", done)
        ent.bind("<Escape>", lambda e: ent.destroy())

    def _on_right(self, e):
        iid = self.tree.identify_row(e.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            self.menu.tk_popup(e.x_root, e.y_root)

    def _rename_selected(self):
        sel = self.tree.selection()
        if sel:
            self._begin_rename(sel[0])


class PropertiesPanel(ttk.Frame):
    """选中对象的变换 / 材质 / 灯光参数。"""

    def __init__(self, master, app):
        ttk.Frame.__init__(self, master)
        self.app = app
        self._widgets = {}
        self._suppress = False
        self._build_empty()

    # ---------------------------------------------------------- 布局
    def _clear(self):
        for w in self.winfo_children():
            w.destroy()
        self._widgets = {}

    def _build_empty(self):
        self._clear()
        ttk.Label(self, text="未选择对象", foreground=FG_DIM).pack(pady=24)

    def refresh(self):
        self._suppress = True
        obj = self.app.scene.active()
        if obj is None:
            self._build_empty()
            self._suppress = False
            return
        self._clear()

        # 名称
        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text="名称").pack(side="left")
        self.name_var = tk.StringVar(value=obj.name)
        ent = ttk.Entry(top, textvariable=self.name_var)
        ent.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ent.bind("<Return>", lambda e: self._commit_name())
        ent.bind("<FocusOut>", lambda e: self._commit_name())
        self._widgets["name"] = ent

        ttk.Separator(self).pack(fill="x", padx=8, pady=4)

        self._build_transform(obj)
        if obj.kind == "light":
            self._build_light(obj)
        elif obj.kind == "camera":
            self._build_camera(obj)
        else:
            self._build_material(obj)
            self._build_meshinfo(obj)
        self._build_optics(obj)

        self._suppress = False

    def _section(self, title):
        ttk.Label(self, text=title, font=("Segoe UI", 8, "bold"),
                  foreground=FG_DIM).pack(anchor="w", padx=8, pady=(8, 2))

    def _build_transform(self, obj):
        self._section("变换")
        box = ttk.Frame(self)
        box.pack(fill="x", padx=8)
        for c in (1, 2, 3):
            box.columnconfigure(c, weight=1, uniform="axis")

        e = obj.euler_deg()
        rows = [
            ("位置", "position", (obj.position.x, obj.position.y, obj.position.z), 0.25),
            ("旋转", "rotation", e, 5.0),
            ("缩放", "scale", (obj.scale.x, obj.scale.y, obj.scale.z), 0.1),
        ]
        for r, (label, key, vals, step) in enumerate(rows):
            ttk.Label(box, text=label, width=4).grid(row=r, column=0,
                                                    sticky="w", pady=1)
            for i in range(3):
                f = NumberField(box, "XYZ"[i], vals[i], step, width=5,
                                on_commit=lambda v, k=key, idx=i:
                                self._set_transform(k, idx, v))
                f.grid(row=r, column=i + 1, sticky="ew", padx=1, pady=1)
                self._widgets["%s_%d" % (key, i)] = f

    def _set_transform(self, key, idx, value):
        if self._suppress:
            return
        objs = self.app.scene.selected_objects()
        if not objs:
            return
        h = self.app.history
        h.begin_transform(objs, "修改变换")
        for o in objs:
            if key == "position":
                p = o.position.copy()
                setattr(p, "xyz"[idx], value)
                o.position = p
            elif key == "rotation":
                e = list(o.euler_deg())
                e[idx] = value
                o.rotation = Quat.from_euler(rad(e[0]), rad(e[1]), rad(e[2]))
            elif key == "scale":
                s = o.scale.copy()
                setattr(s, "xyz"[idx], max(0.001, value))
                o.scale = s
        self.app.scene.update_transforms()
        h.commit_transform()
        self.app.on_scene_changed(light=True)

    def _build_material(self, obj):
        self._section("材质")
        box = ttk.Frame(self)
        box.pack(fill="x", padx=8)
        mat = obj.material

        # 颜色
        crow = ttk.Frame(box)
        crow.pack(fill="x", pady=2)
        ttk.Label(crow, text="颜色").pack(side="left")
        self.swatch = tk.Canvas(crow, width=46, height=18, highlightthickness=1,
                                highlightbackground="#3a3f4a")
        self.swatch.pack(side="right")
        c = mat.base_color
        self._paint_swatch(c)
        self.swatch.bind("<Button-1>", lambda e: self._pick_color())

        prow = ttk.Frame(box)
        prow.pack(fill="x", pady=(4, 4))
        ttk.Label(prow, text="预设").pack(side="left")
        presets = ttk.Combobox(prow, values=sorted(self.app.material_presets.keys()),
                               state="readonly", width=9)
        presets.pack(side="right", fill="x", expand=True, padx=(6, 0))
        presets.set("选择…")
        presets.bind("<<ComboboxSelected>>", lambda e: self._apply_preset(presets.get()))

        for label, key, lo, hi in (("金属度", "metallic", 0.0, 1.0),
                                   ("粗糙度", "roughness", 0.0, 1.0),
                                   ("自发光", "emissive", 0.0, 1.0),
                                   ("不透明", "opacity", 0.0, 1.0)):
            s = SliderRow(box, label, getattr(mat, key), lo, hi,
                          lambda v, k=key: self._set_material(k, v))
            s.pack(fill="x", pady=1)
            self._widgets["mat_" + key] = s

        self.wire_var = tk.BooleanVar(value=mat.wireframe)
        cb = ttk.Checkbutton(box, text="线框显示", variable=self.wire_var,
                             command=lambda: self._set_material("wireframe",
                                                                self.wire_var.get()))
        cb.pack(anchor="w", pady=(4, 0))

    def _paint_swatch(self, c):
        r, g, b = [int(max(0, min(1, v)) * 255) for v in c]
        self.swatch.delete("all")
        self.swatch.create_rectangle(0, 0, 60, 24, fill="#%02x%02x%02x" % (r, g, b),
                                     outline="")

    def _pick_color(self):
        obj = self.app.scene.active()
        if obj is None:
            return
        c = obj.material.base_color
        init = "#%02x%02x%02x" % tuple(int(max(0, min(1, v)) * 255) for v in c)
        res = colorchooser.askcolor(color=init, title="选择材质颜色")
        if not res or not res[0]:
            return
        rgb = tuple(v / 255.0 for v in res[0])
        self._set_material("base_color", rgb)
        self._paint_swatch(rgb)

    def _apply_preset(self, name):
        preset = self.app.material_presets.get(name)
        if not preset:
            return
        self._set_material("base_color", preset)
        self._paint_swatch(preset)

    def _set_material(self, key, value):
        if self._suppress:
            return
        objs = [o for o in self.app.scene.selected_objects() if o.mesh is not None]
        if not objs:
            return
        from core.history import MaterialCmd, Composite
        cmds = []
        for o in objs:
            before = o.material.to_dict()
            setattr(o.material, key, value)
            after = o.material.to_dict()
            cmds.append(MaterialCmd(o.uid, before, after))
        # 滑块的连续变化不逐帧入栈，只在提交时记录一次
        if self.app.history.in_tx:
            for cm in cmds:
                self.app.history.record(cm, execute=False)
        else:
            self.app.history.record(cmds[0] if len(cmds) == 1 else Composite("修改材质", cmds),
                                    execute=False)
        self.app.on_scene_changed(light=True)

    def _build_light(self, obj):
        self._section("灯光")
        box = ttk.Frame(self)
        box.pack(fill="x", padx=8)
        meta = obj.meta
        trow = ttk.Frame(box)
        trow.pack(fill="x", pady=2)
        ttk.Label(trow, text="类型").pack(side="left")
        self.light_type = tk.StringVar(value=meta.get("light_type", "point"))
        cb = ttk.Combobox(trow, textvariable=self.light_type, state="readonly",
                          values=["point", "directional", "spot"], width=11)
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", lambda e: self._set_meta("light_type",
                                                                 self.light_type.get()))

        s = SliderRow(box, "强度", meta.get("intensity", 1.0), 0.0, 4.0,
                      lambda v: self._set_meta("intensity", v))
        s.pack(fill="x", pady=1)
        s = SliderRow(box, "范围", meta.get("range", 18.0), 1.0, 60.0,
                      lambda v: self._set_meta("range", v))
        s.pack(fill="x", pady=1)
        s = SliderRow(box, "锥角", meta.get("cone_deg", 45.0), 5.0, 175.0,
                      lambda v: self._set_meta("cone_deg", v))
        s.pack(fill="x", pady=1)

        crow = ttk.Frame(box)
        crow.pack(fill="x", pady=2)
        ttk.Label(crow, text="颜色").pack(side="left")
        self.light_swatch = tk.Canvas(crow, width=46, height=18,
                                      highlightthickness=1,
                                      highlightbackground="#3a3f4a")
        self.light_swatch.pack(side="right")
        col = meta.get("color", [1, 1, 1])
        r, g, b = [int(max(0, min(1, v)) * 255) for v in col]
        self.light_swatch.create_rectangle(0, 0, 60, 24,
                                           fill="#%02x%02x%02x" % (r, g, b),
                                           outline="")
        self.light_swatch.bind("<Button-1>", lambda e: self._pick_light_color())

    def _pick_light_color(self):
        obj = self.app.scene.active()
        if obj is None:
            return
        col = obj.meta.get("color", [1, 1, 1])
        init = "#%02x%02x%02x" % tuple(int(max(0, min(1, v)) * 255) for v in col)
        res = colorchooser.askcolor(color=init, title="灯光颜色")
        if not res or not res[0]:
            return
        rgb = [v / 255.0 for v in res[0]]
        self._set_meta("color", rgb)
        self.light_swatch.delete("all")
        self.light_swatch.create_rectangle(0, 0, 60, 24,
                                           fill="#%02x%02x%02x" % res[0],
                                           outline="")

    def _set_meta(self, key, value):
        if self._suppress:
            return
        obj = self.app.scene.active()
        if obj is None:
            return
        from core.history import PropCmd
        before = obj.meta.get(key)
        cmd = PropCmd([obj.uid], "meta." + key, before, value, "修改灯光")
        self.app.history.record(cmd, execute=False)
        cmd.do(self.app.scene)
        self.app.on_scene_changed(light=True)

    def _build_camera(self, obj):
        self._section("相机")
        box = ttk.Frame(self)
        box.pack(fill="x", padx=8)
        s = SliderRow(box, "视场角", obj.meta.get("fov_deg", 45.0), 12.0, 110.0,
                      lambda v: self._set_meta("fov_deg", v))
        s.pack(fill="x", pady=1)
        ttk.Label(box, text="双击大纲可重命名；位置/旋转在上方调整。",
                  foreground=FG_DIM, wraplength=220).pack(anchor="w", pady=(6, 0))

    def _build_meshinfo(self, obj):
        if obj.mesh is None:
            return
        self._section("几何")
        info = "面 %d · 顶点 %d" % (obj.mesh.tri_count(), obj.mesh.vertex_count())
        if obj.primitive:
            info += " · 图元 %s" % obj.primitive
        ttk.Label(self, text=info, foreground=FG_DIM).pack(anchor="w", padx=8)

    OPTIC_TYPES = [
        ("none", "非光学物体"),
        ("sphere", "球镜 (sphere)"),
        ("prism", "棱镜 (prism)"),
        ("grin", "变折射率 (grin)"),
        ("blackhole", "黑洞 (blackhole)"),
        ("observer", "观测点 (observer)"),
    ]

    def _build_optics(self, obj):
        """光学器材语义：决定导出到 TOML 时的 section 与参数。"""
        self._section("光学器材")
        box = ttk.Frame(self)
        box.pack(fill="x", padx=8)
        cur = obj.meta.get("optic", "none")
        labels = [t[1] for t in self.OPTIC_TYPES]
        keys = [t[0] for t in self.OPTIC_TYPES]
        var = tk.StringVar(value=labels[keys.index(cur)] if cur in keys else labels[0])
        combo = ttk.Combobox(box, values=labels, state="readonly", width=18)
        combo.set(var.get())
        combo.pack(fill="x", pady=(0, 4))
        combo.bind("<<ComboboxSelected>>",
                   lambda e: self._set_meta("optic", keys[combo.current()]))

        def num(label, key, default, step, lo=0.0):
            f = NumberField(box, label, obj.meta.get(key, default), step,
                            width=7, on_commit=lambda v, k=key: self._set_meta(k, v))
            f.pack(fill="x", pady=1)
            return f

        if cur == "sphere" or cur == "prism":
            num("n", "ior", 1.52, 0.01)
        elif cur == "grin":
            num("n0", "n0", 1.55, 0.01)
            num("g", "g", 0.28, 0.01)
            num("半径", "radius", 2.0, 0.1)
            num("长度", "length", 5.0, 0.1)
        elif cur == "blackhole":
            num("质量", "mass", 0.55, 0.01)
        elif cur == "observer":
            num("FOV", "fov", 48.0, 1.0)
            num("roll", "roll", 0.0, 1.0)
        ttk.Label(box, text="导出 TOML 时按此类型写入。",
                  foreground=FG_DIM, wraplength=220).pack(anchor="w", pady=(4, 0))

    def _commit_name(self):
        if self._suppress:
            return
        obj = self.app.scene.active()
        if obj is None:
            return
        new = self.name_var.get().strip()
        if new and new != obj.name:
            from core.history import RenameCmd
            self.app.history.record(RenameCmd(obj.uid, obj.name, new))
            self.app.on_scene_changed()

    def sync_transform(self):
        """拖动 gizmo 时刷新数值，不重建控件。"""
        obj = self.app.scene.active()
        if obj is None:
            return
        self._suppress = True
        e = obj.euler_deg()
        for i in range(3):
            f = self._widgets.get("position_%d" % i)
            if f:
                f.set_value(obj.position[i])
            f = self._widgets.get("rotation_%d" % i)
            if f:
                f.set_value(e[i])
            f = self._widgets.get("scale_%d" % i)
            if f:
                f.set_value(obj.scale[i])
        self._suppress = False
