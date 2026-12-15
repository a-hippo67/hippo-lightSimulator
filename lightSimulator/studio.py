"""studio.py — 四模式光子光学工作台。

继承 app.App 的渲染 / 文件 / 拾取逻辑，替换布局与交互层：
  Viewer / Previewer / Editor / Split-screen
全局：可拖拽分栏、模块互换、双光线 A(点击) + B(悬浮)、动态同步。
"""
import os
import sys
import time
import tkinter as tk
from tkinter import ttk, messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from app import App, KIND, RESOLUTIONS, _default_objects, DEFAULT_CAM
from render_engine import photo_data, pick_pixel
from layout import build, LAYOUTS, DEFAULTS, MODE_LABELS, HAS_THIRD, HAS_EDITOR, HAS_FILES
from third_view import ThirdView

ED = os.path.join(HERE, "3DEditor")
sys.path.insert(0, ED)
from core.scene import default_optics_scene
from core.math3d import OrbitCamera, mat4_mul_point, rad
from core.history import History
from ui.viewport import Viewport

C_BG = "#12161d"
C_PANEL = "#1b2029"
C_TEXT = "#d7e0ec"
C_DIM = "#8291a8"
C_ACCENT = "#4fc3f7"


class EditorBridge:
    """给嵌入式 3D 视口提供 scene/camera/history/回调。"""

    def __init__(self, app):
        self.app = app
        self.scene = default_optics_scene()
        self.camera = OrbitCamera(target=(0.0, 1.0, 0.0), distance=13.5,
                                  yaw=rad(-34.0), pitch=rad(19.0), fov=rad(42.0))
        self.history = History(self.scene)
        self.scale = 1.0
        self._sig = None

    def on_scene_changed(self):
        self.app._sync_scene()

    def on_selection_changed(self):
        pass

    def on_viewport_stats(self, ms, fps):
        if hasattr(self.app, "vp_status"):
            self.app.vp_status.config(text="3D %.0f fps" % fps)

    def signature(self):
        parts = []
        for o in self.scene.all_objects():
            parts.append((o.uid, o.position.x, o.position.y, o.position.z,
                          o.rotation.x, o.rotation.y, o.rotation.z,
                          o.scale.x, o.scale.y, o.scale.z))
        return hash(tuple(parts))


class StudioApp(App):
    def __init__(self, root):
        self.mode = "viewer"
        self.modules = {}
        self.slots = []
        self.layout_root = None
        self.third = None
        self.bridge = None
        self.var_dynamic = tk.BooleanVar(value=True)
        # 基类把这些变量建在 _build_ui 里；本类覆盖了它，必须自己先建
        self.var_view = tk.StringVar(value="main")
        self.var_scene = tk.StringVar(value="geo")
        self.var_ior = tk.DoubleVar(value=1.52)
        self.var_disp = tk.DoubleVar(value=0.0)
        self.var_fov = tk.DoubleVar(value=48.0)
        self.var_roll = tk.DoubleVar(value=0.0)
        self.var_mass = tk.DoubleVar(value=0.55)
        self.var_grin_n0 = tk.DoubleVar(value=1.55)
        self.var_grin_g = tk.DoubleVar(value=0.28)
        self.var_aperture = tk.StringVar(value="double_slit")
        self.var_wave_mode = tk.StringVar(value="fraunhofer")
        self.var_filter = tk.StringVar(value="low")
        self.var_cutoff = tk.DoubleVar(value=0.15)
        self.var_auto = tk.BooleanVar(value=False)
        self.var_edit = tk.BooleanVar(value=False)
        self.var_res = tk.StringVar(value=RESOLUTIONS[1][0])
        self.pages = {}
        App.__init__(self, root)

    def _switch_page(self):
        self._sync_third()
        self.request_render(60)

    def _sync_third(self):
        """把当前场景喂给第三视角模块（它独立于主渲染循环）。"""
        if not self.third:
            return
        self.third.set_scene(KIND[self.var_scene.get()], self._params())

    # ------------------------------------------------------------ 覆盖 UI
    def _build_ui(self):
        self.root.configure(bg=C_BG)
        top = tk.Frame(self.root, bg="#191d25", height=44)
        top.pack(fill="x", side="top")
        top.pack_propagate(False)
        tk.Label(top, text="PHOTON STUDIO", bg="#191d25", fg=C_ACCENT,
                 font=("Consolas", 15, "bold")).pack(side="left", padx=14)
        self.mode_var = tk.StringVar(value="viewer")
        for label, key in MODE_LABELS:
            ttk.Radiobutton(top, text=label, value=key, variable=self.mode_var,
                            command=self._set_mode).pack(side="left", padx=3)
        ttk.Button(top, text="重置布局", command=self._reset_layout).pack(side="right", padx=8)
        ttk.Checkbutton(top, text="动态同步", variable=self.var_dynamic).pack(side="right")

        body = tk.Frame(self.root, bg=C_BG)
        body.pack(fill="both", expand=True)
        self.layout_body = body

        # ---- 模块实例（只创建一次，切换模式时重新挂载）
        self.modules["data"] = self._build_data()
        self.modules["main"] = self._build_main()
        self.modules["files"] = self._build_files()
        self.bridge = EditorBridge(self)
        self.modules["editor3d"] = self._build_editor()
        holder = tk.Frame(self.root, bg="#0a1020")
        self.modules["third"] = holder
        self.third = ThirdView(holder, self)

        status = tk.Frame(self.root, bg="#191d25", height=26)
        status.pack(fill="x", side="bottom")
        status.pack_propagate(False)
        self.status = tk.Label(status, text="就绪", bg="#191d25", fg=C_DIM,
                               anchor="w", font=("Consolas", 9))
        self.status.pack(side="left", padx=10)
        self.vp_status = tk.Label(status, text="", bg="#191d25", fg=C_DIM,
                                  font=("Consolas", 9))
        self.vp_status.pack(side="right", padx=10)

        self._set_mode()
        self._sync_third()
        self.root.after(150, self._tick_dynamic)

    # ------------------------------------------------------------ 模块工厂
    def _title(self, parent, text):
        tk.Label(parent, text=text, bg=C_PANEL, fg=C_ACCENT,
                 font=("Consolas", 10, "bold")).pack(anchor="w", padx=8, pady=(8, 2))

    def _build_data(self):
        f = tk.Frame(self.root, bg=C_PANEL)
        self._title(f, "SCENE")
        for text, key in [("几何光学", "geo"), ("变折射率", "grin"),
                          ("广义相对论", "gr"), ("波动光学", "wave")]:
            ttk.Radiobutton(f, text=text, value=key, variable=self.var_scene,
                            command=self._switch_page).pack(anchor="w", padx=10, pady=1)

        self._title(f, "PARAMETERS")
        self._scale(f, "折射率 n", self.var_ior, 1.0, 2.4, 0.01)
        self._scale(f, "视场角", self.var_fov, 20, 80, 1)
        self._scale(f, "倾角", self.var_roll, -90, 90, 1)
        self._scale(f, "黑洞质量", self.var_mass, 0.05, 1.5, 0.01)
        self._scale(f, "GRIN n0", self.var_grin_n0, 1.05, 2.0, 0.01)
        self._scale(f, "GRIN g", self.var_grin_g, 0.05, 0.8, 0.01)

        self._title(f, "OUTPUT")
        ttk.Label(f, text="分辨率", background=C_PANEL, foreground=C_DIM).pack(anchor="w", padx=10)
        ttk.Combobox(f, textvariable=self.var_res, values=[r[0] for r in RESOLUTIONS],
                     state="readonly", width=12).pack(anchor="w", padx=10)
        ttk.Checkbutton(f, text="自动动画", variable=self.var_auto,
                        command=self._toggle_auto).pack(anchor="w", padx=10, pady=4)
        ttk.Checkbutton(f, text="编辑模式", variable=self.var_edit,
                        command=self._toggle_edit).pack(anchor="w", padx=10)
        self.progress = ttk.Progressbar(f, orient="horizontal", mode="determinate")
        self.progress.pack(fill="x", padx=10, pady=8)
        return f

    def _build_main(self):
        f = tk.Frame(self.root, bg="#0a1020")
        self.canvas = tk.Canvas(f, bg="#0a1020", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.img_item = self.canvas.create_image(2, 2, anchor="nw")
        c = self.canvas
        c.bind("<ButtonPress-1>", self._on_left_press)
        c.bind("<B1-Motion>", self._on_left_motion)
        c.bind("<ButtonRelease-1>", self._on_left_release)
        c.bind("<ButtonPress-2>", self._on_mid_press)
        c.bind("<B2-Motion>", self._on_mid_motion)
        c.bind("<ButtonRelease-2>", self._on_mid_release)
        c.bind("<ButtonPress-3>", self._on_right_press)
        c.bind("<B3-Motion>", self._on_right_motion)
        c.bind("<ButtonRelease-3>", self._on_right_release)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Motion>", self._on_hover)
        c.bind("<Leave>", lambda e: self.third.set_ray_b(None) if self.third else None)
        c.bind("<Configure>", lambda e: self._reshow())
        return f

    def _build_files(self):
        f = tk.Frame(self.root, bg=C_PANEL)
        self._title(f, "FILE")
        for text, cmd in (("导出 TOML", self.export_design), ("导入场景", self.import_design),
                          ("保存 PNG", self.save_png), ("物体…", self._open_editor),
                          ("说明", self.show_help)):
            ttk.Button(f, text=text, command=cmd).pack(fill="x", padx=10, pady=2)
        row = ttk.Frame(f)
        row.pack(fill="x", padx=10, pady=4)
        ttk.Button(row, text="-", width=3,
                   command=lambda: self._screen_scale(-0.25)).pack(side="left")
        ttk.Button(row, text="+", width=3,
                   command=lambda: self._screen_scale(0.25)).pack(side="left", padx=4)
        return f

    def _build_editor(self):
        wrap = tk.Frame(self.root, bg="#1b1e24")
        bar = tk.Frame(wrap, bg="#20252e", height=26)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        vp = Viewport(wrap, self.bridge)
        vp.pack(fill="both", expand=True)
        for text, tool in (("选择", "select"), ("移动", "move"), ("旋转", "rotate"), ("缩放", "scale")):
            ttk.Button(bar, text=text, width=5,
                       command=lambda t=tool: self._set_tool(t)).pack(side="left", padx=2, pady=2)
        self.viewport = vp
        return wrap

    def _set_tool(self, tool):
        self.viewport.tool = tool

    # ------------------------------------------------------------ 布局
    def _set_mode(self):
        mode = self.mode_var.get()
        self.mode = mode
        if self.layout_root:
            self.layout_root.destroy()
        slots = []
        self.layout_root = build(LAYOUTS[mode], self.layout_body,
                                 list(self.modules.keys()), self._on_swap, slots)
        self.slots = slots
        names = DEFAULTS[mode]
        for i, slot in enumerate(slots):
            name = names[i] if i < len(names) else "data"
            slot.attach(name, self.modules[name])
            slot.set_hint("" if mode == "split" else "")
        self.root.update_idletasks()
        if self.third:
            self._sync_third()
        if self.viewport:
            self.viewport.request_render()

    def _reset_layout(self):
        self.bridge.camera.target = type(self.bridge.camera.target)(0.0, 1.0, 0.0)
        self.bridge.camera.distance = 13.5
        self.bridge.camera.yaw = rad(-34.0)
        self.bridge.camera.pitch = rad(19.0)
        for p in self._all_panes():
            p.set_ratio(0.5 if p.orient == "h" else 0.8)
        self._set_mode()

    def _all_panes(self, node=None):
        if node is None:
            from layout import SplitPane
            node = self.layout_root
            return [n for n in self._walk(node) if isinstance(n, SplitPane)]
        return []

    def _walk(self, node):
        yield node
        if hasattr(node, "a"):
            yield from self._walk(node.a)
            yield from self._walk(node.b)

    def _on_swap(self, slot, new_name):
        other = next((s for s in self.slots if s is not slot and s.module_name == new_name), None)
        if not other:
            return
        old = slot.module_name
        slot.attach(new_name, self.modules[new_name])
        other.attach(old, self.modules[old])
        self.root.update_idletasks()
        if self.third:
            self.third.redraw()
        if self.viewport:
            self.viewport.request_render()

    # ------------------------------------------------------------ 渲染/拾取
    def _params(self):
        p = App._params(self)
        p["view_mode"] = "main"       # 第三视角由独立模块画双光线
        return p

    def _show(self, buf, w, h):
        img = tk.PhotoImage(data=photo_data(buf, w, h))
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        scale = min(cw / float(w), ch / float(h)) * self.view_zoom
        if scale >= 1.0:
            k = max(1, int(round(scale)))
            if k > 1:
                img = img.zoom(k, k)
        else:
            k = max(2, int(round(1.0/scale)))
            img = img.subsample(k, k)
        self.photo = img
        self.canvas.itemconfig(self.img_item, image=img)
        iw, ih = img.width(), img.height()
        self.canvas.coords(self.img_item, (cw - iw) // 2, (ch - ih) // 2)
        self.view_rect = ((cw - iw) // 2, (ch - ih) // 2, iw, ih, w, h)

    def _img_coords(self, x, y):
        r = self.view_rect
        if not r:
            return None
        ox, oy, dw, dh, w, h = r
        if not (ox <= x < ox + dw and oy <= y < oy + dh):
            return None
        return (x - ox) * w / dw, (y - oy) * h / dh, w, h

    def _pick_pixel(self, x, y, hover=False):
        c = self._img_coords(x, y)
        if not c:
            return
        u, v, w, h = c
        pick = pick_pixel(KIND[self.var_scene.get()], u, v, w, h,
                          self._params(), self.last_buf)
        self.pick = pick
        self.status.config(text="像素(%d,%d)  yaw=%.1f°  pitch=%.1f°  RGB=(%d,%d,%d)" %
                           (pick["pixel"][0], pick["pixel"][1], pick["yaw_deg"],
                            pick["pitch_deg"], pick["color"][0], pick["color"][1],
                            pick["color"][2]))
        if not self.third:
            return
        if hover:
            self.third.set_ray_b(pick)
        else:
            self.third.set_ray_a(pick)

    def _on_hover(self, e):
        if self.edit_mode or self._drag:
            return
        self._pick_pixel(e.x, e.y, hover=True)

    # ------------------------------------------------------------ 3D 同步
    def _sync_scene(self):
        objs = []
        for o in self.bridge.scene.all_objects():
            meta = o.meta or {}
            kind = meta.get("optic")
            if not kind:
                continue
            c = o.world_position()
            center = [c.x, c.y, c.z]
            if kind == "sphere":
                r = float((o.prim_params or {}).get("radius", 1.0))
                scale = max(abs(o.scale.x), abs(o.scale.y), abs(o.scale.z))
                objs.append({"type": "ball", "center": center,
                             "radius": r * scale, "ior": meta.get("ior", 1.52)})
            elif kind == "prism":
                wm = o.world
                pts = [list(mat4_mul_point(wm, v)[:3]) for v in o.mesh.verts]
                faces = [[f.i0, f.i1, f.i2] for f in o.mesh.faces]
                objs.append({"type": "prism", "points": pts, "faces": faces,
                             "ior": meta.get("ior", 1.52)})
            elif kind == "grin":
                objs.append({"type": "grin", "center": center,
                             "n0": meta.get("n0", 1.55), "g": meta.get("g", 0.28),
                             "radius": meta.get("radius", 2.0),
                             "length": meta.get("length", 5.0)})
            elif kind == "blackhole":
                objs.append({"type": "blackhole", "center": center,
                             "mass": meta.get("mass", 0.55)})
            elif kind == "observer":
                self.cam["eye"] = tuple(center)
                self.cam["target"] = (center[0], center[1], center[2] + 3.0)
                self.var_fov.set(meta.get("fov", 48.0))
        if objs:
            self.scene_objects = objs
            self._sync_third()
            self.request_render(80)

    def _tick_dynamic(self):
        if self.var_dynamic.get() and self.bridge:
            sig = self.bridge.signature()
            if sig != self.bridge._sig:
                self.bridge._sig = sig
                self._sync_scene()
        self.root.after(140, self._tick_dynamic)


def main():
    root = tk.Tk()
    StudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
