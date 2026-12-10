"""
optics_format.py - Plain-text TOML scene format shared by 3DEditor and lightSimulator.

All section names, keys and values are ASCII/English by design. A prism is a
closed 3D triangle mesh stored as point/side/surface topology:

  points   : vertex coordinates, 1-based when referenced
  sides    : edges as [point_i, point_j] (1-based point indices)
  surfaces : triangles as [side_i, side_j, side_k] (1-based side indices)

Example
-------
    [meta]
    format = "optical-scene"
    version = 1
    title = "Untitled"

    [[observer]]
    name = "camera_1"
    eye = [0.0, 0.0, -9.0]
    target = [0.0, 0.0, 0.0]
    up = [0.0, 1.0, 0.0]
    fov = 48.0
    roll = 0.0

    [[sphere]]
    name = "lens_1"
    center = [1.5, 0.55, 2.6]
    radius = 1.6
    ior = 1.52

    [[prism]]
    name = "prism_1"
    ior = 1.5
    points = [[-1.0,-1.0,-1.0], [1.0,-1.0,-1.0], ...]
    sides = [[1,2], [1,3], ...]
    surfaces = [[1,2,13], [5,6,13], ...]

    [[grin]]
    name = "grin_1"
    center = [0.0, 0.0, 1.5]
    radius = 2.0
    length = 5.0
    n0 = 1.55
    g = 0.28

    [[blackhole]]
    name = "bh_1"
    center = [0.0, 0.0, 0.0]
    mass = 0.55

Python 3.11+ has tomllib for reading. Writing uses a small deterministic
serializer so the module stays dependency-free.
"""

import io
import math

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11 fallback
    tomllib = None

FORMAT_NAME = "optical-scene"
VERSION = 1

COLLECTIONS = ("observer", "sphere", "prism", "grin", "blackhole")

_DEFAULTS = {
    "meta": {"format": FORMAT_NAME, "version": VERSION, "title": "Untitled"},
}


# ------------------------------------------------------------------ topology

def faces_to_topology(points, faces):
    """Convert 0-based triangle faces into (sides, surfaces).

    sides    : 1-based point-index pairs, insertion order deterministic.
    surfaces : 1-based side-index triplets, one per input face.
    """
    side_index = {}
    sides = []

    def edge(a, b):
        key = (a, b) if a < b else (b, a)
        if key not in side_index:
            side_index[key] = len(sides) + 1
            sides.append([key[0] + 1, key[1] + 1])
        return side_index[key]

    surfaces = []
    for f in faces:
        a, b, c = int(f[0]), int(f[1]), int(f[2])
        surfaces.append([edge(a, b), edge(b, c), edge(c, a)])
    return sides, surfaces


def topology_to_faces(sides, surfaces):
    """Convert (sides, surfaces) back into 0-based triangle faces.

    Both point and side indices in the file are 1-based. The three edges of a
    surface must share exactly three distinct endpoints, otherwise the
    surface is malformed and is skipped.
    """
    side_pts = []
    for s in sides:
        if len(s) < 2:
            side_pts.append((0, 0))
        else:
            side_pts.append((int(s[0]) - 1, int(s[1]) - 1))
    faces = []
    for surf in surfaces:
        if len(surf) < 3:
            continue
        pts = []
        ok = True
        for si in surf[:3]:
            idx = int(si) - 1
            if idx < 0 or idx >= len(side_pts):
                ok = False
                break
            pts.extend(side_pts[idx])
        verts = []
        for p in pts:
            if p not in verts:
                verts.append(p)
        if ok and len(verts) == 3:
            faces.append(verts)
    return faces


def validate(scene):
    """Return a list of human-readable problems (empty means valid)."""
    errs = []
    if not isinstance(scene, dict):
        return ["scene must be a mapping"]
    meta = scene.get("meta") or {}
    if meta.get("format", FORMAT_NAME) != FORMAT_NAME:
        errs.append("meta.format must be '%s'" % FORMAT_NAME)
    for name in COLLECTIONS:
        items = scene.get(name, [])
        if not isinstance(items, list):
            errs.append("%s must be an array" % name)
    for i, p in enumerate(scene.get("prism", [])):
        npts = len(p.get("points") or [])
        sides = p.get("sides") or []
        surfs = p.get("surfaces") or []
        if npts < 3:
            errs.append("prism[%d] needs at least 3 points" % i)
        for si, s in enumerate(sides):
            for v in s:
                if not (1 <= int(v) <= npts):
                    errs.append("prism[%d].sides[%d] point index out of range" % (i, si))
                    break
        for fi, f in enumerate(surfs):
            for si in f:
                if not (1 <= int(si) <= len(sides)):
                    errs.append("prism[%d].surfaces[%d] side index out of range" % (i, fi))
                    break
        faces = topology_to_faces(sides, surfs)
        if len(faces) != len(surfs):
            errs.append("prism[%d] has malformed surfaces" % i)
    return errs


# ------------------------------------------------------------------ serializing

def _scalar(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        esc = v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return '"%s"' % esc
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return "0.0"
        return repr(float(v))
    return '"%s"' % str(v)


def _value(v, indent=0):
    if isinstance(v, (list, tuple)):
        if not v:
            return "[]"
        if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return "[" + ", ".join(_scalar(x) for x in v) + "]"
        parts = []
        for x in v:
            if isinstance(x, (list, tuple)):
                parts.append("  " * (indent + 1) + _value(x, indent + 1))
            else:
                parts.append("  " * (indent + 1) + _scalar(x))
        return "[\n" + ",\n".join(parts) + "\n" + "  " * indent + "]"
    return _scalar(v)


def dumps(scene):
    """Serialize a scene dict to deterministic, readable TOML text."""
    errs = validate(scene)
    if errs:
        raise ValueError("; ".join(errs))
    out = []
    out.append("# optical scene - generated by optics_format.py")
    out.append("")
    meta = dict(_DEFAULTS["meta"])
    meta.update(scene.get("meta") or {})
    meta.setdefault("format", FORMAT_NAME)
    meta.setdefault("version", VERSION)
    out.append("[meta]")
    for k in ("format", "version", "title"):
        out.append("%s = %s" % (k, _scalar(meta.get(k))))
    out.append("")

    for name in COLLECTIONS:
        items = scene.get(name) or []
        for item in items:
            out.append("[[%s]]" % name)
            for key, val in item.items():
                out.append("%s = %s" % (key, _value(val)))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def save(scene, path):
    with io.open(path, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(dumps(scene))
    return path


# ------------------------------------------------------------------ parsing

def loads(text):
    if tomllib is None:  # pragma: no cover
        raise RuntimeError("tomllib unavailable; need Python 3.11+")
    raw = tomllib.loads(text)
    scene = {}
    meta = dict(_DEFAULTS["meta"])
    meta.update(raw.get("meta") or {})
    scene["meta"] = meta
    for name in COLLECTIONS:
        items = raw.get(name) or []
        if isinstance(items, dict):
            items = [items]
        scene[name] = items
    return scene


def load(path):
    with io.open(path, "rb") as fp:
        return loads(fp.read().decode("utf-8"))


# ------------------------------------------------------------------ defaults

def default_scene():
    """A compact scene with one lens and one triangular prism."""
    pts = [[-4.6, -2.4, -2.0], [-2.75, 2.5, -2.0], [-5.4, 2.4, -2.0],
           [-4.6, -2.4, 2.0], [-2.75, 2.5, 2.0], [-5.4, 2.4, 2.0]]
    faces = [[0, 2, 1], [3, 4, 5], [0, 1, 4], [0, 4, 3],
             [1, 2, 5], [1, 5, 4], [2, 0, 3], [2, 3, 5]]
    sides, surfaces = faces_to_topology(pts, faces)
    return {
        "meta": {"format": FORMAT_NAME, "version": VERSION,
                 "title": "Default Optical Scene"},
        "observer": [{"name": "camera_1", "eye": [0.0, 0.0, -9.0],
                      "target": [0.0, 0.0, 0.0], "up": [0.0, 1.0, 0.0],
                      "fov": 48.0, "roll": 0.0}],
        "sphere": [
            {"name": "lens_1", "center": [1.5, 0.55, 2.6], "radius": 1.6,
             "ior": 1.52},
            {"name": "lens_2", "center": [-2.9, -1.35, 4.2], "radius": 1.05,
             "ior": 1.52},
        ],
        "prism": [{"name": "prism_1", "ior": 1.52,
                   "points": pts, "sides": sides, "surfaces": surfaces}],
        "grin": [],
        "blackhole": [],
    }


# ------------------------------------------------------------------ conversion

def to_simulator_params(scene):
    """Translate a parsed scene into lightSimulator render params."""
    obs = (scene.get("observer") or [None])[0]
    cam = {}
    params = {"scene_objects": []}
    if obs:
        cam = {"eye": obs.get("eye", [0.0, 0.0, -9.0]),
               "target": obs.get("target", [0.0, 0.0, 0.0])}
        params["fov"] = float(obs.get("fov", 48.0))
        params["roll_deg"] = float(obs.get("roll", 0.0))
    if cam:
        params["camera"] = cam

    default_ior = 1.52
    for s in scene.get("sphere", []):
        params["scene_objects"].append({
            "type": "ball",
            "center": list(s.get("center", [0.0, 0.0, 0.0])),
            "radius": float(s.get("radius", 1.0)),
            "ior": float(s.get("ior", default_ior)),
        })
    for p in scene.get("prism", []):
        params["scene_objects"].append({
            "type": "prism",
            "points": [list(v) for v in p.get("points", [])],
            "surfaces": topology_to_faces(p.get("sides", []),
                                          p.get("surfaces", [])),
            "ior": float(p.get("ior", default_ior)),
        })
    for g in scene.get("grin", []):
        params["scene_objects"].append({
            "type": "grin",
            "center": list(g.get("center", [0.0, 0.0, 1.5])),
            "radius": float(g.get("radius", 2.0)),
            "length": float(g.get("length", 5.0)),
            "n0": float(g.get("n0", 1.55)),
            "g": float(g.get("g", 0.28)),
        })
    for b in scene.get("blackhole", []):
        params["scene_objects"].append({
            "type": "blackhole",
            "center": list(b.get("center", [0.0, 0.0, 0.0])),
            "mass": float(b.get("mass", 0.55)),
        })
    return params


def from_simulator_params(params):
    """Build a scene from lightSimulator params (reverse direction)."""
    scene = {
        "meta": {"format": FORMAT_NAME, "version": VERSION,
                 "title": "Imported from lightSimulator"},
        "observer": [], "sphere": [], "prism": [], "grin": [], "blackhole": [],
    }
    cam = params.get("camera") or {}
    if cam:
        scene["observer"].append({
            "name": "camera_1",
            "eye": list(cam.get("eye", [0.0, 0.0, -9.0])),
            "target": list(cam.get("target", [0.0, 0.0, 0.0])),
            "up": [0.0, 1.0, 0.0],
            "fov": float(params.get("fov", 48.0)),
            "roll": float(params.get("roll_deg", 0.0)),
        })
    for o in params.get("scene_objects", []):
        t = o.get("type")
        if t == "ball":
            scene["sphere"].append({
                "name": "sphere_%d" % (len(scene["sphere"]) + 1),
                "center": list(o.get("center", [0, 0, 0])),
                "radius": float(o.get("radius", 1.0)),
                "ior": float(o.get("ior", 1.52)),
            })
        elif t == "prism":
            pts = [list(v) for v in o.get("points", [])]
            faces = [list(f) for f in o.get("surfaces", [])]
            if pts and faces:
                sides, surfs = faces_to_topology(pts, faces)
                scene["prism"].append({
                    "name": "prism_%d" % (len(scene["prism"]) + 1),
                    "ior": float(o.get("ior", 1.52)),
                    "points": pts, "sides": sides, "surfaces": surfs,
                })
            elif o.get("verts"):
                # legacy 2D prism: extrude to a thin 3D triangular prism
                v = o["verts"]
                pts2 = [[float(x), float(y), -1.0] for x, y in v]
                pts2 += [[float(x), float(y), 1.0] for x, y in v]
                n = len(v)
                faces2 = []
                for i in range(1, n - 1):
                    faces2.append([0, i + 1, i])
                    faces2.append([n, n + i, n + i + 1])
                for i in range(n):
                    j = (i + 1) % n
                    faces2.append([i, j, n + j])
                    faces2.append([i, n + j, n + i])
                sides, surfs = faces_to_topology(pts2, faces2)
                scene["prism"].append({
                    "name": "prism_%d" % (len(scene["prism"]) + 1),
                    "ior": float(o.get("ior", 1.52)),
                    "points": pts2, "sides": sides, "surfaces": surfs,
                })
        elif t == "grin":
            scene["grin"].append({
                "name": "grin_%d" % (len(scene["grin"]) + 1),
                "center": list(o.get("center", [0, 0, 1.5])),
                "radius": float(o.get("radius", 2.0)),
                "length": float(o.get("length", 5.0)),
                "n0": float(o.get("n0", 1.55)),
                "g": float(o.get("g", 0.28)),
            })
        elif t == "blackhole":
            scene["blackhole"].append({
                "name": "bh_%d" % (len(scene["blackhole"]) + 1),
                "center": list(o.get("center", [0, 0, 0])),
                "mass": float(o.get("mass", 0.55)),
            })
    return scene
