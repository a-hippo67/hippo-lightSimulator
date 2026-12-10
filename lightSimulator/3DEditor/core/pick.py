"""
pick.py — 射线拾取。

先把射线变换到对象局部空间，避免逐顶点做世界变换；
先用包围盒做粗剔除，再逐三角形求交。
"""

from .math3d import (Vec3, Ray, mat4_inverse, mat4_mul_point, mat4_mul_dir,
                     ray_aabb, ray_triangle, mat4_translate, mat4_scale,
                     mat4_from_quat, mat4_mul, IDENTITY4)


def pick_object(scene, ray, only_mesh=True):
    """
    返回 (obj, t, world_point, face_normal, face_index)，未命中返回 None。
    """
    best = None
    best_t = 1e18
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is None:
            continue
        if only_mesh and obj.kind != "mesh":
            continue
        inv = mat4_inverse(obj.world)
        o = mat4_mul_point(inv, ray.origin)
        o = Vec3(o[0], o[1], o[2])
        d = mat4_mul_dir(inv, ray.dir)
        if d.length_sq() < 1e-12:
            continue
        local_ray = Ray(o, d)
        if ray_aabb(local_ray, obj.mesh.aabb()) is None:
            continue
        mesh = obj.mesh
        vs = mesh.verts
        for fi, f in enumerate(mesh.faces):
            hit = ray_triangle(local_ray, vs[f.i0], vs[f.i1], vs[f.i2])
            if hit is None:
                continue
            t = hit[0]
            # 局部空间的 t 与世界空间不同（缩放影响），用世界距离比较
            wp = local_ray.at(t)
            h = mat4_mul_point(obj.world, wp)
            wpt = Vec3(h[0], h[1], h[2])
            wt = (wpt - ray.origin).length()
            if wt < best_t:
                best_t = wt
                n = d.length()
                best = (obj, wt, wpt, f.n.copy(), fi)
    return best


def pick_object_any(scene, ray):
    """包含灯光/相机等非网格对象的拾取（用包围球代理）。"""
    hit = pick_object(scene, ray, only_mesh=True)
    best_d = hit[1] if hit else 1e18
    best = hit
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is not None:
            continue
        if obj.kind not in ("light", "camera", "empty"):
            continue
        c = obj.world_position()
        v = c - ray.origin
        t = v.dot(ray.dir)
        if t <= 0.0 or t > best_d:
            continue
        closest = ray.origin + ray.dir * t
        if (closest - c).length() < 0.42:
            best_d = t
            best = (obj, t, c, Vec3(0.0, 1.0, 0.0), -1)
    return best


def pick_box(scene, ray):
    """只做包围盒级别的拾取（拖动大量对象时用）。"""
    best = None
    best_t = 1e18
    for obj in scene.objects.values():
        if not obj.visible or obj.mesh is None:
            continue
        box = obj.world_aabb()
        t = ray_aabb(ray, box)
        if t is not None and t < best_t:
            best_t = t
            best = (obj, t, ray.at(t))
    return best


def screen_ray(camera, sx, sy, w, h):
    return camera.screen_to_ray(sx, sy, w, h)
