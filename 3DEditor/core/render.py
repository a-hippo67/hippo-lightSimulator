"""
render.py — 渲染管线。

两条后端共用同一套几何变换与着色模型：

1) build_draw_list()  -> 画家算法排序的多边形列表，交给 tkinter Canvas 绘制。
   Tk 的填充走 C 层，3000 个多边形也不算慢，是交互主路径。
2) render_raster()    -> z-buffer 软件光栅化到 RGB 缓冲，用于导出高清图。
   纯 Python 逐像素慢，只在按需出图时调用。

着色：Blinn-Phong（环境 + 半球补光 + 多光源漫反射 + 高光），
      线性空间计算后做 gamma 校正，颜色不脏。
裁剪：视图空间近平面裁剪，相机贴近物体时不会穿透。
"""

import math

from .math3d import (Vec3, mat4_mul, mat4_mul_point, mat4_normal_matrix,
                     mat3_apply, clamp, EPS)

# ---------------------------------------------------------------- 颜色工具

_HEX_CACHE = {}


def rgb_to_hex(r, g, b):
    """0..1 浮点 -> #rrggbb，带缓存（量化到 6 位，颜色数不大）。"""
    key = (int(r * 255.0 + 0.5) << 16) | (int(g * 255.0 + 0.5) << 8) | int(b * 255.0 + 0.5)
    h = _HEX_CACHE.get(key)
    if h is None:
        h = "#%06x" % (key & 0xFFFFFF)
        _HEX_CACHE[key] = h
    return h


def gamma(c):
    if c <= 0.0:
        return 0.0
    if c >= 1.0:
        return 1.0
    return c ** (1.0 / 2.2)


def mix(a, b, t):
    return (a[0] + (b[0] - a[0]) * t,
            a[1] + (b[1] - a[1]) * t,
            a[2] + (b[2] - a[2]) * t)


# ---------------------------------------------------------------- 灯光预处理

def _pack_lights(scene):
    """把 Scene 的灯光转成扁平元组，避免着色循环里反复取属性。"""
    out = []
    for lo in scene.lights():
        meta = lo.meta
        col = meta.get("color", [1.0, 1.0, 1.0])
        inten = float(meta.get("intensity", 1.0))
        kind = meta.get("light_type", "point")
        pos = lo.world_position()
        if kind == "directional":
            f = lo.forward()
            out.append((0, -f.x, -f.y, -f.z, 0.0, 0.0, 0.0,
                        col[0] * inten, col[1] * inten, col[2] * inten,
                        0.0, -1.0))
        else:
            cone = math.cos(math.radians(float(meta.get("cone_deg", 45.0))))
            rng = max(0.001, float(meta.get("range", 18.0)))
            axis = lo.forward()
            out.append((1, pos.x, pos.y, pos.z, axis.x, axis.y, axis.z,
                        col[0] * inten, col[1] * inten, col[2] * inten,
                        rng, cone))
    return out


def _shade(nx, ny, nz, px, py, pz, mat, lights, vx, vy, vz):
    """
    Blinn-Phong。法线/视线为世界空间单位向量。
    返回线性空间的 (r, g, b)。
    """
    base = mat.base_color
    rough = mat.roughness
    metallic = mat.metallic
    # 半球环境光：上方偏冷、下方偏暖，避免纯黑死区
    hemi = 0.5 + 0.5 * ny
    ar = 0.13 * (0.62 + 0.38 * hemi)
    ag = 0.14 * (0.66 + 0.34 * hemi)
    ab = 0.17 * (0.72 + 0.28 * hemi)
    er = mat.emissive * base[0]
    eg = mat.emissive * base[1]
    eb = mat.emissive * base[2]

    shin = 2.0 / (rough * rough + 0.02)
    if shin > 512.0:
        shin = 512.0
    spec_tint = metallic
    spec_strength = (1.0 - rough * 0.75) * (0.35 + 0.65 * metallic)

    for lt in lights:
        kind = lt[0]
        if kind == 0:
            lx, ly, lz = lt[1], lt[2], lt[3]
            att = 1.0
        else:
            dx = lt[1] - px
            dy = lt[2] - py
            dz = lt[3] - pz
            d2 = dx * dx + dy * dy + dz * dz
            if d2 < 1e-9:
                continue
            inv = 1.0 / math.sqrt(d2)
            lx, ly, lz = dx * inv, dy * inv, dz * inv
            rng = lt[10]
            att = rng * rng / (rng * rng + d2)
            if lt[11] > -0.99:
                ca = lt[4] * lx + lt[5] * ly + lt[6] * lz
                if ca < lt[11]:
                    continue
                if lt[11] > 0.0:
                    att *= (ca - lt[11]) / (1.0 - lt[11])
        ndl = nx * lx + ny * ly + nz * lz
        if ndl <= 0.0:
            continue
        wr = lt[7] * att * ndl
        wg = lt[8] * att * ndl
        wb = lt[9] * att * ndl
        er += base[0] * wr
        eg += base[1] * wg
        eb += base[2] * wb
        # 高光
        hx = lx + vx
        hy = ly + vy
        hz = lz + vz
        hl = math.sqrt(hx * hx + hy * hy + hz * hz)
        if hl > 1e-6:
            invh = 1.0 / hl
            ndh = nx * hx * invh + ny * hy * invh + nz * hz * invh
            if ndh > 0.0:
                s = ndh ** shin
                k = s * spec_strength * att
                er += (spec_tint * base[0] + (1.0 - spec_tint)) * k * lt[7]
                eg += (spec_tint * base[1] + (1.0 - spec_tint)) * k * lt[8]
                eb += (spec_tint * base[2] + (1.0 - spec_tint)) * k * lt[9]

    return (ar + er * 0.92, ag + eg * 0.92, ab + eb * 0.92)


def shade_to_hex(nx, ny, nz, p, mat, lights, view_dir):
    r, g, b = _shade(nx, ny, nz, p.x, p.y, p.z, mat, lights,
                     view_dir.x, view_dir.y, view_dir.z)
    return rgb_to_hex(gamma(r), gamma(g), gamma(b))


# ---------------------------------------------------------------- 投影

def _clip_near(poly, near):
    """
    视图空间近平面裁剪。poly 为 [(x,y,z), ...]，保留 z <= -near 的部分。
    返回裁剪后的多边形顶点列表（可能为空）。
    """
    if not poly:
        return []
    out = []
    n = len(poly)
    for i in range(n):
        cur = poly[i]
        prv = poly[i - 1]
        cur_in = cur[2] <= -near
        prv_in = prv[2] <= -near
        if cur_in:
            if not prv_in:
                t = (-near - prv[2]) / (cur[2] - prv[2])
                out.append((prv[0] + (cur[0] - prv[0]) * t,
                            prv[1] + (cur[1] - prv[1]) * t,
                            -near))
            out.append(cur)
        elif prv_in:
            t = (-near - prv[2]) / (cur[2] - prv[2])
            out.append((prv[0] + (cur[0] - prv[0]) * t,
                        prv[1] + (cur[1] - prv[1]) * t,
                        -near))
    return out


def _project_view(m, x, y, z, w, h):
    """
    用投影矩阵 m（不含 view）变换**视图空间**坐标 -> 屏幕坐标。
    裁剪在视图空间做，所以后续投影只能乘 proj，不能再乘 view。
    返回 (sx, sy, ndc_z) 或 None。
    """
    cx = m[0] * x + m[1] * y + m[2] * z + m[3]
    cy = m[4] * x + m[5] * y + m[6] * z + m[7]
    cz = m[8] * x + m[9] * y + m[10] * z + m[11]
    cw = m[12] * x + m[13] * y + m[14] * z + m[15]
    if cw <= 1e-6:
        return None
    inv = 1.0 / cw
    return ((cx * inv * 0.5 + 0.5) * w, (0.5 - cy * inv * 0.5) * h, cz * inv)


def _clip_screen(pts, w, h, margin=2.0):
    """
    屏幕矩形裁剪（Sutherland-Hodgman），保留 [0,w]x[0,h]（含 margin）内部分。

    为什么必须做：顶点即使通过近平面裁剪，仍可能因 z 接近 -near 而在投影后
    跑到 ±1e6 量级。扫描线的重心坐标和边方程在那种数值下会彻底失准，
    表现为大三角形被画成斜切块。裁到屏幕内后所有中间值都在可控范围。
    """
    x0, y0 = -margin, -margin
    x1, y1 = w + margin, h + margin
    out = pts
    for edge in (0, 1, 2, 3):
        if not out:
            return []
        inp = out
        out = []
        n = len(inp)
        for i in range(n):
            cur = inp[i]
            prv = inp[i - 1]
            if edge == 0:      # 左
                cin, pin = cur[0] >= x0, prv[0] >= x0
                if cin != pin:
                    t = (x0 - prv[0]) / (cur[0] - prv[0])
                    out.append((x0, prv[1] + (cur[1] - prv[1]) * t,
                                prv[2] + (cur[2] - prv[2]) * t))
            elif edge == 1:    # 右
                cin, pin = cur[0] <= x1, prv[0] <= x1
                if cin != pin:
                    t = (x1 - prv[0]) / (cur[0] - prv[0])
                    out.append((x1, prv[1] + (cur[1] - prv[1]) * t,
                                prv[2] + (cur[2] - prv[2]) * t))
            elif edge == 2:    # 上
                cin, pin = cur[1] >= y0, prv[1] >= y0
                if cin != pin:
                    t = (y0 - prv[1]) / (cur[1] - prv[1])
                    out.append((prv[0] + (cur[0] - prv[0]) * t, y0,
                                prv[2] + (cur[2] - prv[2]) * t))
            else:              # 下
                cin, pin = cur[1] <= y1, prv[1] <= y1
                if cin != pin:
                    t = (y1 - prv[1]) / (cur[1] - prv[1])
                    out.append((prv[0] + (cur[0] - prv[0]) * t, y1,
                                prv[2] + (cur[2] - prv[2]) * t))
            if cin:
                out.append(cur)
    return out


# ---------------------------------------------------------------- 网格地面

def _grid_segments(camera, extent=20, step=1):
    """地面网格线段（世界空间）。主轴线单独返回。"""
    segs = []
    n = int(extent / step)
    for i in range(-n, n + 1):
        v = i * step
        if abs(v) < 1e-9:
            continue
        a = segs.append
        if i % 5 == 0:
            col = (0.42, 0.44, 0.48)
        else:
            col = (0.26, 0.27, 0.30)
        a(((v, 0.0, -extent), (v, 0.0, extent), col))
        a(((-extent, 0.0, v), (extent, 0.0, v), col))
    return segs


# ---------------------------------------------------------------- 投影阴影

def _shadow_items(scene, view, proj, w, h, near, light_dir, ground_y=0.0):
    """
    把每个网格沿主光方向投影到地面平面，生成暗色多边形。

    没有这一步物体永远像浮着。投影后重叠部分颜色相同、不透明，
    所以多三角形叠加不会加深，不需要额外的合并逻辑。
    """
    items = []
    ly = light_dir[1]
    if ly > -0.08:
        return items
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is None or obj.kind != "mesh":
            continue
        if obj.material.emissive > 0.55:
            continue
        world = obj.world
        pts3 = []
        for v in obj.mesh.verts:
            h4 = mat4_mul_point(world, v)
            # p' = p + s*L，令 p'.y = ground_y  =>  s = (ground_y - p.y) / L.y
            s = (ground_y - h4[1]) / ly
            if s <= 0.0:
                pts3.append(None)
                continue
            pts3.append((h4[0] + light_dir[0] * s, ground_y,
                         h4[2] + light_dir[2] * s))
        for f in obj.mesh.faces:
            a, b, c = pts3[f.i0], pts3[f.i1], pts3[f.i2]
            if a is None or b is None or c is None:
                continue
            tri = []
            for q in (a, b, c):
                vq = _to_view_raw(view, q)
                if vq[2] > -near:
                    tri = None
                    break
                sp = _project_view(proj, vq[0], vq[1], vq[2], w, h)
                if sp is None:
                    tri = None
                    break
                tri.append(sp)
            if not tri:
                continue
            if (min(s[0] for s in tri) < -1.0 or max(s[0] for s in tri) > w + 1.0
                    or min(s[1] for s in tri) < -1.0 or max(s[1] for s in tri) > h + 1.0):
                tri = _clip_screen(tri, w, h)
                if len(tri) < 3:
                    continue
            items.append(("shadow", [(s[0], s[1]) for s in tri], 1e6))
    return items


def _primary_light_dir(scene):
    """取第一个方向光的传播方向；没有则给一个固定的俯视方向。"""
    for lo in scene.lights():
        if lo.meta.get("light_type") == "directional":
            f = lo.forward()
            return (f.x, f.y, f.z)
    return (-0.42, -0.84, -0.34)


# ---------------------------------------------------------------- 主绘制列表

def build_draw_list(scene, camera, w, h, opts=None):
    """
    生成按深度排序的绘制列表。

    opts:
      shading   : "solid" / "wire" / "solid_wire" / "shaded_nolight"
      grid      : bool 显示地面网格
      axes      : bool 显示世界坐标轴
      selection : 是否画选中框
      backface  : 是否背面剔除
      gizmos    : 是否投影灯光/相机图标

    返回 (items, extra)：
      items 元素 ("poly", [(x,y)...], fill_hex, outline_hex|None, width, depth)
               ("line", x0,y0,x1,y1, hex, width, depth)
      extra 含 lights_px / cameras_px / selected_box 等屏幕空间信息。
    """
    if opts is None:
        opts = {}
    shading = opts.get("shading", "solid")
    show_grid = opts.get("grid", True)
    show_axes = opts.get("axes", True)
    show_sel = opts.get("selection", True)
    cull = opts.get("backface", True)

    eye = camera.eye()
    view = camera.view_matrix()
    aspect = w / max(1.0, h)
    proj = camera.proj_matrix(aspect)
    vp = mat4_mul(proj, view)
    near = camera.near

    items = []
    lights = _pack_lights(scene)

    def project(p):
        r = _project_view(vp, p.x, p.y, p.z, w, h)
        return r

    # ---------- 地面网格
    if show_grid:
        for a, b, col in _grid_segments(camera):
            va = Vec3.of(a)
            vb = Vec3.of(b)
            # 视图空间裁剪
            ax, ay, az = _to_view(view, va)
            bx, by, bz = _to_view(view, vb)
            if az > -near and bz > -near:
                continue
            if az > -near:
                t = (-near - az) / (bz - az)
                ax, ay, az = ax + (bx - ax) * t, ay + (by - ay) * t, -near
            elif bz > -near:
                t = (-near - bz) / (az - bz)
                bx, by, bz = bx + (ax - bx) * t, by + (ay - by) * t, -near
            pa = _project_view(proj, ax, ay, az, w, h)
            pb = _project_view(proj, bx, by, bz, w, h)
            if pa is None or pb is None:
                continue
            fade = clamp(1.0 - ((az + bz) * -0.5) / 46.0, 0.14, 1.0)
            c = (col[0] * fade, col[1] * fade, col[2] * fade)
            items.append(("line", pa[0], pa[1], pb[0], pb[1],
                          rgb_to_hex(c[0], c[1], c[2]), 1,
                          (az + bz) * 0.5))

    # ---------- 投影阴影（网格之上、物体之下）
    if opts.get("shadow", True):
        items.extend(_shadow_items(scene, view, proj, w, h, near,
                                   _primary_light_dir(scene)))

    # ---------- 世界坐标轴
    if show_axes:
        axis_defs = [((0.0, 0.0, 0.0), (2.2, 0.0, 0.0), (0.86, 0.30, 0.30)),
                     ((0.0, 0.0, 0.0), (0.0, 2.2, 0.0), (0.36, 0.80, 0.38)),
                     ((0.0, 0.0, 0.0), (0.0, 0.0, 2.2), (0.34, 0.54, 0.90))]
        for a, b, col in axis_defs:
            pa = project(Vec3.of(a))
            pb = project(Vec3.of(b))
            if pa and pb:
                items.append(("line", pa[0], pa[1], pb[0], pb[1],
                              rgb_to_hex(*col), 2, min(pa[2], pb[2]) - 0.001))

    # ---------- 场景物体
    view_dir = (camera.target - eye).normalized()
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is None or obj.kind != "mesh":
            continue
        mat = obj.material
        world = obj.world
        mesh = obj.mesh
        # 批量算世界坐标，再一次性转视图空间（裁剪统一在视图空间做）
        wverts = []
        for v in mesh.verts:
            h4 = mat4_mul_point(world, v)
            wverts.append((h4[0], h4[1], h4[2]))
        vpts = [_to_view_raw(view, wp) for wp in wverts]

        wire = (shading == "wire") or mat.wireframe
        fill_faces = shading in ("solid", "solid_wire", "flat")

        for f in mesh.faces:
            i0, i1, i2 = f.i0, f.i1, f.i2
            p0 = wverts[i0]
            p1 = wverts[i1]
            p2 = wverts[i2]
            # 世界空间面法线（由变换后顶点直接算，比法线矩阵更稳）
            ux = p1[0] - p0[0]
            uy = p1[1] - p0[1]
            uz = p1[2] - p0[2]
            vx = p2[0] - p0[0]
            vy = p2[1] - p0[1]
            vz = p2[2] - p0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            nl = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nl < 1e-12:
                continue
            inv_nl = 1.0 / nl
            nx *= inv_nl
            ny *= inv_nl
            nz *= inv_nl

            cx = (p0[0] + p1[0] + p2[0]) / 3.0
            cy = (p0[1] + p1[1] + p2[1]) / 3.0
            cz = (p0[2] + p1[2] + p2[2]) / 3.0
            # 背面剔除：面法线与质心->眼睛方向
            ex = eye.x - cx
            ey = eye.y - cy
            ez = eye.z - cz
            if cull and (nx * ex + ny * ey + nz * ez) <= 0.0:
                continue

            if fill_faces and not mat.wireframe:
                s = _shade(nx, ny, nz, cx, cy, cz, mat, lights,
                           view_dir.x, view_dir.y, view_dir.z)
                fill = rgb_to_hex(gamma(s[0]), gamma(s[1]), gamma(s[2]))
            else:
                fill = ""

            # 视图空间三点 + 近平面裁剪
            vv = [vpts[i0], vpts[i1], vpts[i2]]
            if vv[0][2] > -near or vv[1][2] > -near or vv[2][2] > -near:
                vv = _clip_near(vv, near)
                if len(vv) < 3:
                    continue
            sp3 = []
            ok = True
            for q in vv:
                sp = _project_view(proj, q[0], q[1], q[2], w, h)
                if sp is None:
                    ok = False
                    break
                sp3.append(sp)
            if not ok or len(sp3) < 3:
                continue
            # 裁到屏幕矩形：超大三角形会让 Tk 与扫描线的数值精度崩掉
            if (min(s[0] for s in sp3) < -1.0 or max(s[0] for s in sp3) > w + 1.0
                    or min(s[1] for s in sp3) < -1.0 or max(s[1] for s in sp3) > h + 1.0):
                sp3 = _clip_screen(sp3, w, h)
                if len(sp3) < 3:
                    continue
            pts = [(s[0], s[1]) for s in sp3]
            dep = sum(s[2] for s in sp3) / len(sp3)

            if wire:
                # 线框：三边
                col = rgb_to_hex(*[gamma(c) for c in mat.base_color])
                for k in range(len(pts)):
                    a = pts[k]
                    b = pts[(k + 1) % len(pts)]
                    items.append(("line", a[0], a[1], b[0], b[1], col, 1, dep))
            else:
                outline = None
                ow = 0
                if shading == "solid_wire":
                    outline = rgb_to_hex(0.06, 0.07, 0.09)
                    ow = 1
                items.append(("poly", pts, fill, outline, ow, dep))

    # ---------- 排序：远 -> 近
    items.sort(key=lambda it: -it[-1])

    # ---------- 屏幕空间附加信息
    extra = {"lights_px": [], "cameras_px": [], "selected_box": None,
             "view_proj": vp, "view": view}
    for lo in scene.objects.values():
        if not lo.visible:
            continue
        if lo.kind == "light":
            sp = project(lo.world_position())
            if sp:
                col = lo.meta.get("color", [1.0, 1.0, 1.0])
                extra["lights_px"].append(
                    (sp[0], sp[1], sp[2], lo.uid, lo.meta.get("light_type", "point"),
                     rgb_to_hex(col[0], col[1], col[2])))
        elif lo.kind == "camera":
            sp = project(lo.world_position())
            if sp:
                extra["cameras_px"].append((sp[0], sp[1], sp[2], lo.uid))

    if show_sel and scene.selection:
        box = scene.bounds(only_selection=True)
        if box.is_valid():
            extra["selected_box"] = _box_edges_screen(box, vp, w, h)

    return items, extra


def _to_view(view, p):
    """世界点 -> 视图空间三元组。"""
    x, y, z = p.x, p.y, p.z
    return (view[0] * x + view[1] * y + view[2] * z + view[3],
            view[4] * x + view[5] * y + view[6] * z + view[7],
            view[8] * x + view[9] * y + view[10] * z + view[11])


def _to_view_raw(view, p):
    x, y, z = p
    return (view[0] * x + view[1] * y + view[2] * z + view[3],
            view[4] * x + view[5] * y + view[6] * z + view[7],
            view[8] * x + view[9] * y + view[10] * z + view[11])


def _box_edges_screen(box, vp, w, h):
    """包围盒 12 条边的屏幕坐标，供视口画选中框。"""
    c = box.corners()
    edges = [(0, 1), (2, 3), (4, 5), (6, 7),
             (0, 2), (1, 3), (4, 6), (5, 7),
             (0, 4), (1, 5), (2, 6), (3, 7)]
    segs = []
    for a, b in edges:
        pa = _project_world(vp, c[a], w, h)
        pb = _project_world(vp, c[b], w, h)
        if pa and pb:
            segs.append((pa[0], pa[1], pb[0], pb[1]))
    return segs


def _project_world(vp, p, w, h):
    x, y, z = p.x, p.y, p.z
    cx = vp[0] * x + vp[1] * y + vp[2] * z + vp[3]
    cy = vp[4] * x + vp[5] * y + vp[6] * z + vp[7]
    cz = vp[8] * x + vp[9] * y + vp[10] * z + vp[11]
    cw = vp[12] * x + vp[13] * y + vp[14] * z + vp[15]
    if cw <= 1e-6:
        return None
    inv = 1.0 / cw
    return ((cx * inv * 0.5 + 0.5) * w, (0.5 - cy * inv * 0.5) * h, cz * inv)


# ---------------------------------------------------------------- 光栅化

class Framebuffer(object):
    """RGB24 + z-buffer。"""

    def __init__(self, w, h, bg=(0.09, 0.10, 0.12)):
        self.w = w
        self.h = h
        self.rgb = bytearray(w * h * 3)
        self.zbuf = [1e9] * (w * h)
        br = int(gamma(bg[0]) * 255)
        bgc = int(gamma(bg[1]) * 255)
        bb = int(gamma(bg[2]) * 255)
        # 垂直渐变背景
        for y in range(h):
            t = y / max(1, h - 1)
            r = int(br * (1.0 - 0.35 * t))
            g = int(bgc * (1.0 - 0.30 * t))
            b = int(min(255, bb * (1.0 - 0.15 * t) + 6))
            base = y * w * 3
            for x in range(w):
                k = base + x * 3
                self.rgb[k] = r
                self.rgb[k + 1] = g
                self.rgb[k + 2] = b

    def fill_tri(self, x0, y0, z0, x1, y1, z1, x2, y2, z2, color):
        """扫描线填充 + z 缓冲。color 为 0..255 三元组。"""
        w = self.w
        h = self.h
        miny = max(0, int(math.floor(min(y0, y1, y2))))
        maxy = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if miny > maxy:
            return
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area) < 1e-9:
            return
        inv_area = 1.0 / area
        cr, cg, cb = color
        rgb = self.rgb
        zb = self.zbuf
        # 边方程增量
        for py in range(miny, maxy + 1):
            sy = py + 0.5
            # x 范围：解掉三个边方程
            xmin = 1e18
            xmax = -1e18
            # 边 0-1
            for (ax, ay, bx, by) in ((x0, y0, x1, y1), (x1, y1, x2, y2), (x2, y2, x0, y0)):
                if (ay <= sy < by) or (by <= sy < ay):
                    t = (sy - ay) / (by - ay)
                    xx = ax + (bx - ax) * t
                    if xx < xmin:
                        xmin = xx
                    if xx > xmax:
                        xmax = xx
            if xmin > xmax:
                continue
            x0i = max(0, int(math.ceil(xmin - 0.5)))
            x1i = min(w - 1, int(math.floor(xmax - 0.5)))
            if x0i > x1i:
                continue
            base = py * w
            for px in range(x0i, x1i + 1):
                sx = px + 0.5
                # 重心坐标求 z
                w0 = ((x1 - sx) * (y2 - sy) - (x2 - sx) * (y1 - sy)) * inv_area
                w1 = ((x2 - sx) * (y0 - sy) - (x0 - sx) * (y2 - sy)) * inv_area
                w2 = 1.0 - w0 - w1
                if w0 < -1e-7 or w1 < -1e-7 or w2 < -1e-7:
                    continue
                zz = w0 * z0 + w1 * z1 + w2 * z2
                idx = base + px
                if zz >= zb[idx]:
                    continue
                zb[idx] = zz
                k = idx * 3
                rgb[k] = cr
                rgb[k + 1] = cg
                rgb[k + 2] = cb


def render_raster(scene, camera, w, h, opts=None):
    """
    z-buffer 光栅化。返回 Framebuffer。
    比 Canvas 慢得多，但能出干净的成品图。
    """
    if opts is None:
        opts = {}
    shading = opts.get("shading", "solid")
    fb = Framebuffer(w, h)
    eye = camera.eye()
    view = camera.view_matrix()
    aspect = w / max(1.0, h)
    proj = camera.proj_matrix(aspect)
    vp = mat4_mul(proj, view)
    near = camera.near
    lights = _pack_lights(scene)
    view_dir = (camera.target - eye).normalized()
    cull = opts.get("backface", True)

    tris = []
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is None or obj.kind != "mesh":
            continue
        mat = obj.material
        if mat.wireframe:
            continue
        world = obj.world
        mesh = obj.mesh
        pw = []
        for v in mesh.verts:
            h4 = mat4_mul_point(world, v)
            pw.append((h4[0], h4[1], h4[2]))
        pv = [_to_view_raw(view, p) for p in pw]

        for f in mesh.faces:
            p0, p1, p2 = pw[f.i0], pw[f.i1], pw[f.i2]
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            nl = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nl < 1e-12:
                continue
            nx /= nl
            ny /= nl
            nz /= nl
            cx = (p0[0] + p1[0] + p2[0]) / 3.0
            cy = (p0[1] + p1[1] + p2[1]) / 3.0
            cz = (p0[2] + p1[2] + p2[2]) / 3.0
            if cull and (nx * (eye.x - cx) + ny * (eye.y - cy) + nz * (eye.z - cz)) <= 0.0:
                continue
            poly = [pv[f.i0], pv[f.i1], pv[f.i2]]
            if poly[0][2] > -near or poly[1][2] > -near or poly[2][2] > -near:
                poly = _clip_near(poly, near)
                if len(poly) < 3:
                    continue
            s = _shade(nx, ny, nz, cx, cy, cz, mat, lights,
                       view_dir.x, view_dir.y, view_dir.z)
            col = (int(clamp(gamma(s[0]), 0, 1) * 255),
                   int(clamp(gamma(s[1]), 0, 1) * 255),
                   int(clamp(gamma(s[2]), 0, 1) * 255))
            sp = []
            for q in poly:
                r = _project_view(proj, q[0], q[1], q[2], w, h)
                if r is None:
                    break
                sp.append(r)
            else:
                if (min(s[0] for s in sp) < -1.0 or max(s[0] for s in sp) > w + 1.0
                        or min(s[1] for s in sp) < -1.0 or max(s[1] for s in sp) > h + 1.0):
                    sp = _clip_screen(sp, w, h)
                    if len(sp) < 3:
                        continue
                for t in range(1, len(sp) - 1):
                    a, b, c = sp[0], sp[t], sp[t + 1]
                    tris.append((a, b, c, col))

    tris.sort(key=lambda t: -(t[0][2] + t[1][2] + t[2][2]))
    for a, b, c, col in tris:
        fb.fill_tri(a[0], a[1], a[2], b[0], b[1], b[2],
                    c[0], c[1], c[2], col)
    return fb
