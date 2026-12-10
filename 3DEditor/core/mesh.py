"""
mesh.py — 网格数据与几何图元。

Mesh 用索引三角形表示：verts 是顶点表，faces 是顶点索引三元组。
顶点法线可选（存在时用 Gouraud 平滑着色，否则用面法线做 flat 着色）。
所有图元都是参数化生成，不加载外部模型，保证零依赖。
"""

import math
import struct

from .math3d import (Vec3, AABB, normalize, cross, dot, EPS, TAU)


class Face(object):
    """三角形。i0/i1/i2 为顶点索引；n 为面法线（单位向量）。"""
    __slots__ = ("i0", "i1", "i2", "n")

    def __init__(self, i0, i1, i2, n=None):
        self.i0 = i0
        self.i1 = i1
        self.i2 = i2
        self.n = n if n is not None else Vec3(0.0, 1.0, 0.0)

    def indices(self):
        return (self.i0, self.i1, self.i2)

    def __repr__(self):
        return "Face(%d,%d,%d)" % (self.i0, self.i1, self.i2)


class Mesh(object):
    """三角网格。构造后调用 build() 计算法线与包围盒。"""

    def __init__(self, name="mesh"):
        self.name = name
        self.verts = []
        self.vnormals = []       # 与 verts 等长的顶点法线，空表示用面法线
        self.faces = []
        self._aabb = None
        self._edge_cache = None

    # ---------------------------------------------------------- 构造
    def add_vert(self, p):
        self.verts.append(Vec3.of(p))
        return len(self.verts) - 1

    def add_face(self, a, b, c):
        self.faces.append(Face(a, b, c))

    def add_quad(self, a, b, c, d):
        self.faces.append(Face(a, b, c))
        self.faces.append(Face(a, c, d))

    # ---------------------------------------------------------- 计算
    def build(self, smooth=False):
        """计算面法线、可选的顶点法线、包围盒。"""
        vs = self.verts
        for f in self.faces:
            a = vs[f.i0]
            b = vs[f.i1]
            c = vs[f.i2]
            n = cross(b - a, c - a)
            L = n.length()
            f.n = n / L if L > 1e-12 else Vec3(0.0, 1.0, 0.0)
        if smooth:
            acc = [Vec3(0.0, 0.0, 0.0) for _ in vs]
            for f in self.faces:
                acc[f.i0] = acc[f.i0] + f.n
                acc[f.i1] = acc[f.i1] + f.n
                acc[f.i2] = acc[f.i2] + f.n
            self.vnormals = [a.normalized() if a.length_sq() > 1e-12
                             else Vec3(0.0, 1.0, 0.0) for a in acc]
        else:
            self.vnormals = []
        self._aabb = None
        self._edge_cache = None
        return self

    def aabb(self):
        if self._aabb is None:
            b = AABB()
            for v in self.verts:
                b.add(v)
            self._aabb = b
        return self._aabb

    def edges(self):
        """去重边表，线框绘制用。"""
        if self._edge_cache is None:
            seen = set()
            out = []
            for f in self.faces:
                for a, b in ((f.i0, f.i1), (f.i1, f.i2), (f.i2, f.i0)):
                    k = (a, b) if a < b else (b, a)
                    if k not in seen:
                        seen.add(k)
                        out.append(k)
            self._edge_cache = out
        return self._edge_cache

    def tri_count(self):
        return len(self.faces)

    def vertex_count(self):
        return len(self.verts)

    def copy(self):
        m = Mesh(self.name)
        m.verts = [v.copy() for v in self.verts]
        m.vnormals = [n.copy() for n in self.vnormals]
        m.faces = [Face(f.i0, f.i1, f.i2, f.n.copy()) for f in self.faces]
        return m

    def translated(self, offset):
        o = Vec3.of(offset)
        m = self.copy()
        m.verts = [v + o for v in m.verts]
        m._aabb = None
        return m

    def transformed(self, fn):
        """fn(Vec3) -> Vec3，对每个顶点施加变换（烘焙用）。"""
        m = self.copy()
        m.verts = [fn(v) for v in m.verts]
        m.build(smooth=bool(m.vnormals))
        return m

    def recompute_normals(self):
        self.build(smooth=bool(self.vnormals))
        return self

    def flip(self):
        self.faces = [Face(f.i0, f.i2, f.i1) for f in self.faces]
        self.build(smooth=bool(self.vnormals))
        return self

    # ---------------------------------------------------------- 序列化
    def to_dict(self):
        d = {"name": self.name,
             "verts": [v.to_tuple() for v in self.verts],
             "faces": [list(f.indices()) for f in self.faces]}
        if self.vnormals:
            d["vnormals"] = [n.to_tuple() for n in self.vnormals]
        return d

    @staticmethod
    def from_dict(d):
        m = Mesh(d.get("name", "mesh"))
        m.verts = [Vec3.of(v) for v in d.get("verts", [])]
        m.faces = [Face(*f) for f in d.get("faces", [])]
        if d.get("vnormals"):
            m.vnormals = [Vec3.of(n) for n in d["vnormals"]]
        m.build(smooth=bool(m.vnormals))
        return m


# ================================================================ 图元生成

def make_cube(size=1.0, segments=1):
    """边长 size 的立方体，中心在原点。"""
    m = Mesh("cube")
    h = size * 0.5
    if segments <= 1:
        pts = [(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
               (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h)]
        for p in pts:
            m.add_vert(p)
        m.add_quad(0, 3, 2, 1)   # -Z
        m.add_quad(4, 5, 6, 7)   # +Z
        m.add_quad(0, 1, 5, 4)   # -Y
        m.add_quad(3, 7, 6, 2)   # +Y
        m.add_quad(0, 4, 7, 3)   # -X
        m.add_quad(1, 2, 6, 5)   # +X
        return m.build()
    # 细分立方体（每面 segments×segments 格），用于地形/形变
    n = segments
    faces_def = [
        ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
        ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
        ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
        ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
        ((0, 0, 1), (1, 0, 0), (0, 1, 0)),
        ((0, 0, -1), (0, 1, 0), (1, 0, 0)),
    ]
    for normal, ua, va in faces_def:
        base = len(m.verts)
        nv = Vec3.of(normal)
        uv = Vec3.of(ua)
        vv = Vec3.of(va)
        for j in range(n + 1):
            for i in range(n + 1):
                fu = (i / n) * 2.0 - 1.0
                fv = (j / n) * 2.0 - 1.0
                p = nv * h + uv * (fu * h) + vv * (fv * h)
                m.add_vert(p)
        for j in range(n):
            for i in range(n):
                a = base + j * (n + 1) + i
                b = a + 1
                c = a + (n + 1) + 1
                d = a + (n + 1)
                m.add_quad(a, b, c, d)
    return m.build()


def make_sphere(radius=1.0, segments=24, rings=16):
    """UV 球。segments 为经线数，rings 为纬线数。"""
    m = Mesh("sphere")
    r = radius
    seg = max(3, int(segments))
    rng = max(2, int(rings))
    # 极点
    top = m.add_vert((0.0, r, 0.0))
    grid = []
    for j in range(1, rng):
        phi = math.pi * j / rng
        y = math.cos(phi) * r
        rr = math.sin(phi) * r
        row = []
        for i in range(seg):
            th = TAU * i / seg
            row.append(m.add_vert((rr * math.cos(th), y, rr * math.sin(th))))
        grid.append(row)
    bot = m.add_vert((0.0, -r, 0.0))
    # 顶盖
    for i in range(seg):
        a = grid[0][i]
        b = grid[0][(i + 1) % seg]
        m.add_face(top, b, a)
    # 中间带
    for j in range(len(grid) - 1):
        r0 = grid[j]
        r1 = grid[j + 1]
        for i in range(seg):
            i2 = (i + 1) % seg
            m.add_quad(r0[i], r0[i2], r1[i2], r1[i])
    # 底盖
    last = grid[-1]
    for i in range(seg):
        a = last[i]
        b = last[(i + 1) % seg]
        m.add_face(bot, a, b)
    return m.build(smooth=True)


def make_cylinder(radius=1.0, height=2.0, segments=24, caps=True):
    m = Mesh("cylinder")
    seg = max(3, int(segments))
    hh = height * 0.5
    top_ring = []
    bot_ring = []
    for i in range(seg):
        th = TAU * i / seg
        x = math.cos(th) * radius
        z = math.sin(th) * radius
        top_ring.append(m.add_vert((x, hh, z)))
        bot_ring.append(m.add_vert((x, -hh, z)))
    for i in range(seg):
        i2 = (i + 1) % seg
        m.add_quad(bot_ring[i], bot_ring[i2], top_ring[i2], top_ring[i])
    if caps:
        ct = m.add_vert((0.0, hh, 0.0))
        cb = m.add_vert((0.0, -hh, 0.0))
        for i in range(seg):
            i2 = (i + 1) % seg
            m.add_face(ct, top_ring[i], top_ring[i2])
            m.add_face(cb, bot_ring[i2], bot_ring[i])
    return m.build(smooth=True)


def make_cone(radius=1.0, height=2.0, segments=24):
    m = Mesh("cone")
    seg = max(3, int(segments))
    hh = height * 0.5
    apex = m.add_vert((0.0, hh, 0.0))
    ring = []
    for i in range(seg):
        th = TAU * i / seg
        ring.append(m.add_vert((math.cos(th) * radius, -hh,
                                math.sin(th) * radius)))
    c = m.add_vert((0.0, -hh, 0.0))
    for i in range(seg):
        i2 = (i + 1) % seg
        m.add_face(apex, ring[i], ring[i2])
        m.add_face(c, ring[i2], ring[i])
    return m.build(smooth=True)


def make_torus(major=1.0, minor=0.32, seg_major=28, seg_minor=12):
    m = Mesh("torus")
    sm = max(3, int(seg_major))
    sn = max(3, int(seg_minor))
    grid = []
    for i in range(sm):
        u = TAU * i / sm
        cu, su = math.cos(u), math.sin(u)
        row = []
        for j in range(sn):
            v = TAU * j / sn
            cv, sv = math.cos(v), math.sin(v)
            x = (major + minor * cv) * cu
            z = (major + minor * cv) * su
            y = minor * sv
            row.append(m.add_vert((x, y, z)))
        grid.append(row)
    for i in range(sm):
        i2 = (i + 1) % sm
        for j in range(sn):
            j2 = (j + 1) % sn
            m.add_quad(grid[i][j], grid[i2][j], grid[i2][j2], grid[i][j2])
    return m.build(smooth=True)


def make_plane(size=1.0, segments=1):
    m = Mesh("plane")
    h = size * 0.5
    n = max(1, int(segments))
    base = 0
    for j in range(n + 1):
        for i in range(n + 1):
            m.add_vert((-h + size * i / n, 0.0, -h + size * j / n))
    for j in range(n):
        for i in range(n):
            a = base + j * (n + 1) + i
            b = a + 1
            c = a + (n + 1) + 1
            d = a + (n + 1)
            m.add_quad(a, d, c, b)
    return m.build()


def make_capsule(radius=0.7, height=2.0, segments=20, rings=10):
    """胶囊：圆柱 + 两个半球。"""
    m = Mesh("capsule")
    seg = max(4, int(segments))
    rng = max(3, int(rings))
    hh = max(0.0, height * 0.5 - radius)
    top_c = m.add_vert((0.0, hh + radius, 0.0))
    bot_c = m.add_vert((0.0, -hh - radius, 0.0))
    rows = []
    # 上半球
    for j in range(1, rng + 1):
        phi = (math.pi * 0.5) * j / rng
        y = hh + math.cos(phi) * radius
        rr = math.sin(phi) * radius
        rows.append([m.add_vert((rr * math.cos(TAU * i / seg), y,
                                 rr * math.sin(TAU * i / seg)))
                     for i in range(seg)])
    # 下半球
    for j in range(1, rng):
        phi = math.pi * 0.5 + (math.pi * 0.5) * j / rng
        y = -hh + math.cos(phi) * radius
        rr = math.sin(phi) * radius
        rows.append([m.add_vert((rr * math.cos(TAU * i / seg), y,
                                 rr * math.sin(TAU * i / seg)))
                     for i in range(seg)])
    for i in range(seg):
        m.add_face(top_c, rows[0][(i + 1) % seg], rows[0][i])
    for j in range(len(rows) - 1):
        for i in range(seg):
            i2 = (i + 1) % seg
            m.add_quad(rows[j][i], rows[j][i2], rows[j + 1][i2], rows[j + 1][i])
    for i in range(seg):
        m.add_face(bot_c, rows[-1][i], rows[-1][(i + 1) % seg])
    return m.build(smooth=True)


def make_pyramid(size=1.0, height=1.5):
    m = Mesh("pyramid")
    h = size * 0.5
    base = [( -h, 0.0, -h), (h, 0.0, -h), (h, 0.0, h), (-h, 0.0, h)]
    idx = [m.add_vert(p) for p in base]
    apex = m.add_vert((0.0, height, 0.0))
    for i in range(4):
        m.add_face(apex, idx[i], idx[(i + 1) % 4])
    m.add_quad(idx[3], idx[2], idx[1], idx[0])
    return m.build()


PRIMITIVES = {
    "cube": make_cube,
    "sphere": make_sphere,
    "cylinder": make_cylinder,
    "cone": make_cone,
    "torus": make_torus,
    "plane": make_plane,
    "capsule": make_capsule,
    "pyramid": make_pyramid,
}


def make_primitive(kind, **kw):
    fn = PRIMITIVES.get(kind)
    if fn is None:
        return make_cube(1.0)
    return fn(**kw)


# ================================================================ OBJ

def export_obj(objects, path, apply_transform=True):
    """
    把一组 (mesh, world_matrix, name) 导出为 OBJ。
    objects: 序列，元素为 dict(mesh=, matrix=, name=) 或 (mesh, matrix, name)。
    返回 (顶点数, 面数)。
    """
    from .math3d import mat4_mul_point
    lines = ["# 3DEditor OBJ export"]
    vcount = 0
    fcount = 0
    for item in objects:
        if isinstance(item, dict):
            mesh = item["mesh"]
            matrix = item.get("matrix")
            name = item.get("name", "object")
        else:
            mesh, matrix, name = item
        lines.append("o %s" % str(name).replace(" ", "_"))
        base = vcount
        for v in mesh.verts:
            if apply_transform and matrix is not None:
                h = mat4_mul_point(matrix, v)
                lines.append("v %.6f %.6f %.6f" % (h[0], h[1], h[2]))
            else:
                lines.append("v %.6f %.6f %.6f" % (v.x, v.y, v.z))
            vcount += 1
        for f in mesh.faces:
            lines.append("f %d %d %d" % (base + f.i0 + 1, base + f.i1 + 1,
                                         base + f.i2 + 1))
            fcount += 1
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        fp.write("\n".join(lines) + "\n")
    return vcount, fcount


def import_obj(path, name=None):
    """
    解析 OBJ：支持 v / vn / f（含 1/2 索引、负数索引、n 边形三角化）。
    忽略 mtl / 纹理。返回 Mesh。
    """
    verts = []
    faces = []
    obj_name = name
    with open(path, "r", encoding="utf-8", errors="replace") as fp:
        for raw in fp:
            line = raw.strip()
            if not line or line[0] == "#":
                continue
            parts = line.split()
            tag = parts[0]
            if tag == "v" and len(parts) >= 4:
                verts.append(Vec3(float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "o" or tag == "g":
                if obj_name is None and len(parts) > 1:
                    obj_name = parts[1]
            elif tag == "f" and len(parts) >= 4:
                idx = []
                for tok in parts[1:]:
                    k = tok.split("/")[0]
                    if not k:
                        continue
                    i = int(k)
                    idx.append(i - 1 if i > 0 else len(verts) + i)
                # 扇形三角化
                for t in range(1, len(idx) - 1):
                    faces.append((idx[0], idx[t], idx[t + 1]))
    m = Mesh(obj_name or "imported")
    m.verts = verts
    good = []
    n = len(verts)
    for a, b, c in faces:
        if 0 <= a < n and 0 <= b < n and 0 <= c < n and a != b and b != c and a != c:
            good.append(Face(a, b, c))
    m.faces = good
    return m.build()


# ================================================================ STL 导出

def export_stl(objects, path, name="3DEditor"):
    """二进制 STL。objects 元素同 export_obj。"""
    from .math3d import mat4_mul_point
    tris = []
    for item in objects:
        if isinstance(item, dict):
            mesh, matrix = item["mesh"], item.get("matrix")
        else:
            mesh, matrix, _ = item
        vs = mesh.verts
        if matrix is not None:
            pts = []
            for v in vs:
                h = mat4_mul_point(matrix, v)
                pts.append((h[0], h[1], h[2]))
        else:
            pts = [(v.x, v.y, v.z) for v in vs]
        for f in mesh.faces:
            tris.append((pts[f.i0], pts[f.i1], pts[f.i2]))
    header = name.encode("ascii", "replace")[:80]
    header = header + b"\0" * (80 - len(header))
    with open(path, "wb") as fp:
        fp.write(header)
        fp.write(struct.pack("<I", len(tris)))
        for a, b, c in tris:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            L = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            fp.write(struct.pack("<3f", nx / L, ny / L, nz / L))
            fp.write(struct.pack("<9f", a[0], a[1], a[2], b[0], b[1], b[2],
                                 c[0], c[1], c[2]))
            fp.write(b"\0\0")
    return len(tris)
