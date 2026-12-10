"""
render_engine.py - 顶层渲染引擎
逐像素逆向光线追踪调度：几何光学 / 广义相对论 / 波动光学。
输出 RGB bytearray，可直接编码成 PPM 交给 tkinter.PhotoImage 显示。
"""
import math
import base64
import struct
import zlib

from math_engine import (v_add, v_sub, v_scale, v_dot, v_norm, v_len, v_cross,
                         camera_basis, camera_ray, ray_sphere, ray_plane,
                         ray_prism, ray_triangle, ray_mesh, rk4_step,
                         direction_to_euler)
from physics_engine import Geometric, GR, GRIN, Wave

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optics_format

MAX_DEPTH = 4
EPS = 1e-4


def _clamp01(x):
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def _rgb(c):
    return (int(_clamp01(c[0])*255), int(_clamp01(c[1])*255), int(_clamp01(c[2])*255))


def png_bytes(buf, width, height):
    """纯标准库 PNG 编码器 (zlib + struct)，不依赖 PIL。"""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag+data) & 0xffffffff))
    raw = bytearray()
    stride = width*3
    for y in range(height):
        raw.append(0)
        raw.extend(buf[y*stride:(y+1)*stride])
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + chunk(b"IEND", b""))


def photo_data(buf, width, height):
    """RGB bytearray -> base64 PNG，供 PhotoImage(data=...) 一次性加载。"""
    return base64.b64encode(png_bytes(buf, width, height)).decode("ascii")


def save_png(path, buf, width, height):
    with open(path, "wb") as f:
        f.write(png_bytes(buf, width, height))


# ---------------- 场景 ----------------
def geometry_scene(params):
    """支持 params['scene_objects'] 覆盖与 anim_t 动画；兼容传数字 ior。"""
    if isinstance(params, (int, float)):
        params = {"ior": float(params)}
    ior = params.get("ior", 1.5)
    objs = params.get("scene_objects")
    if objs is None:
        objs = [
            {"type": "ball", "center": [1.5, 0.55, 2.6], "radius": 1.6, "ior": ior},
            {"type": "ball", "center": [-2.9, -1.35, 4.2], "radius": 1.05, "ior": ior},
            {"type": "prism", "verts": [[-4.6,-2.4],[-2.75,2.5],[-5.4,2.4]], "ior": ior},
        ]
    t = params.get("anim_t", 0.0)
    a = t*0.5
    ca, sa = math.cos(a), math.sin(a)
    balls, prism, prism_ior = [], None, ior
    meshes = []
    for o in objs:
        kind = o.get("type")
        if kind == "ball":
            x, y, z = o.get("center", [0,0,0])
            if t and o.get("animate", True):
                x, y = x*ca-y*sa, x*sa+y*ca
            balls.append(((x,y,z), o.get("radius",1.0), o.get("ior", ior)))
        elif kind == "prism":
            po = o.get("ior", ior)
            if o.get("points") and o.get("surfaces"):
                # 3D 三角网格：点表 + 三角面索引（0-based）
                pts = [tuple(float(c) for c in v) for v in o["points"]]
                faces = [tuple(int(i) for i in f) for f in o["surfaces"]]
                if t and o.get("animate", True):
                    pts = [(x*ca-y*sa, x*sa+y*ca, z) for (x,y,z) in pts]
                meshes.append({"points": pts, "faces": faces, "ior": po,
                               "name": o.get("name", "prism")})
            else:
                # 旧格式：2D 三角形截面，沿 z 无限拉伸（保留兼容）
                verts = [list(v) for v in o.get("verts", [])]
                if t and o.get("animate", True):
                    verts = [[vx*ca-vy*sa, vx*sa+vy*ca] for vx,vy in verts]
                prism = [tuple(v) for v in verts]
                prism_ior = po
    return {"balls": balls, "prism": prism, "prism_ior": prism_ior,
            "meshes": meshes, "plane_z": 11.0}


def _closest_geom(o, d, scene):
    """返回 (t, p, n_out, obj) 或 None。"""
    best = None
    for center, radius, ior in scene["balls"]:
        h = ray_sphere(o, d, center, radius)
        if h and (best is None or h[0] < best[0]):
            best = (h[0], h[1], h[2], ("glass", ior))
    if scene.get("prism"):
        h = ray_prism(o, d, scene["prism"])
        if h and (best is None or h[0] < best[0]):
            best = (h[0], h[1], h[2], ("glass", scene["prism_ior"]))
    for mesh in scene.get("meshes", []):
        h = ray_mesh(o, d, mesh["points"], mesh["faces"])
        if h and (best is None or h[0] < best[0]):
            best = (h[0], h[1], h[2], ("glass", mesh["ior"]))
    h = ray_plane(o, d, (0.0, 0.0, scene["plane_z"]), (0.0, 0.0, -1.0))
    if h and (best is None or h[0] < best[0]):
        best = (h[0], h[1], h[2], ("checker", 0.0))
    return best


def _checker_color(p):
    ix = math.floor((p[0]+30.0) / 1.15)
    iy = math.floor((p[1]+30.0) / 1.15)
    if (ix+iy) & 1:
        return (0.86, 0.88, 0.93)
    return (0.10, 0.15, 0.24)


def sky_color(d, style="grid"):
    """逃逸射线采样星空背景。"""
    u = 0.5 + math.atan2(d[0], -d[2]) / (2.0*math.pi)
    v = 0.5 - math.asin(max(-1.0, min(1.0, d[1]))) / math.pi
    if style == "stars":
        gx, gy = u*95.0, v*48.0
        ix, iy = int(gx), int(gy)
        h = (ix*73856093 ^ iy*19349663) & 0xffffffff
        if h % 17 == 0:
            sx = (h % 1000) / 1000.0
            sy = ((h >> 10) % 1000) / 1000.0
            dist = math.hypot(gx-ix-sx, gy-iy-sy)
            if dist < 0.10:
                b = 1.0 - dist/0.10
                return (0.75*b, 0.85*b, 1.0*b)
        return (0.015, 0.02, 0.045)
    gx = abs((u*18.0) % 1.0 - 0.5)
    gy = abs((v*11.0) % 1.0 - 0.5)
    if min(gx, gy) < 0.022:
        return (0.22, 0.48, 0.82)
    return (0.025, 0.04, 0.10)


def _trace_geometry(o, d, scene, wavelength=0.55, dispersion=0.0):
    """栈式路径追踪：折射主路径 + 菲涅耳反射分支。dispersion>0 时按波长换算折射率。"""
    stack = [(o, d, 1.0, 0)]
    acc = [0.0, 0.0, 0.0]
    while stack:
        ro, rd, w, depth = stack.pop()
        hit = _closest_geom(ro, rd, scene)
        if hit is None:
            c = sky_color(rd, "stars")
            acc[0] += w*c[0]; acc[1] += w*c[1]; acc[2] += w*c[2]
            continue
        t, p, n_out, obj = hit
        if obj[0] == "checker":
            c = _checker_color(p)
            acc[0] += w*c[0]; acc[1] += w*c[1]; acc[2] += w*c[2]
            continue
        ior = Geometric.ior_at(obj[1], wavelength, dispersion)
        tr, tir = Geometric.refract(rd, n_out, ior)
        R = 1.0 if tir else Geometric.fresnel(rd, n_out, ior)
        entering = v_dot(rd, n_out) < 0.0
        off = n_out if entering else v_scale(n_out, -1.0)
        wref = w * R
        wtr = 0.0 if tir else w * (1.0-R)
        if depth+1 < MAX_DEPTH and wref > 0.02:
            stack.append((v_add(p, v_scale(off, EPS)), Geometric.reflect(rd, n_out), wref, depth+1))
        if wtr > 0.02:
            if depth+1 < MAX_DEPTH:
                stack.append((v_add(p, v_scale(off, -EPS)), tr, wtr, depth+1))
            else:
                c = sky_color(tr, "stars")
                acc[0] += wtr*c[0]; acc[1] += wtr*c[1]; acc[2] += wtr*c[2]
        elif wref <= 0.02 and wtr <= 0.02:
            c = sky_color(tr, "stars")
            acc[0] += w*c[0]; acc[1] += w*c[1]; acc[2] += w*c[2]
    return acc


# ---------------- 变折射率介质主视角 ----------------
def grin_scene(params):
    """支持 scene_objects 中的 grin 物体、anim_t 梯度脉动。"""
    t = params.get("anim_t", 0.0)
    objs = params.get("scene_objects") or []
    o = next((x for x in objs if x.get("type") == "grin"), None)
    g = params.get("grin_g", 0.28)
    n0 = params.get("grin_n0", 1.55)
    if t:
        g *= 1.0 + 0.25*math.sin(t*1.5)
    if o:
        cx, cy, cz = o.get("center", [0.0, 0.0, 1.5])
        length = o.get("length", 5.0)
        return GRIN(n0=o.get("n0", n0), g=o.get("g", g), radius=o.get("radius", 2.0),
                    z0=cz-length*0.5, z1=cz+length*0.5, cx=cx, cy=cy)
    return GRIN(n0=n0, g=g)


def _trace_grin(eye, d, grin):
    """主视角：GRIN 柱折射 + 介质内 RK4 步进 + 出口折射 + 棋盘背景。"""
    if d[2] <= 1e-9:
        return sky_color(d, "stars")
    t0 = (grin.z0-eye[2]) / d[2]
    if t0 <= 0.0:
        return sky_color(d, "stars")
    p0 = v_add(eye, v_scale(d, t0))
    if p0[0]*p0[0] + p0[1]*p0[1] > grin.radius*grin.radius:
        h = ray_plane(eye, d, (0.0, 0.0, 11.0), (0.0, 0.0, -1.0))
        return _checker_color(h[1]) if h else sky_color(d, "stars")
    v = grin.enter_refract(p0, d)
    pos, vel, _ = grin.trace(v_add(p0, v_scale(v, EPS)), v)
    out = grin.exit_refract(pos, vel)
    h = ray_plane(pos, out, (0.0, 0.0, 11.0), (0.0, 0.0, -1.0))
    return _checker_color(h[1]) if h else sky_color(out, "stars")


# ---------------- 第三视角：光线追迹示意 ----------------
def _project(p, eye, basis, focal, w, h):
    v = v_sub(p, eye)
    cz = v_dot(v, basis[0])
    if cz <= 0.05:
        return None
    cx, cy = v_dot(v, basis[1]), v_dot(v, basis[2])
    return (w*0.5 + cx/cz*focal, h*0.5 - cy/cz*focal, cz)


def _draw_line(buf, w, h, p, q, color, thick=2):
    x0, y0, x1, y1 = p[0], p[1], q[0], q[1]
    steps = int(max(abs(x1-x0), abs(y1-y0)))
    if steps == 0:
        steps = 1
    for i in range(steps+1):
        px = int(x0 + (x1-x0)*i/steps)
        py = int(y0 + (y1-y0)*i/steps)
        for dy in range(thick):
            for dx in range(thick):
                x, y = px+dx, py+dy
                if 0 <= x < w and 0 <= y < h:
                    k = (y*w+x)*3
                    buf[k], buf[k+1], buf[k+2] = color


def _circle(center, radius, plane, segs=44):
    cx, cy, cz = center
    pts = []
    for i in range(segs+1):
        a = 2.0*math.pi*i/segs
        if plane == "xy":
            pts.append((cx+radius*math.cos(a), cy+radius*math.sin(a), cz))
        elif plane == "xz":
            pts.append((cx+radius*math.cos(a), cy, cz+radius*math.sin(a)))
        else:
            pts.append((cx, cy+radius*math.cos(a), cz+radius*math.sin(a)))
    return pts


def _object_wire(kind, params):
    """场景物体的线框，用于第三视角。"""
    out = []
    metal = (105, 130, 170)
    if kind == "geometry":
        scene = geometry_scene(params)
        for center, radius, _ in scene["balls"]:
            for plane in ("xy", "xz", "yz"):
                pts = _circle(center, radius, plane)
                out.extend((pts[i], pts[i+1], metal) for i in range(len(pts)-1))
        verts = scene["prism"]
        if verts:
            for x, y in verts:
                out.append(((x, y, -5.0), (x, y, 9.0), metal))
            for z in (-5.0, 9.0):
                for i in range(len(verts)):
                    a, b = verts[i], verts[(i+1) % len(verts)]
                    out.append(((a[0], a[1], z), (b[0], b[1], z), metal))
        for mesh in scene.get("meshes", []):
            ep = set()
            for a, b, c in mesh["faces"]:
                for u, v in ((a, b), (b, c), (c, a)):
                    ep.add((u, v) if u < v else (v, u))
            pts = mesh["points"]
            for u, v in ep:
                out.append((pts[u], pts[v], metal))
    elif kind == "gr":
        objs = params.get("scene_objects") or []
        bh = next((o for o in objs if o.get("type") == "blackhole"), None)
        bc = tuple(bh.get("center", (0.0, 0.0, 0.0))) if bh else (0.0, 0.0, 0.0)
        gr = GR(bh.get("mass", params.get("mass", 0.55)) if bh
                else params.get("mass", 0.55))
        for radius, col in ((gr.rs, (215, 90, 95)), (1.5*gr.rs, (95, 130, 175)),
                            (3.0*gr.rs, (65, 90, 130))):
            for plane in ("xy", "xz"):
                pts = _circle(bc, radius, plane)
                out.extend((pts[i], pts[i+1], col) for i in range(len(pts)-1))
    elif kind == "grin":
        grin = grin_scene(params)
        R, z0, z1 = grin.radius, grin.z0, grin.z1
        col = (90, 175, 195)
        for z in (z0, z1):
            pts = _circle((0, 0, z), R, "xy")
            out.extend((pts[i], pts[i+1], col) for i in range(len(pts)-1))
        for a in (0.0, math.pi*0.5, math.pi, math.pi*1.5):
            x, y = R*math.cos(a), R*math.sin(a)
            out.append(((x, y, z0), (x, y, z1), col))
        for rr in (R*0.45, R*0.8):
            pts = _circle((0, 0, (z0+z1)*0.5), rr, "xy", 32)
            out.extend((pts[i], pts[i+1], (60, 120, 145)) for i in range(len(pts)-1))
    else:
        col = (110, 135, 170)
        for z in (0.0, 4.0, 8.0):
            corners = [(-2.6,-2.6,z),(2.6,-2.6,z),(2.6,2.6,z),(-2.6,2.6,z),(-2.6,-2.6,z)]
            out.extend((corners[i], corners[i+1], col) for i in range(4))
        for z in (2.0, 6.0):
            pts = _circle((0, 0, z), 2.6, "xy", 36)
            out.extend((pts[i], pts[i+1], (140, 170, 210)) for i in range(len(pts)-1))
    return out


def _dir_from_ndc(ix, iy, basis, fov):
    f, r, u = basis
    tan = math.tan(fov*0.5)
    return v_norm(v_add(f, v_add(v_scale(r, ix*tan), v_scale(u, iy*tan))))


def _geom_path(eye, d, scene):
    pts = [eye]
    o, v = eye, d
    for _ in range(MAX_DEPTH):
        hit = _closest_geom(o, v, scene)
        if hit is None:
            pts.append(v_add(o, v_scale(v, 14.0)))
            break
        _, p, n, obj = hit
        pts.append(p)
        if obj[0] == "checker":
            break
        entering = v_dot(v, n) < 0.0
        v = Geometric.refract(v, n, obj[1])[0]
        o = v_add(p, v_scale(n if entering else v_scale(n, -1.0), EPS))
    return pts


def _grin_path(eye, d, grin):
    pts = [eye]
    if d[2] <= 1e-9:
        pts.append(v_add(eye, v_scale(d, 14.0)))
        return pts
    t0 = (grin.z0-eye[2]) / d[2]
    if t0 <= 0.0:
        pts.append(v_add(eye, v_scale(d, 14.0)))
        return pts
    p0 = v_add(eye, v_scale(d, t0))
    if p0[0]*p0[0]+p0[1]*p0[1] > grin.radius*grin.radius:
        pts.append(v_add(eye, v_scale(d, 14.0)))
        return pts
    pts.append(p0)
    v = grin.enter_refract(p0, d)
    pos, vel, inner = grin.trace(v_add(p0, v_scale(v, EPS)), v)
    pts.extend(inner[1:])
    pts.append(v_add(pos, v_scale(grin.exit_refract(pos, vel), 10.0)))
    return pts


def _gr_path(eye, d, gr):
    pts = [eye]
    b = v_len(v_cross(eye, d))
    if b > 3.0*gr.rs:
        nd, _ = gr.analytic_bend(eye, d)
        mid = v_add(eye, v_scale(d, -v_dot(eye, d)))
        pts.append(mid)
        pts.append(v_add(mid, v_scale(nd, 24.0)))
    else:
        pos, vel = eye, d
        for i in range(150):
            r = v_len(pos)
            if r < gr.rs*1.02:
                break
            if r > 45.0 and v_dot(pos, vel) > 0.0:
                break
            dt = min(0.9, max(0.012, 0.075*r))
            pos, vel = rk4_step(pos, vel, dt, gr.accel)
            vel = v_norm(vel)
            if i % 6 == 0:
                pts.append(pos)
        pts.append(pos)
        if v_len(pos) >= gr.rs*1.02:
            pts.append(v_add(pos, v_scale(vel, 12.0)))
    return pts


def _render_trace(kind, width, height, params, progress, cancelled, buf):
    """外部观察视角：把光线路径与物体线框投影成 2D 示意。"""
    for y in range(height):
        if cancelled and cancelled():
            return None
        row = y*width*3
        gy = (y % 48 == 0)
        for x in range(width):
            k = row+x*3
            if gy or x % 48 == 0:
                buf[k], buf[k+1], buf[k+2] = 18, 28, 46
            else:
                buf[k], buf[k+1], buf[k+2] = 8, 12, 22
        if progress and (y % 16 == 0 or y == height-1):
            progress(y+1, height, buf)

    eye3, target3 = (11.0, 8.0, -14.0), (0.0, 0.0, 1.0)
    basis3 = camera_basis(eye3, target3, (0.0, 1.0, 0.0), 0.0)
    focal = (height*0.5) / math.tan(math.radians(16.0))
    segs = list(_object_wire(kind, params))

    ray_col = (85, 220, 255)
    if kind == "wave":
        for yv in (-2.4, -1.2, 0.0, 1.2, 2.4):
            path = [(-6.0,yv,0.0),(0.0,yv,0.0),(0.0,yv,2.0),
                    (0.0,0.0,4.0),(0.0,-yv,6.0),(0.0,-yv,8.0)]
            segs.extend((path[i], path[i+1], ray_col) for i in range(len(path)-1))
    else:
        fov = math.radians(params.get("fov", 48.0))
        roll = math.radians(params.get("roll_deg", 0.0))
        if kind == "geometry":
            eye, scene = (0.0, 0.0, -9.0), geometry_scene(params.get("ior", 1.5))
        elif kind == "grin":
            eye, scene = (0.0, 0.0, -10.0), grin_scene(params)
        else:
            eye = (0.0, 0.0, -16.0)
            objs = params.get("scene_objects") or []
            bh = next((o for o in objs if o.get("type") == "blackhole"), None)
            scene = GR(bh.get("mass", params.get("mass", 0.55)) if bh
                       else params.get("mass", 0.55))
            bhc = tuple(bh.get("center", (0.0, 0.0, 0.0))) if bh else (0.0, 0.0, 0.0)
        basis = camera_basis(eye, target3, (0.0, 1.0, 0.0), roll)
        trace = {"geometry": lambda d: _geom_path(eye, d, scene),
                 "grin": lambda d: _grin_path(eye, d, scene),
                 "gr": lambda d: [v_add(p, bhc) for p in _gr_path(v_sub(eye, bhc), d, scene)]}[kind]
        for iy in (-0.6, -0.3, 0.0, 0.3, 0.6):
            for ix in (-0.9, -0.45, 0.0, 0.45, 0.9):
                path = trace(_dir_from_ndc(ix, iy, basis, fov))
                col = (255, 210, 90) if kind == "grin" else ray_col
                segs.extend((path[i], path[i+1], col) for i in range(len(path)-1))

    # 主相机标记（黄色小立方体 + 视线）
    if kind != "wave":
        cx, cy, cz = (0.0, 0.0, -9.0) if kind == "geometry" else (
            (0.0, 0.0, -10.0) if kind == "grin" else (0.0, 0.0, -16.0))
        d = 0.22
        vs = [(cx+sx*d, cy+sy*d, cz+sz*d)
              for sx in (-1,1) for sy in (-1,1) for sz in (-1,1)]
        edges = [(0,1),(0,2),(0,4),(1,3),(1,5),(2,3),(2,6),(3,7),(4,5),(4,6),(5,7),(6,7)]
        for a, b in edges:
            segs.append((vs[a], vs[b], (255, 205, 80)))
        segs.append(((cx, cy, cz), (0.0, 0.0, 0.0), (255, 150, 60)))

    # 当前拾取像素的单条追迹光线
    pick = params.get("pick")
    if pick and pick.get("path"):
        pth = pick["path"]
        segs.extend((pth[i], pth[i+1], (255, 240, 130)) for i in range(len(pth)-1))

    drawable = []
    for a, b, col in segs:
        pa, pb = _project(a, eye3, basis3, focal, width, height), _project(b, eye3, basis3, focal, width, height)
        if pa and pb:
            drawable.append(((pa[2]+pb[2])*0.5, pa, pb, col))
    drawable.sort(key=lambda t: -t[0])
    for _, pa, pb, col in drawable:
        _draw_line(buf, width, height, pa, pb, col)

    # 右下角小屏幕：显示当前拾取像素的颜色
    if pick:
        s = float(params.get("screen_scale", 1.0))
        sw = max(26, int(60*s))
        sh = max(18, int(44*s))
        x0, y0 = width-sw-14, height-sh-14
        col = pick.get("color", (0, 0, 0))
        for yy in range(max(0,y0), min(height, y0+sh)):
            base = yy*width*3
            for xx in range(max(0,x0), min(width, x0+sw)):
                k = base+xx*3
                buf[k], buf[k+1], buf[k+2] = col
        edge = (225, 232, 242)
        _draw_line(buf, width, height, (x0, y0), (x0+sw, y0), edge, 1)
        _draw_line(buf, width, height, (x0, y0+sh), (x0+sw, y0+sh), edge, 1)
        _draw_line(buf, width, height, (x0, y0), (x0, y0+sh), edge, 1)
        _draw_line(buf, width, height, (x0+sw, y0), (x0+sw, y0+sh), edge, 1)
    if progress:
        progress(height, height, buf)
    return buf


# ---------------- 渲染主循环 ----------------
def render(scene_kind, width, height, params, progress=None, cancelled=None):
    """
    scene_kind: 'geometry' / 'gr' / 'wave'
    params: dict，含 ior / fov / roll_deg / mass / aperture / wave_mode / filter / cutoff
    progress(y, height, buf) 每若干行回调一次；cancelled() 返回 True 时中止。
    """
    buf = bytearray(width*height*3)

    if params.get("view_mode", "main") == "trace":
        return _render_trace(scene_kind, width, height, params, progress, cancelled, buf)
    if scene_kind == "wave":
        return _render_wave(width, height, params, progress, cancelled, buf)

    fov = math.radians(params.get("fov", 48.0))
    roll = math.radians(params.get("roll_deg", 0.0))
    cam = params.get("camera") or {}
    default_eye = {"geometry": (0.0, 0.0, -9.0),
                   "grin": (0.0, 0.0, -10.0)}.get(scene_kind, (0.0, 0.0, -16.0))
    eye = tuple(cam.get("eye", default_eye))
    target = tuple(cam.get("target", (0.0, 0.0, 0.0)))
    objs = params.get("scene_objects") or []
    bh = next((o for o in objs if o.get("type") == "blackhole"), None)
    bh_c = tuple(bh.get("center", (0.0, 0.0, 0.0))) if bh else (0.0, 0.0, 0.0)
    if scene_kind == "geometry":
        scene = geometry_scene(params)
    elif scene_kind == "grin":
        grin = grin_scene(params)
    else:
        tm = params.get("anim_t", 0.0)
        base_m = (bh.get("mass", params.get("mass", 0.6)) if bh
                  else params.get("mass", 0.6))
        gr = GR(base_m*(1.0+0.12*math.sin(tm*1.2)) if tm else base_m)

    basis = camera_basis(eye, target, (0.0, 1.0, 0.0), roll)

    for y in range(height):
        if cancelled and cancelled():
            return None
        row = y*width*3
        for x in range(width):
            d = camera_ray(x, y, width, height, basis, fov)
            if scene_kind == "geometry":
                disp = params.get("dispersion", 0.0)
                if disp:
                    rr = _trace_geometry(eye, d, scene, 0.46, disp)
                    gg = _trace_geometry(eye, d, scene, 0.55, disp)
                    bb = _trace_geometry(eye, d, scene, 0.66, disp)
                    c = (rr[0], gg[1], bb[2])
                else:
                    c = _trace_geometry(eye, d, scene)
            elif scene_kind == "grin":
                c = _trace_grin(eye, d, grin)
            else:
                rel = v_sub(eye, bh_c)
                b = v_len(v_cross(rel, d))
                if b > 3.0*gr.rs:
                    nd, captured = gr.analytic_bend(rel, d)
                    c = None if captured else sky_color(nd, "grid")
                else:
                    _, vel, status = gr.trace(rel, d)
                    c = None if status == "captured" else sky_color(vel, "grid")
                if c is None:
                    c = (0.0, 0.0, 0.0)
            r, g, b = _rgb(c)
            k = row + x*3
            buf[k] = r; buf[k+1] = g; buf[k+2] = b
        if progress and (y % 8 == 0 or y == height-1):
            progress(y+1, height, buf)
    return buf


def _render_wave(width, height, params, progress, cancelled, buf):
    """波动光学：孔径 -> 频域 -> 结果。输出方形图样，居中写入画布缓冲。"""
    n = 256
    kind = params.get("aperture", "double_slit")
    mode = params.get("wave_mode", "fraunhofer")
    mask = Wave.aperture(kind, n)

    if mode == "fresnel":
        z = 40.0 + 12.0*math.sin(params.get("anim_t", 0.0)*1.3)
        field = Wave.fresnel(mask, z=z)
    elif mode == "filter4f":
        field = Wave.filter4f(mask, params.get("filter", "low"), params.get("cutoff", 0.15))
    else:
        field = Wave.fraunhofer(mask)

    # 4f 模式并排显示 输入 | 输出
    if mode == "filter4f":
        src = [[_rgb((v, v, v)) for v in row] for row in field]
        inset = [[_rgb((abs(v), abs(v), abs(v))) for v in row] for row in mask]
        canvas = [[None]*(2*n) for _ in range(n)]
        for y in range(n):
            for x in range(n):
                canvas[y][x] = inset[y][x]
                canvas[y][n+x] = src[y][x]
        ow, oh = 2*n, n
    else:
        src = [[_rgb((v, v, v)) for v in row] for row in field]
        canvas, ow, oh = src, n, n

    # 整数倍放大并居中
    fx = max(1, width // ow)
    fy = max(1, height // oh)
    dw, dh = ow*fx, oh*fy
    ox = (width-dw)//2
    oy = (height-dh)//2
    for y in range(height):
        if cancelled and cancelled():
            return None
        row = y*width*3
        sy = (y-oy)//fy
        for x in range(width):
            k = row+x*3
            sx = (x-ox)//fx
            if 0 <= sy < oh and 0 <= sx < ow:
                c = canvas[sy][sx]
                buf[k] = c[0]; buf[k+1] = c[1]; buf[k+2] = c[2]
            else:
                buf[k] = 8; buf[k+1] = 10; buf[k+2] = 16
        if progress and (y % 16 == 0 or y == height-1):
            progress(y+1, height, buf)
    return buf


def pick_pixel(scene_kind, u, v, width, height, params, buf=None):
    """
    单像素拾取：返回该像素射线的方向角、追迹颜色和路径。
    u,v 为图像像素坐标；buf 为当前帧缓冲，波动场景直接从中取色。
    """
    fov = math.radians(params.get("fov", 48.0))
    roll = math.radians(params.get("roll_deg", 0.0))
    cam = params.get("camera") or {}
    default_eye = {"geometry": (0.0, 0.0, -9.0),
                   "grin": (0.0, 0.0, -10.0)}.get(scene_kind, (0.0, 0.0, -16.0))
    eye = tuple(cam.get("eye", default_eye))
    target = tuple(cam.get("target", (0.0, 0.0, 0.0)))
    basis = camera_basis(eye, target, (0.0, 1.0, 0.0), roll)
    px = max(0, min(width-1, int(u)))
    py = max(0, min(height-1, int(v)))
    d = camera_ray(px, py, width, height, basis, fov)
    yaw, pitch = direction_to_euler(d)
    out = {"direction": d, "yaw_deg": math.degrees(yaw), "pitch_deg": math.degrees(pitch),
           "pixel": (px, py), "color": (0, 0, 0), "path": [eye]}

    if scene_kind == "geometry":
        scene = geometry_scene(params)
        disp = params.get("dispersion", 0.0)
        if disp:
            rr = _trace_geometry(eye, d, scene, 0.46, disp)
            gg = _trace_geometry(eye, d, scene, 0.55, disp)
            bb = _trace_geometry(eye, d, scene, 0.66, disp)
            out["color"] = _rgb((rr[0], gg[1], bb[2]))
        else:
            out["color"] = _rgb(_trace_geometry(eye, d, scene))
        out["path"] = _geom_path(eye, d, scene)
    elif scene_kind == "grin":
        grin = grin_scene(params)
        out["color"] = _rgb(_trace_grin(eye, d, grin))
        out["path"] = _grin_path(eye, d, grin)
    elif scene_kind == "gr":
        objs = params.get("scene_objects") or []
        bh = next((o for o in objs if o.get("type") == "blackhole"), None)
        bh_c = tuple(bh.get("center", (0.0, 0.0, 0.0))) if bh else (0.0, 0.0, 0.0)
        tm = params.get("anim_t", 0.0)
        base = (bh.get("mass", params.get("mass", 0.6)) if bh
                else params.get("mass", 0.6))
        gr = GR(base*(1.0+0.12*math.sin(tm*1.2)) if tm else base)
        rel = v_sub(eye, bh_c)
        b = v_len(v_cross(rel, d))
        if b > 3.0*gr.rs:
            nd, cap = gr.analytic_bend(rel, d)
            out["color"] = (0, 0, 0) if cap else _rgb(sky_color(nd, "grid"))
        else:
            _, vel, status = gr.trace(rel, d)
            out["color"] = (0, 0, 0) if status == "captured" else _rgb(sky_color(vel, "grid"))
        path = _gr_path(rel, d, gr)
        out["path"] = [v_add(p, bh_c) for p in path] if bh_c != (0, 0, 0) else path
    else:
        if buf is not None:
            k = (py*width+px)*3
            out["color"] = (buf[k], buf[k+1], buf[k+2])
    return out
