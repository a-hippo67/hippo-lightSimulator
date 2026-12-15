"""
app.py - 全栈物理光子模拟器 GUI（tkinter，仅标准库）

运行: "C:/Users/29328/AppData/Local/Programs/Python/Python314/python.exe" app.py

交互:
  左键        拾取像素 -> 显示该方向射线的追迹颜色/角度（第三视角同步画单条光线）
  中键拖动    环绕旋转视角
  右键拖动    平移视角
  滚轮        缩放视场
  编辑模式    拖动器材改变 xy 位置，可增删
"""
import os
import json
import math
import time
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from math_engine import (v_add, v_sub, v_scale, v_norm, v_cross, v_len,
                         v_dot, rotate_axis)
from render_engine import render, photo_data, save_png, pick_pixel

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import optics_format

CANVAS_W, CANVAS_H = 800, 600
RESOLUTIONS = [
    ("120 x 90 (快速)", 120, 90),
    ("200 x 150 (标准)", 200, 150),
    ("320 x 240 (精细)", 320, 240),
    ("400 x 300 (极精细)", 400, 300),
]
SCENE_LABELS = [
    ("几何光学", "geo"),
    ("几何光学 — 变折射率", "grin"),
    ("广义相对论", "gr"),
    ("波动光学", "wave"),
]
KIND = {"geo": "geometry", "grin": "grin", "gr": "gr", "wave": "wave"}
DEFAULT_CAM = {"geo": (0.0, 0.0, -9.0), "grin": (0.0, 0.0, -10.0),
               "gr": (0.0, 0.0, -16.0), "wave": (0.0, 0.0, -9.0)}


def _default_objects(key):
    if key == "geo":
        return [
            {"type": "ball", "center": [1.5, 0.55, 2.6], "radius": 1.6, "ior": 1.5, "animate": True},
            {"type": "ball", "center": [-2.9, -1.35, 4.2], "radius": 1.05, "ior": 1.5, "animate": True},
            {"type": "prism", "verts": [[-4.6, -2.4], [-2.75, 2.5], [-5.4, 2.4]], "ior": 1.5, "animate": True},
        ]
    if key == "grin":
        return [{"type": "grin", "center": [0.0, 0.0, 1.5], "radius": 2.0,
                 "n0": 1.55, "g": 0.28, "length": 5.0}]
    if key == "gr":
        return [{"type": "blackhole", "center": [0.0, 0.0, 0.0], "mass": 0.55}]
    return []


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("全栈物理光子模拟器  |  几何光学 + 变折射率 + 广义相对论 + 波动光学")
        self.root.geometry("1160x760")
        self.root.minsize(1000, 680)
        self.msgq = queue.Queue()
        self.running = False
        self.stop_flag = False
        self.photo = None
        self.last_buf = None
        self.last_size = None
        self.view_rect = None          # (ox, oy, dw, dh, w, h) 图像在画布中的位置
        self.elapsed = 0.0
        self.cam = {"eye": DEFAULT_CAM["geo"], "target": (0.0, 0.0, 0.0)}
        self.scene_objects = _default_objects("geo")
        self.anim_t = 0.0
        self.auto = False
        self.edit_mode = False
        self.pick = None
        self.screen_scale = 1.0
        self.view_zoom = 1.0             # 显示缩放：只变换已渲染图像，不重新光追
        self.interacting = False
        self.fast_mode = False           # 交互中：低分辨率快渲，松手后全分辨率
        self._cache_sig = None           # 相同参数缓存，避免重复光追
        self._cur_fast = False
        self._pending_after = None
        self._drag = None
        self.edit_idx = None
        self._build_style()
        self._build_ui()
        self.root.after(300, self.start_render)
        self.root.after(60, self._poll)

    # ---------- style ----------
    def _build_style(self):
        s = ttk.Style()
        s.theme_use("clam")
        bg, panel, fg, acc = "#0d1119", "#151b26", "#d6e2f0", "#4da3ff"
        s.configure("TFrame", background=panel)
        s.configure("TLabel", background=panel, foreground=fg)
        s.configure("TLabelframe", background=panel, foreground=acc)
        s.configure("TLabelframe.Label", background=panel, foreground=acc)
        s.configure("TRadiobutton", background=panel, foreground=fg)
        s.configure("TCheckbutton", background=panel, foreground=fg)
        s.configure("TButton", background="#233049", foreground=fg, borderwidth=1)
        s.map("TButton", background=[("active", "#32436a"), ("disabled", "#1a2130")])
        s.configure("TCombobox", fieldbackground="#0f1622", background="#233049", foreground=fg)
        s.configure("TScale", background=panel, troughcolor="#0a0f18")
        s.configure("Horizontal.TProgressbar", background=acc, troughcolor="#0a0f18")
        self.bg, self.fg, self.acc = bg, fg, acc

    # ---------- UI ----------
    def _build_ui(self):
        root = self.root
        root.configure(bg=self.bg)
        head = tk.Frame(root, bg=self.bg, height=52)
        head.pack(fill="x", padx=14, pady=(8, 2))
        tk.Label(head, text="全栈物理光子模拟器", bg=self.bg, fg=self.acc,
                 font=("Consolas", 17, "bold")).pack(side="left")
        tk.Label(head, text="  数学引擎 → 物理引擎 → 渲染引擎", bg=self.bg,
                 fg="#7c8da6", font=("Consolas", 10)).pack(side="left", pady=(7, 0))

        main = tk.Frame(root, bg=self.bg)
        main.pack(fill="both", expand=True, padx=14, pady=4)
        left = ttk.Frame(main, width=284)
        left.pack(side="left", fill="y", padx=(0, 10))
        left.pack_propagate(False)
        right = tk.Frame(main, bg="#080b12", bd=1, relief="solid")
        right.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(right, width=CANVAS_W, height=CANVAS_H,
                                bg="#080b12", highlightthickness=0)
        self.canvas.pack(padx=6, pady=6)
        self.img_item = self.canvas.create_image(CANVAS_W//2, CANVAS_H//2, anchor="center")

        # 场景
        sc = ttk.Labelframe(left, text=" 物理引擎 ", padding=8)
        sc.pack(fill="x", pady=(0, 6))
        self.var_scene = tk.StringVar(value="geo")
        for text, key in SCENE_LABELS:
            ttk.Radiobutton(sc, text=text, value=key, variable=self.var_scene,
                            command=self._switch_page).pack(anchor="w", pady=1)

        # 参数页
        self.params = ttk.Frame(left)
        self.params.pack(fill="x", pady=(0, 6))
        self.params.grid_rowconfigure(0, weight=1)
        self.params.grid_columnconfigure(0, weight=1)
        self.pages = {}
        for key in ("geo", "grin", "gr", "wave"):
            p = ttk.Frame(self.params, padding=6)
            p.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = p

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

        self._scale(self.pages["geo"], "折射率 n", self.var_ior, 1.0, 2.4, 0.01)
        self._scale(self.pages["geo"], "色散强度 B", self.var_disp, 0.0, 0.08, 0.005)
        self._scale(self.pages["geo"], "视场角 (deg)", self.var_fov, 20, 80, 1)
        self._scale(self.pages["geo"], "相机倾角 (deg)", self.var_roll, -90, 90, 1)
        self._scale(self.pages["gr"], "黑洞质量 M", self.var_mass, 0.05, 1.5, 0.01)
        self._scale(self.pages["gr"], "视场角 (deg)", self.var_fov, 20, 80, 1)
        self._scale(self.pages["gr"], "相机倾角 (deg)", self.var_roll, -90, 90, 1)
        self._scale(self.pages["grin"], "中心折射率 n0", self.var_grin_n0, 1.1, 2.2, 0.01)
        self._scale(self.pages["grin"], "梯度常数 g", self.var_grin_g, 0.1, 0.85, 0.01)
        self._scale(self.pages["grin"], "视场角 (deg)", self.var_fov, 20, 80, 1)
        self._scale(self.pages["grin"], "相机倾角 (deg)", self.var_roll, -90, 90, 1)
        w = self.pages["wave"]
        self._combo(w, "衍射类型", self.var_wave_mode, ["fraunhofer", "fresnel", "filter4f"])
        self._combo(w, "孔径形状", self.var_aperture,
                    ["circle", "ring", "slit", "double_slit", "grating", "square", "letter_a"])
        self._combo(w, "频域滤波", self.var_filter, ["low", "high", "band", "none"])
        self._scale(w, "截止频率", self.var_cutoff, 0.02, 0.5, 0.01)

        # 输出
        out = ttk.Labelframe(left, text=" 渲染 ", padding=8)
        out.pack(fill="x", pady=(0, 6))
        self.var_view = tk.StringVar(value="main")
        vv = ttk.Frame(out)
        vv.pack(fill="x")
        ttk.Radiobutton(vv, text="主视角", value="main", variable=self.var_view,
                        command=self._view_changed).pack(side="left")
        ttk.Radiobutton(vv, text="第三视角", value="trace", variable=self.var_view,
                        command=self._view_changed).pack(side="left", padx=(8, 0))
        self.var_res = tk.StringVar(value=RESOLUTIONS[1][0])
        row = ttk.Frame(out)
        row.pack(fill="x", pady=(4, 2))
        ttk.Combobox(row, textvariable=self.var_res, state="readonly", width=14,
                     values=[r[0] for r in RESOLUTIONS]).pack(side="left")
        ttk.Checkbutton(row, text="自动", variable=self.var_auto,
                        command=self._toggle_auto).pack(side="left", padx=(10, 0))
        self.progress = ttk.Progressbar(out, mode="determinate", value=0)
        self.progress.pack(fill="x", pady=(4, 0))

        # 编辑
        ed = ttk.Labelframe(left, text=" 编辑 / 文件 ", padding=8)
        ed.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(ed, text="编辑模式（拖动器材）", variable=self.var_edit,
                        command=self._toggle_edit).pack(anchor="w")
        r2 = ttk.Frame(ed)
        r2.pack(fill="x", pady=4)
        ttk.Button(r2, text="物体…", command=self._open_editor).pack(side="left")
        ttk.Button(r2, text="导出", command=self.export_design).pack(side="left", padx=4)
        ttk.Button(r2, text="导入", command=self.import_design).pack(side="left")
        r3 = ttk.Frame(ed)
        r3.pack(fill="x")
        ttk.Button(r3, text="保存 PNG", command=self.save_png).pack(side="left")
        ttk.Button(r3, text="-", width=3, command=lambda: self._screen_scale(-0.25)).pack(side="left", padx=(8, 0))
        ttk.Button(r3, text="+", width=3, command=lambda: self._screen_scale(0.25)).pack(side="left")
        ttk.Button(r3, text="说明", command=self.show_help).pack(side="left", padx=(8, 0))

        self.status = tk.Label(root, text="就绪｜左键拾取 中键旋转 右键平移 滚轮缩放",
                               bg=self.bg, fg="#7c8da6", font=("Consolas", 10), anchor="w")
        self.status.pack(fill="x", padx=16, pady=(0, 6))

        self.canvas.bind("<Button-1>", self._on_left_press)
        self.canvas.bind("<B1-Motion>", self._on_left_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_release)
        self.canvas.bind("<ButtonRelease-2>", self._on_mid_release)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_release)
        self.canvas.bind("<Button-2>", self._on_mid_press)
        self.canvas.bind("<B2-Motion>", self._on_mid_motion)
        self.canvas.bind("<Button-3>", self._on_right_press)
        self.canvas.bind("<B3-Motion>", self._on_right_motion)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._on_wheel(e, 1))
        self.canvas.bind("<Button-5>", lambda e: self._on_wheel(e, -1))
        self._switch_page()

    def _scale(self, parent, label, var, lo, hi, step):
        ttk.Label(parent, text=label).pack(anchor="w", pady=(3, 0))
        ttk.Scale(parent, from_=lo, to=hi, value=var.get(), variable=var,
                  orient="horizontal", command=lambda v: None).pack(fill="x")

    def _combo(self, parent, label, var, values):
        ttk.Label(parent, text=label).pack(anchor="w", pady=(3, 0))
        ttk.Combobox(parent, textvariable=var, state="readonly",
                     values=values).pack(fill="x")

    def _switch_page(self):
        key = self.var_scene.get()
        self.pages[key].tkraise()
        self.cam = {"eye": DEFAULT_CAM[key], "target": (0.0, 0.0, 0.0)}
        self.scene_objects = [dict(o) for o in _default_objects(key)]
        self.pick = None
        self.anim_t = 0.0
        self.edit_idx = None
        self.request_render()

    def _view_changed(self):
        self.request_render()

    # ---------- params ----------
    def _params(self):
        p = {
            "ior": self.var_ior.get(),
            "dispersion": self.var_disp.get(),
            "fov": self.var_fov.get(),
            "roll_deg": self.var_roll.get(),
            "mass": self.var_mass.get(),
            "grin_n0": self.var_grin_n0.get(),
            "grin_g": self.var_grin_g.get(),
            "view_mode": self.var_view.get(),
            "aperture": self.var_aperture.get(),
            "wave_mode": self.var_wave_mode.get(),
            "filter": self.var_filter.get(),
            "cutoff": self.var_cutoff.get(),
            "camera": {"eye": list(self.cam["eye"]), "target": list(self.cam["target"])},
            "anim_t": self.anim_t,
            "pick": self.pick,
            "screen_scale": self.screen_scale,
        }
        if self.scene_objects:
            p["scene_objects"] = self.scene_objects
        return p

    # ---------- render ----------
    def request_render(self, delay=140):
        if self._pending_after:
            self.root.after_cancel(self._pending_after)
        self._pending_after = self.root.after(delay, self.start_render)

    def start_render(self, auto=False):
        self._pending_after = None
        if self.running:
            return
        key = self.var_scene.get()
        fast = auto or self.fast_mode
        if fast:
            w, h = 120, 90           # 交互/动画：低分辨率，先出画面
        else:
            w, h = next((r[1], r[2]) for r in RESOLUTIONS if r[0] == self.var_res.get())
        self.running = True
        self.stop_flag = False
        self._cur_fast = fast
        self.btn = None
        self.progress["value"] = 0
        params = self._params()
        if not auto:
            self.status.config(text="渲染中: %s / %s  %dx%d" %
                               (key, "第三视角" if params["view_mode"] == "trace" else "主视角", w, h))
        threading.Thread(target=self._worker, args=(key, w, h, params, auto), daemon=True).start()

    def _worker(self, key, w, h, params, auto):
        t0 = time.perf_counter()
        try:
            buf = render(KIND[key], w, h, params,
                         progress=lambda y, total, b: self.msgq.put(("prog", y, total)),
                         cancelled=lambda: self.stop_flag)
            if buf is None:
                self.msgq.put(("cancelled",))
            else:
                self.msgq.put(("done", bytes(buf), w, h, time.perf_counter()-t0, auto))
        except Exception as exc:
            self.msgq.put(("error", repr(exc)))

    def _poll(self):
        while True:
            try:
                msg = self.msgq.get_nowait()
            except queue.Empty:
                break
            tag = msg[0]
            if tag == "prog":
                _, y, total = msg
                self.progress["value"] = 100.0*y/total
            elif tag == "done":
                _, buf, w, h, sec, auto = msg
                self._show(buf, w, h)
                self.last_buf, self.last_size = buf, (w, h)
                self.elapsed = sec
                self.progress["value"] = 100
                self.running = False
                if not auto:
                    self.status.config(text="完成: %dx%d  耗时 %.2fs  像素 %d" % (w, h, sec, w*h))
            elif tag == "cancelled":
                self.running = False
                self.status.config(text="已停止")
            elif tag == "error":
                self.running = False
                self.status.config(text="错误: " + msg[1])
                messagebox.showerror("渲染失败", msg[1])
        self.root.after(50, self._poll)

    def _show(self, buf, w, h):
        img = tk.PhotoImage(data=photo_data(buf, w, h))
        base = min(CANVAS_W/float(w), CANVAS_H/float(h))
        # 显示缩放叠加在适配缩放上；放大用整数 zoom，缩小用 subsample
        k = base * self.view_zoom
        if k >= 1.0:
            z = max(1, int(round(k)))
            if z > 1:
                img = img.zoom(z, z)
        else:
            s = max(2, int(round(1.0/k)))
            img = img.subsample(s, s)
        self.photo = img
        self.canvas.itemconfig(self.img_item, image=img, anchor="center")
        self.canvas.coords(self.img_item, CANVAS_W//2, CANVAS_H//2)
        iw, ih = img.width(), img.height()
        self.view_rect = (CANVAS_W//2-iw//2, CANVAS_H//2-ih//2, iw, ih, w, h)

    def _reshow(self):
        """仅重绘现有缓冲（缩放用），零光追。"""
        if self.last_buf is not None:
            self._show(self.last_buf, *self.last_size)

    # ---------- auto mode ----------
    def _toggle_auto(self):
        self.auto = self.var_auto.get()
        if self.auto:
            self._tick_auto()

    def _tick_auto(self):
        if not self.auto:
            return
        self.anim_t += 0.09
        if not self.running and not self.interacting:
            self.start_render(auto=True)
        self.root.after(90, self._tick_auto)

    # ---------- mouse ----------
    def _img_coords(self, x, y):
        r = self.view_rect
        if not r:
            return None
        ox, oy, dw, dh, w, h = r
        if not (ox <= x < ox+dw and oy <= y < oy+dh):
            return None
        return (x-ox)*w/dw, (y-oy)*h/dh, w, h

    def _on_left_press(self, e):
        self._drag = (e.x, e.y, False)
        if self.edit_mode:
            self._pick_object(e.x, e.y)

    def _on_left_motion(self, e):
        if not self.edit_mode or not self._drag:
            return
        if abs(e.x-self._drag[0])+abs(e.y-self._drag[1]) > 2:
            self._drag = (self._drag[0], self._drag[1], True)
            self._drag_object(e.x, e.y)

    def _on_left_release(self, e):
        if self.edit_mode:
            if self._drag and not self._drag[2]:
                self._pick_object(e.x, e.y)
            self._drag = None
            self.request_render()
            return
        self._drag = None
        self._pick_pixel(e.x, e.y)

    def _on_mid_press(self, e):
        self._drag = (e.x, e.y, False)
        self.interacting = True
        self.fast_mode = True
        return "break"

    def _on_mid_motion(self, e):
        if not self._drag:
            return
        dx, dy = e.x-self._drag[0], e.y-self._drag[1]
        self._drag = (e.x, e.y, True)
        eye, tgt = self.cam["eye"], self.cam["target"]
        f = v_norm(v_sub(tgt, eye))
        r = v_norm(v_cross((0.0, 1.0, 0.0), f))
        u = v_cross(f, r)
        rel = v_sub(eye, tgt)
        rel = rotate_axis(rel, u, -dx*0.008)
        rel = rotate_axis(rel, r, dy*0.008)
        self.cam["eye"] = v_add(tgt, rel)
        self.request_render(220)

    def _on_right_press(self, e):
        self._drag = (e.x, e.y, False)
        self.interacting = True
        self.fast_mode = True
        return "break"

    def _on_right_motion(self, e):
        if not self._drag:
            return
        dx, dy = e.x-self._drag[0], e.y-self._drag[1]
        self._drag = (e.x, e.y, True)
        eye, tgt = self.cam["eye"], self.cam["target"]
        f = v_norm(v_sub(tgt, eye))
        r = v_norm(v_cross((0.0, 1.0, 0.0), f))
        u = v_cross(f, r)
        k = 0.0012*v_len(v_sub(tgt, eye))
        d = v_add(v_scale(r, -dx*k), v_scale(u, dy*k))
        self.cam["eye"] = v_add(eye, d)
        self.cam["target"] = v_add(tgt, d)
        self.request_render(220)

    def _on_mid_release(self, e):
        self._drag = None
        self.interacting = False
        self.fast_mode = False
        self.request_render(60)

    def _on_right_release(self, e):
        self._drag = None
        self.interacting = False
        self.fast_mode = False
        self.request_render(60)

    def _on_wheel(self, e, direction=None):
        if direction is None:
            direction = 1 if e.delta > 0 else -1
        # 显示缩放：直接对现有图像 zoom/subsample，不触发重新光追
        self.view_zoom = max(0.25, min(8.0, self.view_zoom * (1.15 if direction > 0 else 1/1.15)))
        self._reshow()
        self.status.config(text="显示缩放 %.2fx（滚轮，不重新渲染）" % self.view_zoom)

    # ---------- pick ----------
    def _pick_pixel(self, x, y):
        c = self._img_coords(x, y)
        if not c:
            return
        u, v, w, h = c
        self.pick = pick_pixel(KIND[self.var_scene.get()], u, v, w, h,
                               self._params(), self.last_buf)
        p = self.pick
        self.status.config(text="像素(%d,%d)  yaw=%.1f°  pitch=%.1f°  RGB=(%d,%d,%d)" %
                           (p["pixel"][0], p["pixel"][1], p["yaw_deg"], p["pitch_deg"],
                            p["color"][0], p["color"][1], p["color"][2]))
        if self.var_view.get() == "trace":
            self.request_render(30)

    def _screen_scale(self, d):
        self.screen_scale = max(0.4, min(2.6, self.screen_scale+d))
        if self.var_view.get() == "trace":
            self.request_render(60)

    # ---------- edit ----------
    def _toggle_edit(self):
        self.edit_mode = self.var_edit.get()
        if self.edit_mode and self.var_view.get() != "trace":
            self.var_view.set("trace")
            self.request_render(60)
        self.status.config(text="编辑模式：拖动器材改变位置" if self.edit_mode else "浏览模式")

    def _project_point(self, p):
        """第三视角的简化投影，用于命中测试（与 render_engine 的相机一致）。"""
        eye3, tgt3 = (11.0, 8.0, -14.0), (0.0, 0.0, 1.0)
        f = v_norm(v_sub(tgt3, eye3))
        r = v_norm(v_cross((0.0, 1.0, 0.0), f))
        u = v_cross(f, r)
        vv = v_sub(p, eye3)
        cz = v_dot(vv, f)
        if cz <= 0.05:
            return None
        focal = (CANVAS_H*0.5)/math.tan(math.radians(16.0))
        return (CANVAS_W*0.5 + v_dot(vv, r)/cz*focal,
                CANVAS_H*0.5 - v_dot(vv, u)/cz*focal)

    def _pick_object(self, x, y):
        best, bd = None, 42.0
        for i, o in enumerate(self.scene_objects):
            c = o.get("center")
            if not c:
                continue
            sp = self._project_point(tuple(c))
            if not sp:
                continue
            d = math.hypot(sp[0]-x, sp[1]-y)
            if d < bd:
                best, bd = i, d
        self.edit_idx = best
        if best is not None:
            o = self.scene_objects[best]
            self._drag_obj_base = list(o.get("center", [0.0, 0.0, 0.0]))
            self.status.config(text="选中: %s" % o.get("type"))

    def _drag_object(self, x, y):
        if self.edit_idx is None or self.edit_idx >= len(self.scene_objects):
            return
        o = self.scene_objects[self.edit_idx]
        base = getattr(self, "_drag_obj_base", None)
        if not base or "center" not in o or not self._drag:
            return
        o["center"] = [base[0]+(x-self._drag[0])*0.035,
                       base[1]-(y-self._drag[1])*0.035,
                       base[2]]
        if hasattr(self, "_editor_refresh"):
            self._editor_refresh(self.edit_idx)

    def _open_editor(self):
        win = tk.Toplevel(self.root)
        win.title("器材编辑")
        win.configure(bg=self.bg)
        win.geometry("360x460")
        self._editor_win = win
        lb = tk.Listbox(win, bg="#0f1622", fg=self.fg, selectbackground="#2a4a78",
                        height=7, font=("Consolas", 9))
        lb.pack(fill="x", padx=10, pady=8)
        self._editor_lb = lb

        def refresh(keep=None):
            lb.delete(0, "end")
            for o in self.scene_objects:
                c = o.get("center", [0, 0, 0])
                lb.insert("end", "%-9s (%.1f, %.1f, %.1f)" %
                          (o.get("type"), c[0], c[1], c[2]))
            if keep is not None and keep < lb.size():
                lb.selection_set(keep)

        def add(kind):
            if kind == "ball":
                self.scene_objects.append({"type": "ball", "center": [0, 0, 3],
                                           "radius": 1.2, "ior": 1.5, "animate": True})
            elif kind == "grin":
                self.scene_objects.append({"type": "grin", "center": [0, 0, 1.5],
                                           "radius": 2.0, "n0": 1.55, "g": 0.28, "length": 5.0})
            elif kind == "blackhole":
                self.scene_objects.append({"type": "blackhole", "center": [0, 0, 0], "mass": 0.55})
            elif kind == "prism":
                self.scene_objects.append({"type": "prism", "verts": [[-1, -1], [1, 1], [-1, 1]], "ior": 1.5})
            refresh()
            self.request_render()

        def delete():
            sel = lb.curselection()
            if sel:
                del self.scene_objects[sel[0]]
                refresh()
                self.request_render()

        btns = tk.Frame(win, bg=self.bg)
        btns.pack(fill="x", padx=10)
        for t, k in (("+球", "ball"), ("+GRIN", "grin"), ("+黑洞", "blackhole"), ("+棱镜", "prism")):
            ttk.Button(btns, text=t, width=7, command=lambda k=k: add(k)).pack(side="left", padx=2)
        ttk.Button(win, text="删除选中", command=delete).pack(fill="x", padx=10, pady=6)

        self._edit_x = tk.DoubleVar(value=0.0)
        self._edit_y = tk.DoubleVar(value=0.0)
        self._edit_z = tk.DoubleVar(value=0.0)
        for label, var in (("X", self._edit_x), ("Y", self._edit_y), ("Z", self._edit_z)):
            f = tk.Frame(win, bg=self.bg)
            f.pack(fill="x", padx=10, pady=1)
            tk.Label(f, text=label, bg=self.bg, fg=self.fg, width=3).pack(side="left")
            ttk.Scale(f, from_=-8, to=8, value=var.get(), variable=var,
                      orient="horizontal", command=lambda v: self._apply_edit_pos()).pack(
                side="left", fill="x", expand=True)

        def on_select(evt=None):
            sel = lb.curselection()
            if not sel:
                return
            self.edit_idx = sel[0]
            c = self.scene_objects[sel[0]].get("center", [0, 0, 0])
            self._edit_x.set(c[0]); self._edit_y.set(c[1]); self._edit_z.set(c[2])
        lb.bind("<<ListboxSelect>>", on_select)
        self._editor_refresh = refresh
        refresh(0)

    def _apply_edit_pos(self):
        i = self.edit_idx
        if i is None or i >= len(self.scene_objects):
            return
        o = self.scene_objects[i]
        if "center" in o:
            o["center"] = [self._edit_x.get(), self._edit_y.get(), self._edit_z.get()]
            if hasattr(self, "_editor_refresh"):
                self._editor_refresh(i)
            self.request_render(200)

    # ---------- files ----------
    def _current_params(self):
        return {"ior": self.var_ior.get(), "dispersion": self.var_disp.get(),
                "fov": self.var_fov.get(), "roll_deg": self.var_roll.get(),
                "mass": self.var_mass.get(), "grin_n0": self.var_grin_n0.get(),
                "grin_g": self.var_grin_g.get(), "aperture": self.var_aperture.get(),
                "wave_mode": self.var_wave_mode.get(), "filter": self.var_filter.get(),
                "cutoff": self.var_cutoff.get()}

    def export_design(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".toml",
            filetypes=[("Optical Scene (TOML)", "*.toml"),
                       ("Legacy Design (JSON)", "*.lsim"), ("JSON", "*.json")],
            initialfile="design_%s.toml" % time.strftime("%H%M%S"))
        if not path:
            return
        try:
            if path.lower().endswith(".toml"):
                params = self._current_params()
                params["camera"] = {"eye": list(self.cam["eye"]),
                                    "target": list(self.cam["target"])}
                params["scene_objects"] = self.scene_objects
                scene = optics_format.from_simulator_params(params)
                scene["meta"]["title"] = "lightSimulator %s" % self.var_scene.get()
                optics_format.save(scene, path)
            else:
                doc = {
                    "app": "lightSimulator", "version": 1,
                    "scene": self.var_scene.get(),
                    "camera": {"eye": list(self.cam["eye"]),
                               "target": list(self.cam["target"])},
                    "objects": self.scene_objects,
                    "view": self.var_view.get(),
                    "screen_scale": self.screen_scale,
                    "params": self._current_params(),
                }
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=2)
            self.status.config(text="已导出: " + path)
        except Exception as exc:
            messagebox.showerror("导出失败", repr(exc))

    def import_design(self):
        path = filedialog.askopenfilename(
            filetypes=[("Optical Scene (TOML)", "*.toml"),
                       ("Legacy Design (JSON)", "*.lsim"), ("JSON", "*.json"),
                       ("全部", "*.*")])
        if not path:
            return
        try:
            if path.lower().endswith(".toml"):
                p = optics_format.to_simulator_params(optics_format.load(path))
                has = set(o.get("type") for o in p.get("scene_objects", []))
                scene = ("grin" if "grin" in has else
                         "gr" if "blackhole" in has else "geo")
                self.var_scene.set(scene)
                self.pages[scene].tkraise()
                cam = p.get("camera", {})
                self.cam = {"eye": tuple(cam.get("eye", DEFAULT_CAM[scene])),
                            "target": tuple(cam.get("target", (0, 0, 0)))}
                self.scene_objects = p["scene_objects"]
                self.var_ior.set(1.52)
                self.var_disp.set(0.0)
                self.var_fov.set(p.get("fov", 48.0))
                self.var_roll.set(p.get("roll_deg", 0.0))
                if scene == "grin":
                    g = next((o for o in self.scene_objects
                              if o.get("type") == "grin"), {})
                    self.var_grin_n0.set(g.get("n0", 1.55))
                    self.var_grin_g.set(g.get("g", 0.28))
                elif scene == "gr":
                    b = next((o for o in self.scene_objects
                              if o.get("type") == "blackhole"), {})
                    self.var_mass.set(b.get("mass", 0.55))
                self.pick = None
                self.request_render(50)
                self.status.config(text="已导入场景: " + path)
                return
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            self.var_scene.set(doc.get("scene", "geo"))
            self.pages[self.var_scene.get()].tkraise()
            cam = doc.get("camera", {})
            self.cam = {"eye": tuple(cam.get("eye", DEFAULT_CAM[self.var_scene.get()])),
                        "target": tuple(cam.get("target", (0, 0, 0)))}
            self.scene_objects = doc.get("objects") or _default_objects(self.var_scene.get())
            self.var_view.set(doc.get("view", "main"))
            self.screen_scale = float(doc.get("screen_scale", 1.0))
            p = doc.get("params", {})
            self.var_ior.set(p.get("ior", 1.52))
            self.var_disp.set(p.get("dispersion", 0.0))
            self.var_fov.set(p.get("fov", 48.0))
            self.var_roll.set(p.get("roll", 0.0))
            self.var_mass.set(p.get("mass", 0.55))
            self.var_grin_n0.set(p.get("grin_n0", 1.55))
            self.var_grin_g.set(p.get("grin_g", 0.28))
            self.var_aperture.set(p.get("aperture", "double_slit"))
            self.var_wave_mode.set(p.get("wave_mode", "fraunhofer"))
            self.var_filter.set(p.get("filter", "low"))
            self.var_cutoff.set(p.get("cutoff", 0.15))
            self.pick = None
            self.request_render(50)
            self.status.config(text="已导入: " + path)
        except Exception as exc:
            messagebox.showerror("导入失败", repr(exc))

    def save_png(self):
        if self.last_buf is None:
            messagebox.showinfo("提示", "还没有渲染结果")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".png", filetypes=[("PNG 图片", "*.png")],
            initialfile="light_sim_%s.png" % time.strftime("%H%M%S"))
        if not path:
            return
        try:
            save_png(path, self.last_buf, *self.last_size)
            self.status.config(text="已保存: " + path)
        except Exception as exc:
            messagebox.showerror("保存失败", repr(exc))

    def show_help(self):
        text = (
            "三层解耦架构\n\n"
            "数学引擎 (math_engine.py)\n"
            "  向量运算、相机正交基、射线求交、FFT、RK4、\n"
            "  三维角计算（yaw/pitch/球坐标）、Rodrigues 轴角旋转、3x3 矩阵\n\n"
            "物理引擎 (physics_engine.py)\n"
            "  几何光学: 斯涅尔折射/反射/全反射/菲涅耳 + Cauchy 色散\n"
            "  变折射率: n(r)=n0(1-g^2 r^2/2)，RK4 光线方程步进\n"
            "  广义相对论: 横向加速度 + RK4 测地线，远场解析偏折\n"
            "  波动光学: FFT 衍射（Hann 窗）、4f 频域滤波\n\n"
            "渲染引擎 (render_engine.py)\n"
            "  主视角: 逐像素逆向光追\n"
            "  第三视角: 外部相机投影光线路径 + 单像素小屏幕\n\n"
            "交互: 左键拾取 / 中键旋转 / 右键平移 / 滚轮缩放\n"
            "自动模式: 低分辨率连续动画；静态模式: 交互结束才渲染\n"
            "全部仅用 Python 标准库 + tkinter，无 numpy / PIL / scipy。"
        )
        win = tk.Toplevel(self.root)
        win.title("说明")
        win.configure(bg=self.bg)
        win.resizable(False, False)
        tk.Label(win, text=text, bg=self.bg, fg=self.fg, justify="left",
                 font=("Consolas", 10), padx=16, pady=14).pack()
        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(0, 12))


def main():
    # 默认进入四模式工作台；--classic 保留旧版单窗口界面。
    if "--classic" in sys.argv:
        root = tk.Tk()
        App(root)
        root.mainloop()
        return
    from studio import StudioApp
    root = tk.Tk()
    StudioApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
