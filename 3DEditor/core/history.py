"""
history.py — 撤销/重做。

命令模式：每个操作记录最小差异，而不是整场景快照
（快照在几千面的场景下每步上兆，几十步就吃光内存）。
支持事务合并：一次拖动产生的几十个小变换合并成一条撤销记录。
"""

import math


class Command(object):
    label = "操作"

    def do(self, scene):
        raise NotImplementedError

    def undo(self, scene):
        raise NotImplementedError


class Composite(Command):
    def __init__(self, label, cmds):
        self.label = label
        self.cmds = cmds

    def do(self, scene):
        for c in self.cmds:
            c.do(scene)

    def undo(self, scene):
        for c in reversed(self.cmds):
            c.undo(scene)


class TransformCmd(Command):
    """变换命令。before/after 为 [(uid, (pos, quat, scale)), ...]。"""
    label = "变换"

    def __init__(self, before, after):
        self.before = before
        self.after = after

    def _apply(self, scene, data):
        for uid, (pos, quat, scale) in data:
            o = scene.get(uid)
            if o is None:
                continue
            o.position = type(o.position)(*pos)
            o.rotation = type(o.rotation)(*quat)
            o.scale = type(o.scale)(*scale)
        scene.update_transforms()

    def do(self, scene):
        self._apply(scene, self.after)

    def undo(self, scene):
        self._apply(scene, self.before)


def capture_transform(objects):
    return [(o.uid, (o.position.to_tuple(),
                     (o.rotation.w, o.rotation.x, o.rotation.y, o.rotation.z),
                     o.scale.to_tuple())) for o in objects]


class AddCmd(Command):
    label = "添加对象"

    def __init__(self, obj_dicts):
        self.obj_dicts = obj_dicts
        self.uids = [d.get("uid") for d in obj_dicts]

    def do(self, scene):
        from .scene import SceneObject
        for d in self.obj_dicts:
            o = SceneObject.from_dict(d)
            pid = d.get("parent")
            parent = scene.get(pid) if pid else None
            scene.add(o, parent)

    def undo(self, scene):
        for uid in self.uids:
            o = scene.get(uid)
            if o is not None:
                scene.remove(o)


class RemoveCmd(Command):
    label = "删除对象"

    def __init__(self, obj_dicts):
        # 必须含子树，且父级信息已写在 parent 字段里
        self.obj_dicts = obj_dicts

    def do(self, scene):
        for d in self.obj_dicts:
            o = scene.get(d["uid"])
            if o is not None:
                scene.remove(o)

    def undo(self, scene):
        from .scene import SceneObject
        # 先按原 parent 顺序重建
        for d in self.obj_dicts:
            if scene.get(d["uid"]) is not None:
                continue
            o = SceneObject.from_dict(d)
            pid = d.get("parent")
            parent = scene.get(pid) if pid else None
            scene.add(o, parent)


def collect_subtree_dicts(scene, obj):
    """收集对象及全部子孙的序列化数据（删除前调用）。"""
    out = [obj.to_dict()]
    for ch in scene.descendants(obj):
        out.append(ch.to_dict())
    return out


class MaterialCmd(Command):
    label = "修改材质"

    def __init__(self, uid, before, after):
        self.uid = uid
        self.before = before
        self.after = after

    def _apply(self, scene, d):
        o = scene.get(self.uid)
        if o is None:
            return
        from .scene import Material
        o.material = Material.from_dict(d)

    def do(self, scene):
        self._apply(scene, self.after)

    def undo(self, scene):
        self._apply(scene, self.before)


class PropCmd(Command):
    """通用属性：obj.<attr> = value。attr 支持 'meta.xxx'。"""
    label = "修改属性"

    def __init__(self, uids, attr, before, after, label=None):
        self.uids = uids if isinstance(uids, (list, tuple)) else [uids]
        self.attr = attr
        self.before = before
        self.after = after
        if label:
            self.label = label

    def _set(self, scene, value):
        for uid in self.uids:
            o = scene.get(uid)
            if o is None:
                continue
            if self.attr.startswith("meta."):
                key = self.attr[5:]
                o.meta[key] = value
            else:
                setattr(o, self.attr, value)
        scene.update_transforms()
        scene.invalidate_lights()

    def do(self, scene):
        self._set(scene, self.after)

    def undo(self, scene):
        self._set(scene, self.before)


class RenameCmd(Command):
    label = "重命名"

    def __init__(self, uid, old, new):
        self.uid = uid
        self.old = old
        self.new = new

    def do(self, scene):
        o = scene.get(self.uid)
        if o:
            o.name = self.new

    def undo(self, scene):
        o = scene.get(self.uid)
        if o:
            o.name = self.old


class ParentCmd(Command):
    label = "调整层级"

    def __init__(self, uid, old_parent, new_parent):
        self.uid = uid
        self.old_parent = old_parent
        self.new_parent = new_parent

    def do(self, scene):
        c = scene.get(self.uid)
        p = scene.get(self.new_parent) if self.new_parent else None
        if c:
            scene.set_parent(c, p, keep_world=True)

    def undo(self, scene):
        c = scene.get(self.uid)
        p = scene.get(self.old_parent) if self.old_parent else None
        if c:
            scene.set_parent(c, p, keep_world=True)


class SceneSwapCmd(Command):
    """整场景替换（新建/打开文件时用）。"""
    label = "载入场景"

    def __init__(self, before_dict, after_dict):
        self.before = before_dict
        self.after = after_dict

    def do(self, scene):
        self._load(scene, self.after)

    def undo(self, scene):
        self._load(scene, self.before)

    @staticmethod
    def _load(scene, d):
        from .scene import Scene, SceneObject
        for uid in list(scene.objects.keys()):
            scene.remove(scene.get(uid))
        scene.objects = {}
        scene.roots = []
        scene.selection = []
        scene.active_uid = None
        for od in d.get("objects", []):
            o = SceneObject.from_dict(od)
            scene.objects[o.uid] = o
        for od in d.get("objects", []):
            o = scene.objects.get(od.get("uid"))
            pid = od.get("parent")
            if o is not None and pid and pid in scene.objects:
                o.parent = scene.objects[pid]
                o.parent.children.append(o)
        scene.roots = [scene.objects[u] for u in d.get("roots", [])
                       if u in scene.objects and scene.objects[u].parent is None]
        scene.name = d.get("name", "未命名场景")
        scene.update_transforms()
        scene.invalidate_lights()


class History(object):
    """命令栈。limit 为最大步数，超出丢弃最老的。"""

    def __init__(self, scene, limit=120):
        self.scene = scene
        self.limit = limit
        self.undo_stack = []
        self.redo_stack = []
        self._tx_label = None
        self._tx_cmds = []
        self._tx_depth = 0
        self._snap_objs = None
        self._snap_before = []
        self._snap_label = ""
        self.on_change = None

    # ---------------------------------------------------------- 事务
    def begin(self, label="操作"):
        if self._tx_depth == 0:
            self._tx_label = label
            self._tx_cmds = []
        self._tx_depth += 1

    def commit(self):
        if self._tx_depth <= 0:
            return
        self._tx_depth -= 1
        if self._tx_depth > 0:
            return
        cmds = self._tx_cmds
        self._tx_cmds = []
        if not cmds:
            return
        if len(cmds) == 1:
            cmd = cmds[0]
        else:
            cmd = Composite(self._tx_label, cmds)
        self._push(cmd)

    def abort(self):
        self._tx_depth = 0
        self._tx_cmds = []
        self._tx_label = None

    @property
    def in_tx(self):
        return self._tx_depth > 0

    # ---------------------------------------------------------- 快照事务
    def begin_transform(self, objects, label="变换"):
        """
        记录若干对象的变换前状态。UI 拖动时：按下 begin_transform，
        松手 commit_transform，中间随便改 position/rotation/scale，
        提交时自动 diff 出一条 TransformCmd。
        """
        objs = [o for o in objects if o is not None]
        self._snap_objs = objs
        self._snap_label = label
        self._snap_before = capture_transform(objs) if objs else []
        return len(self._snap_before)

    def commit_transform(self):
        objs = getattr(self, "_snap_objs", None)
        if not objs:
            return False
        after = capture_transform(objs)
        before = self._snap_before
        self._snap_objs = None
        self._snap_before = []
        if after == before:
            return False
        self.record(TransformCmd(before, after), execute=False)
        return True

    def abort_transform(self):
        self._snap_objs = None
        self._snap_before = []

    # ---------------------------------------------------------- 记录
    def record(self, cmd, execute=True):
        if execute:
            cmd.do(self.scene)
        if self.in_tx:
            self._tx_cmds.append(cmd)
        else:
            self._push(cmd)

    def _push(self, cmd):
        self.undo_stack.append(cmd)
        if len(self.undo_stack) > self.limit:
            self.undo_stack.pop(0)
        self.redo_stack = []
        self._notify()

    # ---------------------------------------------------------- 执行
    def undo(self):
        if not self.undo_stack:
            return False
        cmd = self.undo_stack.pop()
        cmd.undo(self.scene)
        self.redo_stack.append(cmd)
        self._notify()
        return True

    def redo(self):
        if not self.redo_stack:
            return False
        cmd = self.redo_stack.pop()
        cmd.do(self.scene)
        self.undo_stack.append(cmd)
        self._notify()
        return True

    def can_undo(self):
        return bool(self.undo_stack)

    def can_redo(self):
        return bool(self.redo_stack)

    def undo_label(self):
        return self.undo_stack[-1].label if self.undo_stack else ""

    def redo_label(self):
        return self.redo_stack[-1].label if self.redo_stack else ""

    def clear(self):
        self.undo_stack = []
        self.redo_stack = []
        self._notify()

    def _notify(self):
        if self.on_change:
            self.on_change()
