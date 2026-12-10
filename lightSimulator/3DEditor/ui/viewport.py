"""
viewport.py — 3D 视口：绘制、相机交互、gizmo、拾取、框选。

绘制策略：每次重绘 delete("all") 后重建。1500 个左右的多边形在 Tk 里
约 20~40ms，够 25fps；交互过程中再降级（关阴影/关选中框）进一步提速。
重绘请求走 after_idle 合并，避免一次鼠标移动触发多次全量重绘。
"""

import math
import time
import tkinter as tk

from core.math3d import (Vec3, rad, deg, clamp, normalize,
                         ray_segment_distance)
from core.render import build_draw_list, _project_world
from core import pick as pickmod

BG = "#1b1e24"
BG_TOP = "#232830"
GRID = "#2f343c"
SEL_COLOR = "#ffb347"
GIZMO_X = "#e2564c"
GIZMO_Y = "#5fc45f"
GIZMO_Z = "#4f8ef7"
GIZMO_HL = "#ffd166"
AXIS_LEN = 92.0


class Viewport(tk.Frame):
    """单个 3D 视口。app 提供 scene / camera / history / status 回调。"""

    def __init__(self, master, app, **kw):
        tk.Frame.__init__(self, master, bg=BG, **kw)
        self.app = app
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0,
                                takefocus=1, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)

        self.tool = "select"          # select / move / rotate / scale
        self.space = "global"         # global / local
        self.ui_scale = max(1.0, float(getattr(app, "scale", 1.0)))
        self.axis_len = AXIS_LEN * self.ui_scale
        self.snap = False
        self.snap_step = 0.5
        self.show_grid = True
        self.show_shadow = True
        self.shading = "solid"        # solid / wire / solid_wire
        self.show_axes = True
        self.ortho = False

        self._pending = None
        self._last_draw_ms = 0.0
        self._fps = 0.0
        self._frames = 0
        self._fps_t0 = time.time()

        # 交互状态
        self._mode = None             # orbit / pan / gizmo / box
        self._btn = None
        self._last_xy = (0, 0)
        self._down_xy = (0, 0)
        self._moved = False
        self._drag = {}
        self._hover_axis = None
        self._box_rect = None
        self._last_tick = time.time()

        c = self.canvas
        c.bind("<Configure>", self._on_configure)
        c.bind("<ButtonPress-1>", self._on_press_left)
        c.bind("<B1-Motion>", self._on_motion_left)
        c.bind("<ButtonRelease-1>", self._on_release_left)
        c.bind("<ButtonPress-2>", self._on_press_mid)
        c.bind("<B2-Motion>", self._on_motion_mid)
        c.bind("<ButtonRelease-2>", self._on_release_mid)
        c.bind("<ButtonPress-3>", self._on_press_right)
        c.bind("<B3-Motion>", self._on_motion_right)
        c.bind("<ButtonRelease-3>", self._on_release_right)
        c.bind("<Motion>", self._on_hover)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Button-4>", lambda e: self._on_wheel(e, 1))
        c.bind("<Button-5>", lambda e: self._on_wheel(e, -1))

    # ---------------------------------------------------------- 尺寸
    @property
    def camera(self):
        return self.app.camera

    @property
    def scene(self):
        return self.app.scene

    @property
    def history(self):
        return self.app.history

    def size(self):
        w = max(1, self.canvas.winfo_width())
        h = max(1, self.canvas.winfo_height())
        return w, h

    def _on_configure(self, e):
        self.request_render()

    # ---------------------------------------------------------- 渲染调度
    def request_render(self, quick=False):
        if self._pending is not None:
            if quick:
                self._quick = True
            return
        self._pending = self.after(8, self._do_render)

    def _do_render(self):
        self._pending = None
        quick = getattr(self, "_quick", False)
        self._quick = False
        try:
            self.render(quick=quick)
        except Exception:
            import traceback
            traceback.print_exc()

    def render(self, quick=False):
        w, h = self.size()
        if w < 8 or h < 8:
            return
        t0 = time.time()
        scene = self.scene
        scene.update_transforms()
        opts = {
            "shading": self.shading,
            "grid": self.show_grid,
            "axes": self.show_axes and not quick,
            "selection": not quick,
            "shadow": self.show_shadow and not quick,
            "backface": True,
        }
        cam = self.camera
        cam.ortho = self.ortho
        items, extra = build_draw_list(scene, cam, w, h, opts)

        c = self.canvas
        c.delete("all")
        self._paint_background(w, h)
        for it in items:
            kind = it[0]
            if kind == "line":
                _, x0, y0, x1, y1, col, wd, _d = it
                c.create_line(x0, y0, x1, y1, fill=col, width=wd,
                              tags=("geo",))
            elif kind == "poly":
                _, pts, fill, outline, ow, _d = it
                flat = []
                for p in pts:
                    flat.append(p[0])
                    flat.append(p[1])
                kw = {"tags": ("geo",)}
                if fill:
                    kw["fill"] = fill
                    kw["outline"] = outline or fill
                    kw["width"] = ow or 0
                else:
                    kw["fill"] = ""
                    kw["outline"] = "#8a8f98"
                    kw["width"] = 1
                c.create_polygon(flat, **kw)
            elif kind == "shadow":
                _, pts, _d = it
                flat = []
                for p in pts:
                    flat.append(p[0])
                    flat.append(p[1])
                c.create_polygon(flat, fill="#0d0f13", outline="",
                                 stipple="gray25", tags=("shadow",))

        # 选中包围盒
        if not quick and extra.get("selected_box"):
            for x0, y0, x1, y1 in extra["selected_box"]:
                c.create_line(x0, y0, x1, y1, fill=SEL_COLOR, width=1,
                              dash=(3, 3), tags=("overlay",))

        # 灯光 / 相机图标
        if not quick:
            self._draw_gizmo_icons(extra)

        # 变换 gizmo
        if not quick and self.tool != "select":
            self._draw_transform_gizmo(extra, w, h)

        # 视图方向指示器
        if not quick:
            self._draw_axis_indicator(w, h)

        # 框选矩形
        if self._box_rect:
            x0, y0, x1, y1 = self._box_rect
            c.create_rectangle(x0, y0, x1, y1, outline=SEL_COLOR,
                               dash=(4, 2), width=1, tags=("overlay",))

        self._last_draw_ms = (time.time() - t0) * 1000.0
        self._frames += 1
        now = time.time()
        if now - self._fps_t0 > 0.5:
            self._fps = self._frames / (now - self._fps_t0)
            self._frames = 0
            self._fps_t0 = now
        if self.app.on_viewport_stats:
            self.app.on_viewport_stats(self._last_draw_ms, self._fps)

    def _paint_background(self, w, h):
        """纵向渐变背景，用几条矩形近似，比逐像素快得多。"""
        bands = 12
        for i in range(bands):
            t = i / (bands - 1.0)
            col = _mix_hex(BG_TOP, BG, t)
            y0 = int(h * i / bands)
            y1 = int(h * (i + 1) / bands) + 1
            self.canvas.create_rectangle(0, y0, w, y1, fill=col, outline="",
                                         tags=("bg",))

    # ---------------------------------------------------------- 图标
    def _draw_gizmo_icons(self, extra):
        c = self.canvas
        k = self.ui_scale
        for (sx, sy, _d, uid, ltype, col) in extra.get("lights_px", []):
            r = 7.0 * k
            c.create_oval(sx - r, sy - r, sx + r, sy + r, outline=col,
                          width=max(1, int(2 * k)), tags=("overlay",))
            for j in range(6):
                a = j * math.pi / 3.0
                c.create_line(sx + math.cos(a) * (r + 2 * k), sy + math.sin(a) * (r + 2 * k),
                              sx + math.cos(a) * (r + 7 * k), sy + math.sin(a) * (r + 7 * k),
                              fill=col, width=1, tags=("overlay",))
            c.create_oval(sx - 2 * k, sy - 2 * k, sx + 2 * k, sy + 2 * k,
                          fill=col, outline="", tags=("overlay",))
        for (sx, sy, _d, uid) in extra.get("cameras_px", []):
            c.create_rectangle(sx - 9 * k, sy - 6 * k, sx + 9 * k, sy + 6 * k,
                               outline="#8fd3ff", width=1, tags=("overlay",))
            c.create_line(sx - 9 * k, sy - 6 * k, sx, sy - 13 * k, sx + 9 * k, sy - 6 * k,
                          fill="#8fd3ff", width=1, tags=("overlay",))

    def _draw_axis_indicator(self, w, h):
        """右下角视图方向指示器。"""
        cam = self.camera
        r = cam.right()
        u = cam.up()
        f = cam.forward()
        k = self.ui_scale
        cx, cy = w - 54 * k, h - 54 * k
        L = 30 * k
        axes = ((1.0, 0.0, 0.0, GIZMO_X, "X"),
                (0.0, 1.0, 0.0, GIZMO_Y, "Y"),
                (0.0, 0.0, 1.0, GIZMO_Z, "Z"))
        c = self.canvas
        order = []
        for ax, ay, az, col, name in axes:
            v = Vec3(ax, ay, az)
            sx = v.dot(r) * L
            sy = -v.dot(u) * L
            depth = v.dot(f)
            order.append((depth, cx + sx, cy + sy, col, name))
        order.sort(key=lambda t: -t[0])
        for depth, ex, ey, col, name in order:
            c.create_line(cx, cy, ex, ey, fill=col, width=2, tags=("overlay",))
            c.create_text(ex, ey, text=name, fill=col, font=("Segoe UI", 8),
                          tags=("overlay",))
        c.create_oval(cx - 3 * k, cy - 3 * k, cx + 3 * k, cy + 3 * k,
                      fill="#7a818c", outline="", tags=("overlay",))

    # ---------------------------------------------------------- gizmo 几何
    def _selection_center(self):
        objs = self.scene.selected_objects()
        if not objs:
            return None
        if len(objs) == 1:
            return objs[0].world_position()
        acc = Vec3(0.0, 0.0, 0.0)
        for o in objs:
            acc = acc + o.world_position()
        return acc / len(objs)

    def _axes_world(self):
        """当前变换空间的三个轴方向。"""
        if self.space == "local":
            objs = self.scene.selected_objects()
            if objs:
                m = objs[0].world
                return [Vec3(m[0], m[4], m[8]).normalized(),
                        Vec3(m[1], m[5], m[9]).normalized(),
                        Vec3(m[2], m[6], m[10]).normalized()]
        return [Vec3(1, 0, 0), Vec3(0, 1, 0), Vec3(0, 0, 1)]

    def _project(self, vp, p, w, h):
        r = _project_world(vp, p, w, h)
        return r

    def _gizmo_screen_state(self, extra, w, h):
        """
        返回 (center_world, center_screen, [(axis_idx, sx0, sy0, sx1, sy1, uv, world_axis)])。

        轴方向用视图矩阵旋转世界轴再投影，不能用"取远处点投影"——
        远处的轴端点会跑到相机背后，导致 gizmo 缺轴。
        """
        center = self._selection_center()
        if center is None:
            return None, None, []
        vp = extra["view_proj"]
        view = extra.get("view")
        if view is None:
            view = self.camera.view_matrix()
        pc = self._project(vp, center, w, h)
        if pc is None:
            return None, None, []
        from core.math3d import mat4_mul_dir
        axes = self._axes_world()
        out = []
        for i, ax in enumerate(axes):
            vd = mat4_mul_dir(view, ax)
            dx, dy = vd.x, -vd.y
            L = math.hypot(dx, dy)
            if L < 0.10:
                # 该轴几乎正对镜头，屏幕上退化成一个点，跳过
                continue
            ux, uy = dx / L, dy / L
            out.append((i, pc[0], pc[1], pc[0] + ux * self.axis_len,
                        pc[1] + uy * self.axis_len, (ux, uy), ax))
        return center, (pc[0], pc[1], pc[2]), out

    def _draw_transform_gizmo(self, extra, w, h):
        center, c2, axes = self._gizmo_screen_state(extra, w, h)
        if center is None:
            return
        c = self.canvas
        cols = (GIZMO_X, GIZMO_Y, GIZMO_Z)
        if self.tool == "move":
            for (i, x0, y0, x1, y1, uv, ax) in axes:
                col = GIZMO_HL if self._hover_axis == i else cols[i]
                c.create_line(x0, y0, x1, y1, fill=col, width=3,
                              arrow="last", arrowshape=(14, 16, 6),
                              tags=("gizmo",))
            # 中心面片（双轴平移）
            cx, cy = c2[0], c2[1]
            c.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5,
                               fill="#cfd4dc", outline="#20242b",
                               tags=("gizmo",))
        elif self.tool == "rotate":
            vp = extra["view_proj"]
            axes_w = self._axes_world()
            # 环的世界半径按相机距离换算，保证屏幕上大小恒定
            eye = self.camera.eye()
            dist = max(0.4, (center - eye).length())
            focal = (h * 0.5) / math.tan(max(0.05, self.camera.fov) * 0.5)
            r_world = self.axis_len * dist / max(1.0, focal)
            for (i, x0, y0, x1, y1, uv, ax) in axes:
                col = GIZMO_HL if self._hover_axis == i else cols[i]
                others = [a2 for j, a2 in enumerate(axes_w) if j != i]
                if len(others) < 2:
                    continue
                u_ax, v_ax = others[0], others[1]
                pts = []
                for k in range(37):
                    a = k * math.tau / 36.0
                    q = (center + u_ax * (math.cos(a) * r_world)
                         + v_ax * (math.sin(a) * r_world))
                    sp = self._project(vp, q, w, h)
                    if sp:
                        pts.extend([sp[0], sp[1]])
                    elif pts:
                        # 断开：先画已有段
                        if len(pts) >= 4:
                            c.create_line(*pts, fill=col, width=2,
                                          tags=("gizmo",))
                        pts = []
                if len(pts) >= 4:
                    c.create_line(*pts, fill=col, width=2, tags=("gizmo",))
        elif self.tool == "scale":
            for (i, x0, y0, x1, y1, uv, ax) in axes:
                col = GIZMO_HL if self._hover_axis == i else cols[i]
                c.create_line(x0, y0, x1, y1, fill=col, width=3,
                              tags=("gizmo",))
                c.create_rectangle(x1 - 5, y1 - 5, x1 + 5, y1 + 5,
                                   fill=col, outline="#20242b", tags=("gizmo",))
            cx, cy = c2[0], c2[1]
            c.create_rectangle(cx - 6, cy - 6, cx + 6, cy + 6, fill="#cfd4dc",
                               outline="#20242b", tags=("gizmo",))

    def _hit_gizmo(self, mx, my, w, h):
        """返回命中的轴索引，-1 表示中心手柄，None 表示未命中。"""
        scene = self.scene
        if not scene.selection or self.tool == "select":
            return None
        scene.update_transforms()
        cam = self.camera
        cam.ortho = self.ortho
        vp = _vp_matrix(cam, w, h)
        extra = {"view_proj": vp, "view": cam.view_matrix()}
        center, c2, axes = self._gizmo_screen_state(extra, w, h)
        if center is None:
            return None
        if c2 and math.hypot(mx - c2[0], my - c2[1]) < 8 * self.ui_scale:
            return -1
        best = None
        best_d = 9.0 * self.ui_scale
        for (i, x0, y0, x1, y1, uv, ax) in axes:
            d = _point_seg_dist(mx, my, x0, y0, x1, y1)
            if d < best_d:
                best_d = d
                best = i
        return best

    # ---------------------------------------------------------- 鼠标：左键
    def _on_press_left(self, e):
        self.canvas.focus_set()
        self._down_xy = (e.x, e.y)
        self._last_xy = (e.x, e.y)
        self._moved = False
        w, h = self.size()

        # 1) gizmo 优先
        axis = self._hit_gizmo(e.x, e.y, w, h)
        if axis is not None:
            self._begin_gizmo_drag(axis, e.x, e.y, w, h)
            return

        # 2) 拾取物体
        ray = self.camera.screen_to_ray(e.x, e.y, w, h)
        hit = pickmod.pick_object_any(self.scene, ray)
        additive = bool(e.state & 0x0004)   # Shift
        if hit is not None:
            obj = hit[0]
            if additive:
                self.scene.select(obj.uid, additive=True)
            else:
                self.scene.select(obj.uid)
            # 选中后直接进入拖动（移动工具）
            if self.tool == "move" and obj.uid in self.scene.selection:
                self._begin_object_drag(e.x, e.y, w, h)
            self.app.on_selection_changed()
            self.request_render()
            return

        # 3) 空白处 -> 框选
        if not additive:
            self.scene.clear_selection()
            self.app.on_selection_changed()
        self._mode = "box"
        self._box_rect = (e.x, e.y, e.x, e.y)
        self.request_render()

    def _begin_object_drag(self, mx, my, w, h):
        """沿地面平面拖动选中对象。"""
        objs = self.scene.selected_objects()
        if not objs:
            return
        cam = self.camera
        ray = cam.screen_to_ray(mx, my, w, h)
        z = objs[0].world_position().y
        t = _ray_plane_y(ray, z)
        if t is None:
            return
        self._mode = "gizmo"
        self._drag = {"kind": "move_free", "plane_y": z,
                      "start": ray.at(t), "objs": objs,
                      "base": [o.position.copy() for o in objs]}
        self.history.begin_transform(objs, "移动")

    def _begin_gizmo_drag(self, axis, mx, my, w, h):
        scene = self.scene
        objs = scene.selected_objects()
        if not objs:
            return
        center = self._selection_center()
        axes = self._axes_world()
        cam = self.camera
        ray = cam.screen_to_ray(mx, my, w, h)
        self._mode = "gizmo"
        self._drag = {"axis": axis, "objs": objs, "center": center}

        if self.tool == "move":
            if axis == -1:
                t = _ray_plane_y(ray, center.y)
                self._drag["kind"] = "move_free"
                self._drag["plane_y"] = center.y
                self._drag["start"] = ray.at(t) if t else center
            else:
                ax = axes[axis]
                self._drag["kind"] = "move_axis"
                self._drag["axis_v"] = ax
                self._drag["t0"] = _axis_param(ray, center, ax)
            self.history.begin_transform(objs, "移动")
        elif self.tool == "rotate":
            if axis == -1:
                return
            ax = axes[axis]
            self._drag["kind"] = "rotate"
            self._drag["axis_v"] = ax
            self._drag["angle0"] = _ray_angle_around(ray, center, ax)
            self.history.begin_transform(objs, "旋转")
        elif self.tool == "scale":
            self._drag["kind"] = "scale"
            if axis == -1:
                self._drag["axis_v"] = None
            else:
                self._drag["axis_v"] = axes[axis]
            self._drag["t0"] = _axis_param(ray, center, axes[axis]) if axis >= 0 else 0.0
            self.history.begin_transform(objs, "缩放")
        self._drag["base"] = [(o.position.copy(), o.rotation.copy(),
                               o.scale.copy()) for o in objs]

    def _on_motion_left(self, e):
        if self._mode is None:
            # 没有按下状态（比如从别处进入），当 hover 处理
            return
        dx = e.x - self._last_xy[0]
        dy = e.y - self._last_xy[1]
        self._last_xy = (e.x, e.y)
        if abs(e.x - self._down_xy[0]) > 2 or abs(e.y - self._down_xy[1]) > 2:
            self._moved = True

        if self._mode == "box":
            self._box_rect = (self._down_xy[0], self._down_xy[1], e.x, e.y)
            self.request_render(quick=True)
            return
        if self._mode != "gizmo":
            return
        w, h = self.size()
        self._apply_drag(e.x, e.y, w, h)
        self.request_render(quick=True)

    def _apply_drag(self, mx, my, w, h):
        d = self._drag
        kind = d.get("kind")
        cam = self.camera
        ray = cam.screen_to_ray(mx, my, w, h)
        objs = d.get("objs", [])
        if not objs:
            return
        center = d.get("center")

        if kind == "move_free":
            z = d.get("plane_y", 0.0)
            t = _ray_plane_y(ray, z)
            if t is None:
                return
            cur = ray.at(t)
            delta = cur - d["start"]
            if self.snap:
                delta = Vec3(_snapv(delta.x, self.snap_step),
                             _snapv(delta.y, self.snap_step),
                             _snapv(delta.z, self.snap_step))
            for o, (bp, br, bs) in zip(objs, d["base"]):
                o.position = bp + delta
        elif kind == "move_axis":
            ax = d["axis_v"]
            t = _axis_param(ray, center, ax)
            delta = (t - d["t0"])
            if self.snap:
                delta = _snapv(delta, self.snap_step)
            for o, (bp, br, bs) in zip(objs, d["base"]):
                o.position = bp + ax * delta
        elif kind == "rotate":
            ax = d["axis_v"]
            a = _ray_angle_around(ray, center, ax)
            if a is None or d.get("angle0") is None:
                return
            delta = a - d["angle0"]
            while delta > math.pi:
                delta -= math.tau
            while delta < -math.pi:
                delta += math.tau
            if self.snap:
                delta = round(delta / rad(15.0)) * rad(15.0)
            from core.math3d import Quat
            q = Quat.from_axis_angle(ax, delta)
            for o, (bp, br, bs) in zip(objs, d["base"]):
                o.rotation = (q * br).normalized()
                if center is not None:
                    # 绕选中中心旋转，而不是各自原点
                    o.position = center + q.rotate(bp - center)
        elif kind == "scale":
            ax = d.get("axis_v")
            t = _axis_param(ray, center, ax) if ax is not None else 0.0
            f = 1.0 + (t - d.get("t0", 0.0)) * 0.28
            f = clamp(f, 0.02, 60.0)
            if self.snap:
                f = max(0.1, round(f * 10.0) / 10.0)
            for o, (bp, br, bs) in zip(objs, d["base"]):
                if ax is None:
                    o.scale = Vec3(bs.x * f, bs.y * f, bs.z * f)
                else:
                    local_ax = ax
                    # 把世界轴投影到对象局部轴（近似：用点积判断主轴）
                    m = o.parent.world if o.parent else None
                    cand = [(abs(local_ax.dot(Vec3(1, 0, 0))), "x"),
                            (abs(local_ax.dot(Vec3(0, 1, 0))), "y"),
                            (abs(local_ax.dot(Vec3(0, 0, 1))), "z")]
                    cand.sort(reverse=True)
                    axis_name = cand[0][1]
                    ns = bs.copy()
                    if axis_name == "x":
                        ns.x = bs.x * f
                    elif axis_name == "y":
                        ns.y = bs.y * f
                    else:
                        ns.z = bs.z * f
                    o.scale = ns
        self.scene.update_transforms()

    def _on_release_left(self, e):
        w, h = self.size()
        if self._mode == "box":
            x0, y0, x1, y1 = self._box_rect or (0, 0, 0, 0)
            self._box_rect = None
            self._mode = None
            if abs(x1 - x0) > 4 and abs(y1 - y0) > 4:
                self._box_select(min(x0, x1), min(y0, y1),
                                 max(x0, x1), max(y0, y1), w, h)
            self.request_render()
            return
        if self._mode == "gizmo":
            changed = self.history.commit_transform()
            self._mode = None
            self._drag = {}
            if changed:
                self.app.on_scene_changed()
            self.request_render()
            return
        self._mode = None

    def _box_select(self, x0, y0, x1, y1, w, h):
        scene = self.scene
        cam = self.camera
        cam.ortho = self.ortho
        vp = _vp_matrix(cam, w, h)
        picked = []
        for obj in scene.objects.values():
            if not obj.visible or obj.mesh is None:
                continue
            p = obj.world_position()
            sp = _project_world(vp, p, w, h)
            if sp is None:
                continue
            if x0 <= sp[0] <= x1 and y0 <= sp[1] <= y1:
                picked.append(obj.uid)
        scene.selection = picked
        scene.active_uid = picked[0] if picked else None
        self.app.on_selection_changed()

    # ---------------------------------------------------------- 鼠标：中键 / 右键
    def _on_press_mid(self, e):
        self.canvas.focus_set()
        self._last_xy = (e.x, e.y)
        self._mode = "orbit" if not (e.state & 0x0001) else "pan"
        self._btn = 2

    def _on_motion_mid(self, e):
        if self._mode not in ("orbit", "pan"):
            return
        dx = e.x - self._last_xy[0]
        dy = e.y - self._last_xy[1]
        self._last_xy = (e.x, e.y)
        if self._mode == "orbit":
            self.camera.orbit(dx, dy)
        else:
            self.camera.pan(dx, dy, self.size()[1])
        self.request_render(quick=True)

    def _on_release_mid(self, e):
        self._mode = None
        self._btn = None
        self.request_render()

    def _on_press_right(self, e):
        self.canvas.focus_set()
        self._last_xy = (e.x, e.y)
        self._mode = "orbit" if (e.state & 0x0001) else "pan"
        self._btn = 3

    def _on_motion_right(self, e):
        if self._mode not in ("orbit", "pan"):
            return
        dx = e.x - self._last_xy[0]
        dy = e.y - self._last_xy[1]
        self._last_xy = (e.x, e.y)
        if self._mode == "orbit":
            self.camera.orbit(dx, dy)
        else:
            self.camera.pan(dx, dy, self.size()[1])
        self.request_render(quick=True)

    def _on_release_right(self, e):
        self._mode = None
        self._btn = None
        self.request_render()

    # ---------------------------------------------------------- 滚轮
    def _on_wheel(self, e, direction=None):
        if direction is None:
            direction = 1 if getattr(e, "delta", 0) > 0 else -1
        self.camera.zoom(direction, 1.13)
        self.request_render(quick=True)

    # ---------------------------------------------------------- hover
    def _on_hover(self, e):
        if self._mode is not None:
            return
        w, h = self.size()
        if self.tool == "select":
            if self._hover_axis is not None:
                self._hover_axis = None
                self.request_render(quick=True)
            return
        prev = self._hover_axis
        self._hover_axis = self._hit_gizmo(e.x, e.y, w, h)
        if self._hover_axis != prev:
            self.request_render(quick=True)
        if self._hover_axis is not None:
            self.canvas.config(cursor="hand2")
        else:
            self.canvas.config(cursor="arrow")

    # ---------------------------------------------------------- 外部控制
    def frame_all(self):
        b = self.scene.bounds()
        if b.is_valid():
            w, h = self.size()
            self.camera.frame(b, w / max(1.0, h))
            self.request_render()

    def frame_selection(self):
        b = self.scene.bounds(only_selection=True)
        if b.is_valid():
            w, h = self.size()
            self.camera.frame(b, w / max(1.0, h))
            self.request_render()

    def set_view(self, name):
        self.camera.set_view(name)
        self.ortho = name != "persp"
        self.request_render()

    def toggle_ortho(self):
        self.ortho = not self.ortho
        self.request_render()

    def set_tool(self, tool):
        self.tool = tool
        self._hover_axis = None
        self.request_render()

    def set_shading(self, mode):
        self.shading = mode
        self.request_render()

    def pick_at(self, sx, sy):
        """供外部（如状态栏）查询鼠标位置的物体。"""
        w, h = self.size()
        ray = self.camera.screen_to_ray(sx, sy, w, h)
        return pickmod.pick_object_any(self.scene, ray)


# ------------------------------------------------------------------ 工具函数

def _vp_matrix(cam, w, h):
    from core.math3d import mat4_mul
    cam.ortho = cam.ortho
    return mat4_mul(cam.proj_matrix(w / max(1.0, h)), cam.view_matrix())


def _point_seg_dist(px, py, x0, y0, x1, y1):
    dx, dy = x1 - x0, y1 - y0
    L2 = dx * dx + dy * dy
    if L2 < 1e-9:
        return math.hypot(px - x0, py - y0)
    t = clamp(((px - x0) * dx + (py - y0) * dy) / L2, 0.0, 1.0)
    return math.hypot(px - (x0 + dx * t), py - (y0 + dy * t))


def _ray_plane_y(ray, y):
    """射线与水平面 y=常数 的交点参数。"""
    if abs(ray.dir.y) < 1e-9:
        return None
    t = (y - ray.origin.y) / ray.dir.y
    return t if t > 1e-6 else None


def _axis_param(ray, origin, axis):
    """射线与直线的最近点，返回直线参数 u（P = origin + axis*u）。"""
    d1 = ray.dir
    d2 = axis
    a = d1.dot(d1)
    b = d1.dot(d2)
    c = d2.dot(d2)
    w = ray.origin - origin
    d = d1.dot(w)
    e = d2.dot(w)
    denom = a * c - b * b
    if abs(denom) < 1e-9:
        return 0.0
    return (a * e - b * d) / denom


def _ray_angle_around(ray, center, axis):
    """射线与过 center、法线为 axis 的平面的交点，返回绕轴角度。"""
    denom = ray.dir.dot(axis)
    if abs(denom) < 1e-9:
        return None
    t = (center - ray.origin).dot(axis) / denom
    if t <= 0:
        return None
    p = ray.at(t) - center
    # 构造平面正交基
    ref = Vec3(1, 0, 0)
    if abs(axis.dot(ref)) > 0.9:
        ref = Vec3(0, 1, 0)
    u = axis.cross(ref).normalized()
    v = axis.cross(u)
    return math.atan2(p.dot(v), p.dot(u))


def _snapv(v, step):
    if step <= 0:
        return v
    return round(v / step) * step


def _mix_hex(a, b, t):
    ar = int(a[1:3], 16)
    ag = int(a[3:5], 16)
    ab = int(a[5:7], 16)
    br = int(b[1:3], 16)
    bg = int(b[3:5], 16)
    bb = int(b[5:7], 16)
    return "#%02x%02x%02x" % (int(ar + (br - ar) * t),
                              int(ag + (bg - ag) * t),
                              int(ab + (bb - ab) * t))
