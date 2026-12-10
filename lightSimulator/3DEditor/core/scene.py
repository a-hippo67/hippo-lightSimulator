"""
scene.py — 场景图：对象、层级变换、材质、灯光、序列化。

对象用 uid 标识，父子关系靠 parent/children 双向记录。
每次窗口变更调用 update_transforms() 全量递归重算世界矩阵：
对象数量在几百量级，全量重算比维护脏标记更不容易出错。

坐标：对象局部变换为 T*R*S，世界矩阵 = 父世界矩阵 * 局部矩阵。
"""

import math
import uuid

from .math3d import (Vec3, Quat, AABB, IDENTITY4, compose, mat4_mul,
                     mat4_mul_point, mat4_translate, clamp, rad, deg,
                     quat_between)
from . import mesh as meshlib


def new_uid():
    return uuid.uuid4().hex[:12]


# ================================================================ 材质

class Material(object):
    """简单 PBR 近似：漫反射 + 高光 + 自发光。"""

    __slots__ = ("base_color", "metallic", "roughness", "emissive",
                 "opacity", "wireframe", "double_sided")

    def __init__(self, base_color=(0.72, 0.74, 0.78), metallic=0.0,
                 roughness=0.45, emissive=0.0, opacity=1.0,
                 wireframe=False, double_sided=True):
        self.base_color = tuple(float(c) for c in base_color)
        self.metallic = float(metallic)
        self.roughness = float(roughness)
        self.emissive = float(emissive)
        self.opacity = float(opacity)
        self.wireframe = bool(wireframe)
        self.double_sided = bool(double_sided)

    def copy(self):
        return Material(self.base_color, self.metallic, self.roughness,
                        self.emissive, self.opacity, self.wireframe,
                        self.double_sided)

    def to_dict(self):
        return {"base_color": list(self.base_color), "metallic": self.metallic,
                "roughness": self.roughness, "emissive": self.emissive,
                "opacity": self.opacity, "wireframe": self.wireframe,
                "double_sided": self.double_sided}

    @staticmethod
    def from_dict(d):
        return Material(d.get("base_color", (0.72, 0.74, 0.78)),
                        d.get("metallic", 0.0), d.get("roughness", 0.45),
                        d.get("emissive", 0.0), d.get("opacity", 1.0),
                        d.get("wireframe", False), d.get("double_sided", True))


MATERIAL_PRESETS = {
    "默认灰": (0.72, 0.74, 0.78),
    "石墨": (0.20, 0.21, 0.24),
    "陶瓷白": (0.92, 0.92, 0.90),
    "铜": (0.78, 0.45, 0.24),
    "金": (0.95, 0.76, 0.30),
    "钢": (0.62, 0.66, 0.70),
    "橡胶黑": (0.10, 0.10, 0.11),
    "砖红": (0.62, 0.28, 0.22),
    "青瓷": (0.28, 0.62, 0.58),
    "靛蓝": (0.24, 0.34, 0.68),
    "柠檬": (0.86, 0.82, 0.24),
    "珊瑚": (0.90, 0.44, 0.42),
}


# ================================================================ 对象

OBJECT_KINDS = ("mesh", "light", "camera", "empty")


class SceneObject(object):
    """场景对象。mesh 类对象持有网格；light/camera 类只用变换。"""

    def __init__(self, name="Object", kind="mesh", mesh=None, uid=None):
        self.uid = uid or new_uid()
        self.name = name
        self.kind = kind              # mesh / light / camera / empty
        self.mesh = mesh              # Mesh 或 None
        self.material = Material()
        self.position = Vec3(0.0, 0.0, 0.0)
        self.rotation = Quat.identity()
        self.scale = Vec3(1.0, 1.0, 1.0)
        self.visible = True
        self.locked = False
        self.parent = None
        self.children = []
        self.world = IDENTITY4
        self.primitive = None         # 若由图元生成，记录类型与参数便于重建
        self.prim_params = {}
        self.meta = {}

    # ---------------------------------------------------------- 变换
    def local_matrix(self):
        return compose(self.position, self.rotation, self.scale)

    def world_aabb(self):
        if self.mesh is None:
            p = Vec3(mat4_mul_point(self.world, Vec3(0, 0, 0))[:3])
            return AABB(p - Vec3(0.25, 0.25, 0.25), p + Vec3(0.25, 0.25, 0.25))
        return self.mesh.aabb().transformed(self.world)

    def world_position(self):
        h = mat4_mul_point(self.world, Vec3(0.0, 0.0, 0.0))
        return Vec3(h[0], h[1], h[2])

    def forward(self):
        h = mat4_mul_point(self.world, Vec3(0.0, 0.0, -1.0))
        p = self.world_position()
        return (Vec3(h[0], h[1], h[2]) - p).normalized()

    def up_vector(self):
        h = mat4_mul_point(self.world, Vec3(0.0, 1.0, 0.0))
        p = self.world_position()
        return (Vec3(h[0], h[1], h[2]) - p).normalized()

    def set_from_matrix(self, m):
        from .math3d import mat4_decompose
        p, q, s = mat4_decompose(m)
        self.position = p
        self.rotation = q
        self.scale = s

    def set_euler_deg(self, ex, ey, ez):
        self.rotation = Quat.from_euler(rad(ex), rad(ey), rad(ez))

    def euler_deg(self):
        ex, ey, ez = self.rotation.to_euler()
        return deg(ex), deg(ey), deg(ez)

    # ---------------------------------------------------------- 标记
    def is_mesh(self):
        return self.kind == "mesh" and self.mesh is not None

    def label(self):
        if self.kind == "light":
            return "%s  [%s]" % (self.name, self.meta.get("light_type", "点光"))
        if self.kind == "camera":
            return "%s  [相机]" % self.name
        if self.kind == "empty":
            return "%s  [空物体]" % self.name
        tris = self.mesh.tri_count() if self.mesh else 0
        return "%s  (%d 面)" % (self.name, tris)

    # ---------------------------------------------------------- 序列化
    def to_dict(self, embed_mesh=True):
        d = {"uid": self.uid, "name": self.name, "kind": self.kind,
             "position": list(self.position),
             "rotation": [self.rotation.w, self.rotation.x,
                          self.rotation.y, self.rotation.z],
             "scale": list(self.scale),
             "visible": self.visible, "locked": self.locked,
             "material": self.material.to_dict(),
             "parent": self.parent.uid if self.parent else None,
             "primitive": self.primitive,
             "prim_params": dict(self.prim_params),
             "meta": dict(self.meta)}
        if embed_mesh and self.mesh is not None:
            d["mesh"] = self.mesh.to_dict()
        return d

    @staticmethod
    def from_dict(d):
        m = None
        if d.get("mesh"):
            m = meshlib.Mesh.from_dict(d["mesh"])
        o = SceneObject(d.get("name", "Object"), d.get("kind", "mesh"), m,
                        d.get("uid"))
        o.position = Vec3.of(d.get("position", (0, 0, 0)))
        r = d.get("rotation", [1, 0, 0, 0])
        o.rotation = Quat(r[0], r[1], r[2], r[3]).normalized()
        o.scale = Vec3.of(d.get("scale", (1, 1, 1)))
        o.visible = bool(d.get("visible", True))
        o.locked = bool(d.get("locked", False))
        o.material = Material.from_dict(d.get("material", {}))
        o.primitive = d.get("primitive")
        o.prim_params = dict(d.get("prim_params", {}))
        o.meta = dict(d.get("meta", {}))
        return o

    def __repr__(self):
        return "SceneObject(%s, %s)" % (self.name, self.uid)


# ================================================================ 场景

class Scene(object):
    """对象容器 + 层级 + 选择状态 + 灯光管理。"""

    def __init__(self):
        self.objects = {}            # uid -> SceneObject
        self.roots = []              # 顶层对象（保持顺序）
        self.selection = []          # uid 列表
        self.active_uid = None
        self.name = "未命名场景"
        self._lights = None

    # ---------------------------------------------------------- 增删
    def add(self, obj, parent=None):
        self.objects[obj.uid] = obj
        if parent is not None:
            obj.parent = parent
            parent.children.append(obj)
        else:
            obj.parent = None
            self.roots.append(obj)
        self._lights = None
        self.update_transforms()
        return obj

    def remove(self, obj):
        if isinstance(obj, str):
            obj = self.objects.get(obj)
        if obj is None:
            return False
        # 先递归移除子树
        for ch in list(obj.children):
            self.remove(ch)
        if obj.parent is not None:
            try:
                obj.parent.children.remove(obj)
            except ValueError:
                pass
            obj.parent = None
        else:
            try:
                self.roots.remove(obj)
            except ValueError:
                pass
        self.objects.pop(obj.uid, None)
        if obj.uid in self.selection:
            self.selection.remove(obj.uid)
        if self.active_uid == obj.uid:
            self.active_uid = self.selection[0] if self.selection else None
        self._lights = None
        return True

    def duplicate(self, obj):
        """深拷贝对象（含子树），名字加 .001，挂在同一父级下。"""
        if isinstance(obj, str):
            obj = self.objects.get(obj)
        if obj is None:
            return None

        def clone(src, parent):
            new = SceneObject()
            new.name = src.name + " 副本"
            new.kind = src.kind
            new.mesh = src.mesh.copy() if src.mesh else None
            new.material = src.material.copy()
            new.position = src.position.copy()
            new.rotation = src.rotation.copy()
            new.scale = src.scale.copy()
            new.visible = src.visible
            new.primitive = src.primitive
            new.prim_params = dict(src.prim_params)
            new.meta = dict(src.meta)
            self.add(new, parent)
            for ch in src.children:
                clone(ch, new)
            return new

        return clone(obj, obj.parent)

    def set_parent(self, child, parent, keep_world=True):
        """改父级。keep_world 时保持世界变换不变。"""
        if child is parent or (parent is not None and child in self.ancestors_of(parent)):
            return False
        world = child.world if keep_world else None
        if child.parent is not None:
            try:
                child.parent.children.remove(child)
            except ValueError:
                pass
        else:
            try:
                self.roots.remove(child)
            except ValueError:
                pass
        child.parent = parent
        if parent is not None:
            parent.children.append(child)
        else:
            self.roots.append(child)
        self.update_transforms()
        if keep_world and world is not None:
            from .math3d import mat4_inverse
            pm = parent.world if parent is not None else IDENTITY4
            child.set_from_matrix(mat4_mul(mat4_inverse(pm), world))
        self.update_transforms()
        return True

    def ancestors_of(self, obj):
        out = []
        p = obj.parent
        while p is not None:
            out.append(p)
            p = p.parent
        return out

    # ---------------------------------------------------------- 查询
    def get(self, uid):
        return self.objects.get(uid)

    def all_objects(self):
        return list(self.objects.values())

    def mesh_objects(self):
        return [o for o in self.objects.values() if o.is_mesh() and o.visible]

    def lights(self):
        if self._lights is None:
            self._lights = [o for o in self.objects.values()
                            if o.kind == "light" and o.visible]
        return self._lights

    def invalidate_lights(self):
        self._lights = None

    def bounds(self, only_selection=False):
        b = AABB()
        pool = ([self.objects[u] for u in self.selection if u in self.objects]
                if only_selection else self.objects.values())
        for o in pool:
            if o.mesh is not None and o.visible:
                b.union(o.world_aabb())
        return b

    def stats(self):
        tris = 0
        verts = 0
        for o in self.objects.values():
            if o.mesh is not None:
                tris += o.mesh.tri_count()
                verts += o.mesh.vertex_count()
        return {"objects": len(self.objects), "tris": tris, "verts": verts,
                "lights": len(self.lights())}

    # ---------------------------------------------------------- 变换
    def update_transforms(self):
        """全量递归重算世界矩阵。"""
        def walk(obj, parent_m):
            obj.world = mat4_mul(parent_m, obj.local_matrix())
            for ch in obj.children:
                walk(ch, obj.world)
        for r in self.roots:
            walk(r, IDENTITY4)

    def parent_matrix(self, obj):
        return obj.parent.world if obj.parent is not None else IDENTITY4

    # ---------------------------------------------------------- 选择
    def select(self, uid, additive=False):
        if uid is None:
            if not additive:
                self.selection = []
                self.active_uid = None
            return
        if additive:
            if uid in self.selection:
                self.selection.remove(uid)
                if self.active_uid == uid:
                    self.active_uid = self.selection[-1] if self.selection else None
            else:
                self.selection.append(uid)
                self.active_uid = uid
        else:
            self.selection = [uid]
            self.active_uid = uid

    def select_all(self):
        self.selection = [o.uid for o in self.roots if o.visible]
        for o in self.roots:
            for d in self.descendants(o):
                if d.visible:
                    self.selection.append(d.uid)
        self.active_uid = self.selection[0] if self.selection else None

    def clear_selection(self):
        self.selection = []
        self.active_uid = None

    def active(self):
        return self.objects.get(self.active_uid) if self.active_uid else None

    def selected_objects(self):
        return [self.objects[u] for u in self.selection if u in self.objects]

    def descendants(self, obj):
        out = []
        for ch in obj.children:
            out.append(ch)
            out.extend(self.descendants(ch))
        return out

    # ---------------------------------------------------------- 序列化
    def to_dict(self):
        return {"format": "3deditor-scene", "version": 1,
                "name": self.name,
                "objects": [o.to_dict() for o in self.objects.values()],
                "roots": [o.uid for o in self.roots],
                "active": self.active_uid}

    @staticmethod
    def from_dict(d):
        s = Scene()
        s.name = d.get("name", "未命名场景")
        # 先建对象，再连父子
        for od in d.get("objects", []):
            o = SceneObject.from_dict(od)
            s.objects[o.uid] = o
        roots = d.get("roots") or [o["uid"] for o in d.get("objects", [])
                                   if not o.get("parent")]
        for od in d.get("objects", []):
            uid = od.get("uid")
            o = s.objects.get(uid)
            pid = od.get("parent")
            if pid and pid in s.objects:
                o.parent = s.objects[pid]
                o.parent.children.append(o)
        s.roots = [s.objects[u] for u in roots if u in s.objects]
        # 修正：roots 里若混入了有父级的对象，剔除
        s.roots = [o for o in s.roots if o.parent is None]
        s.update_transforms()
        s.active_uid = d.get("active")
        if s.active_uid in s.objects:
            s.selection = [s.active_uid]
        s.invalidate_lights()
        return s


# ================================================================ 工厂

def default_material_for(kind):
    m = Material()
    if kind == "sphere":
        m.base_color = (0.78, 0.80, 0.84)
        m.roughness = 0.28
    elif kind == "torus":
        m.base_color = (0.86, 0.68, 0.36)
        m.metallic = 0.85
        m.roughness = 0.24
    elif kind == "plane":
        m.base_color = (0.55, 0.57, 0.60)
        m.roughness = 0.7
    return m


def create_primitive(kind, name=None, **kw):
    """按图元类型建对象。kw 传给生成函数。"""
    mesh = meshlib.make_primitive(kind, **kw)
    o = SceneObject(name or (kind.capitalize() + " 1"), "mesh", mesh)
    o.primitive = kind
    o.prim_params = dict(kw)
    o.material = default_material_for(kind)
    return o


def create_light(name="灯光 1", light_type="point"):
    o = SceneObject(name, "light")
    o.meta = {"light_type": light_type,
              "color": [1.0, 0.96, 0.90],
              "intensity": 1.0,
              "range": 18.0,
              "cone_deg": 45.0}
    o.position = Vec3(3.0, 6.0, 4.0)
    # 默认朝向场景原点附近。不设的话 forward 是 -Z（水平），
    # 地面法线 (0,1,0) 点乘为 0，地面会完全吃不到光。
    o.rotation = quat_between(Vec3(0.0, 0.0, -1.0), Vec3(-0.42, -0.84, -0.34))
    return o


def create_camera(name="相机 1"):
    o = SceneObject(name, "camera")
    o.meta = {"fov_deg": 45.0, "active": False}
    o.position = Vec3(0.0, 3.0, 8.0)
    o.rotation = Quat.from_euler(rad(-14.0), 0.0, 0.0)
    return o


def create_empty(name="空物体"):
    return SceneObject(name, "empty")


# ================================================================ 光学器材

def create_optic(kind, name=None, **kw):
    """创建带光学语义的器材。kind: sphere/prism/grin/blackhole/observer。

    几何体仍是可编辑的普通 mesh/camera，光学参数放 meta，导出 TOML 时读取。
    """
    if kind == "observer":
        o = create_camera(name or "观测点")
        o.meta = {"optic": "observer", "fov": kw.get("fov", 48.0),
                  "roll": kw.get("roll", 0.0)}
        o.position = Vec3.of(kw.get("eye", (0.0, 0.0, -9.0)))
        target = Vec3.of(kw.get("target", (0.0, 0.0, 0.0)))
        o.rotation = quat_between(Vec3(0.0, 0.0, -1.0),
                                  (target - o.position).normalized())
        return o

    if kind == "sphere":
        o = create_primitive("sphere", name or "球镜",
                             radius=kw.get("radius", 1.4),
                             segments=kw.get("segments", 28),
                             rings=kw.get("rings", 18))
        o.material = Material((0.72, 0.84, 0.92), 0.0, 0.12, opacity=0.55)
        o.position = Vec3.of(kw.get("center", (0.0, 0.0, 0.0)))
    elif kind == "prism":
        o = create_primitive("cube", name or "棱镜", size=kw.get("size", 2.4))
        o.material = Material((0.80, 0.86, 0.92), 0.0, 0.15, opacity=0.55)
        o.position = Vec3.of(kw.get("center", (0.0, 0.0, 0.0)))
    elif kind == "grin":
        o = create_primitive("cylinder", name or "变折射率柱",
                             radius=kw.get("radius", 2.0),
                             height=kw.get("length", 5.0), segments=32)
        o.material = Material((0.58, 0.82, 0.86), 0.0, 0.2, opacity=0.5)
        o.position = Vec3.of(kw.get("center", (0.0, 0.0, 1.5)))
        o.rotation = Quat.from_euler(rad(90.0), 0.0, 0.0)
    elif kind == "blackhole":
        o = create_empty(name or "黑洞")
        o.meta["optic"] = "blackhole"
        o.meta["mass"] = kw.get("mass", 0.55)
        o.position = Vec3.of(kw.get("center", (0.0, 0.0, 0.0)))
        return o
    else:
        raise ValueError("unknown optic kind: %s" % kind)

    params = dict(kw)
    params.setdefault("ior", 1.52)
    o.meta["optic"] = kind
    o.meta["ior"] = float(params["ior"])
    if kind == "prism":
        o.meta["ior"] = float(kw.get("ior", 1.52))
    if kind == "grin":
        o.meta["n0"] = float(kw.get("n0", 1.55))
        o.meta["g"] = float(kw.get("g", 0.28))
        o.meta["radius"] = float(kw.get("radius", 2.0))
        o.meta["length"] = float(kw.get("length", 5.0))
    return o


def default_optics_scene():
    """默认光学场景：两个球镜 + 一个棱镜 + 一个观测点。"""
    s = Scene()
    s.name = "光学场景"
    for o in (
        create_optic("sphere", "球镜 1", center=(1.5, 0.55, 2.6), radius=1.6,
                     ior=1.52),
        create_optic("sphere", "球镜 2", center=(-2.9, 1.35, 4.2), radius=1.05,
                     ior=1.52),
        create_optic("prism", "棱镜 1", center=(-3.6, 1.2, -1.0), size=2.2,
                     ior=1.55),
        create_optic("observer", "观测点 1", eye=(0.0, 1.4, -9.0),
                     target=(0.0, 0.8, 2.0)),
    ):
        s.add(o)
    s.update_transforms()
    return s


# ================================================================ 默认场景

def default_scene():
    """启动场景：三件图元 + 主光 + 补光。

    刻意不放实体地面：编辑器靠参考网格 + 投影阴影建立空间感，
    加了地面平面反而会挡视线、干扰拾取。
    """
    s = Scene()
    s.name = "默认场景"

    cube = create_primitive("cube", "立方体", size=1.6)
    cube.position = Vec3(-2.4, 0.8, 0.0)
    cube.material = Material((0.76, 0.42, 0.30), 0.05, 0.42)
    s.add(cube)

    ball = create_primitive("sphere", "球体", radius=0.9, segments=28, rings=18)
    ball.position = Vec3(0.4, 0.9, 1.2)
    ball.material = Material((0.80, 0.82, 0.86), 0.10, 0.22)
    s.add(ball)

    torus = create_primitive("torus", "圆环", major=0.95, minor=0.30)
    torus.position = Vec3(2.9, 1.05, -0.4)
    torus.rotation = Quat.from_euler(rad(64.0), 0.0, rad(18.0))
    torus.material = Material((0.92, 0.74, 0.34), 0.88, 0.20)
    s.add(torus)

    key = create_light("主光", "directional")
    key.position = Vec3(5.0, 8.0, 5.0)
    key.meta["intensity"] = 1.15
    s.add(key)

    fill = create_light("补光", "point")
    fill.position = Vec3(-5.0, 4.0, -4.0)
    fill.meta["color"] = [0.62, 0.74, 1.0]
    fill.meta["intensity"] = 0.55
    fill.meta["range"] = 22.0
    s.add(fill)

    cam = create_camera("相机 1")
    cam.position = Vec3(0.0, 3.4, 9.2)
    cam.rotation = Quat.from_euler(rad(-13.0), 0.0, 0.0)
    s.add(cam)

    s.update_transforms()
    return s
