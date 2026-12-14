"""third_view.py — 第三人称视角：同时显示确认光线 A 与悬浮光线 B。

A = 主视角上一次点击；B = 主视角当前悬浮。两者都来自 pick_pixel 的 path。
"""
import math
import tkinter as tk

from math_engine import v_sub, v_norm, v_cross, v_dot
from render_engine import _object_wire

BG = "#0a1020"
GRID = "#16243c"
COL_A = "#ffb347"
COL_B = "#5fe0ff"


class ThirdView(tk.Frame):
    def __init__(self, master, app, **kw):
        tk.Frame.__init__(self, master, bg=BG, **kw)
        self.app = app
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.redraw())

        self.kind = "geometry"
        self.params = {}
        self.ray_a = None
        self.ray_b = None
        self.screen_scale = 1.0

    # ------------------------------------------------------ 外部接口
    def set_scene(self, kind, params):
        self.kind = kind
        self.params = params or {}
        self.redraw()

    def set_ray_a(self, pick):
        """主视角点击：确认光线。"""
        self.ray_a = pick
        self.redraw()

    def set_ray_b(self, pick):
        """主视角悬浮：实时光线。None 表示鼠标离开。"""
        self.ray_b = pick
        self.redraw()

    def clear(self):
        self.ray_a = None
        self.ray_b = None
        self.redraw()

    # ------------------------------------------------------ 绘制
    def _basis(self):
        eye = (11.0, 8.0, -14.0)
        tgt = (0.0, 0.0, 1.0)
        f = v_norm(v_sub(tgt, eye))
        r = v_norm(v_cross((0.0, 1.0, 0.0), f))
        u = v_cross(f, r)
        return eye, f, r, u

    def redraw(self):
        c = self.canvas
        c.delete("all")
        w = max(1, c.winfo_width())
        h = max(1, c.winfo_height())
        eye, f, r, u = self._basis()
        focal = (h * 0.5) / math.tan(math.radians(16.0))

        def proj(p):
            vv = v_sub(tuple(p), eye)
            cz = v_dot(vv, f)
            if cz <= 0.05:
                return None
            return (w * 0.5 + v_dot(vv, r) / cz * focal,
                    h * 0.5 - v_dot(vv, u) / cz * focal)

        # 背景网格
        step = max(28, int(48 * self.screen_scale))
        for x in range(0, w, step):
            c.create_line(x, 0, x, h, fill=GRID)
        for y in range(0, h, step):
            c.create_line(0, y, w, y, fill=GRID)

        # 物体线框（深度排序：远的先画）
        segs = []
        for a, b, col in _object_wire(self.kind, self.params):
            pa, pb = proj(a), proj(b)
            if pa and pb:
                rgb = "#%02x%02x%02x" % (int(col[0]), int(col[1]), int(col[2]))
                depth = v_dot(v_sub(tuple(a), eye), f)
                segs.append((depth, pa, pb, rgb))
        segs.sort(key=lambda t: -t[0])
        for _, pa, pb, rgb in segs:
            c.create_line(pa[0], pa[1], pb[0], pb[1], fill=rgb, width=1)

        # 两条光线：先 A 后 B，B 在上层
        self._draw_ray(c, proj, self.ray_a, COL_A, "A", 2)
        self._draw_ray(c, proj, self.ray_b, COL_B, "B", 3)

        # 小屏幕：显示 B（无 B 时显示 A）的追迹颜色
        pick = self.ray_b or self.ray_a
        if pick:
            col = pick.get("color", (0, 0, 0))
            hexc = "#%02x%02x%02x" % tuple(max(0, min(255, int(v))) for v in col)
        else:
            hexc = "#000000"
        side = max(18, int(42 * self.screen_scale))
        sx, sy = w - side - 12, h - side - 12
        c.create_rectangle(sx - 3, sy - 3, sx + side + 3, sy + side + 3,
                           outline="#43506a", fill="#111827")
        c.create_rectangle(sx, sy, sx + side, sy + side, fill=hexc, outline="")
        c.create_text(sx + side // 2, sy + side + 10,
                      text=("B" if self.ray_b else "A") + " color",
                      fill="#8293ad", font=("Segoe UI", 8))

        c.create_text(10, 12, text="A = click   B = hover",
                      anchor="nw", fill="#7d8da5", font=("Consolas", 9))

    def _draw_ray(self, c, proj, pick, color, tag, width):
        if not pick:
            return
        path = pick.get("path") or []
        pts = [proj(p) for p in path]
        pts = [p for p in pts if p is not None]
        if not pts:
            return
        for i in range(len(pts) - 1):
            c.create_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                          fill=color, width=width)
        for p in pts:
            c.create_oval(p[0] - 2, p[1] - 2, p[0] + 2, p[1] + 2,
                          fill=color, outline="")
        px, py = pick.get("pixel", (0, 0))
        c.create_text(pts[-1][0] + 7, pts[-1][1] - 7,
                      text="%s (%d,%d)" % (tag, px, py),
                      fill=color, font=("Consolas", 8))
