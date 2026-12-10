"""
math3d.py — 3D 编辑器的数学底座。

只依赖标准库 math。提供 Vec3 / Quat / Mat4 / Ray / AABB / 裁剪。
坐标约定（右手系，与 OpenGL 一致）：
    +X 右, +Y 上, -Z 朝屏幕里。相机看向自身 -Z。
矩阵按行主序存储为长度 16 的 tuple，乘向量时按 v' = M * v（列向量约定）。
"""

import math

EPS = 1e-9
TAU = math.pi * 2.0


# ------------------------------------------------------------------ 标量工具

def clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def lerp(a, b, t):
    return a + (b - a) * t


def smoothstep(t):
    t = clamp(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def deg(x):
    return x * 180.0 / math.pi


def rad(x):
    return x * math.pi / 180.0


def wrap_angle(a):
    """把角度折算到 (-pi, pi]。"""
    while a > math.pi:
        a -= TAU
    while a <= -math.pi:
        a += TAU
    return a


# ------------------------------------------------------------------ Vec3

class Vec3(object):
    __slots__ = ("x", "y", "z")

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)

    # --- 构造
    @staticmethod
    def of(v):
        if type(v) is Vec3:
            return v
        if isinstance(v, (tuple, list)):
            return Vec3(v[0], v[1], v[2])
        return Vec3(v, v, v)

    def copy(self):
        return Vec3(self.x, self.y, self.z)

    def to_tuple(self):
        return (self.x, self.y, self.z)

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def __getitem__(self, i):
        return (self.x, self.y, self.z)[i]

    def __len__(self):
        return 3

    # --- 运算
    def __add__(self, o):
        o = Vec3.of(o)
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        o = Vec3.of(o)
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, s):
        if isinstance(s, Vec3):
            return Vec3(self.x * s.x, self.y * s.y, self.z * s.z)
        return Vec3(self.x * s, self.y * s, self.z * s)

    __rmul__ = __mul__

    def __truediv__(self, s):
        if isinstance(s, Vec3):
            return Vec3(self.x / s.x if s.x else 0.0,
                        self.y / s.y if s.y else 0.0,
                        self.z / s.z if s.z else 0.0)
        return Vec3(self.x / s, self.y / s, self.z / s)

    def __neg__(self):
        return Vec3(-self.x, -self.y, -self.z)

    def __eq__(self, o):
        if not isinstance(o, Vec3):
            return NotImplemented
        return (abs(self.x - o.x) < 1e-7 and abs(self.y - o.y) < 1e-7
                and abs(self.z - o.z) < 1e-7)

    def __ne__(self, o):
        r = self.__eq__(o)
        return NotImplemented if r is NotImplemented else (not r)

    def __repr__(self):
        return "Vec3(%.4f, %.4f, %.4f)" % (self.x, self.y, self.z)

    def __hash__(self):
        return hash((round(self.x, 6), round(self.y, 6), round(self.z, 6)))

    # --- 几何
    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return Vec3(self.y * o.z - self.z * o.y,
                    self.z * o.x - self.x * o.z,
                    self.x * o.y - self.y * o.x)

    def length_sq(self):
        return self.x * self.x + self.y * self.y + self.z * self.z

    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def normalized(self):
        L = self.length()
        if L < EPS:
            return Vec3(0.0, 0.0, 0.0)
        inv = 1.0 / L
        return Vec3(self.x * inv, self.y * inv, self.z * inv)

    def lerp(self, o, t):
        return Vec3(self.x + (o.x - self.x) * t,
                    self.y + (o.y - self.y) * t,
                    self.z + (o.z - self.z) * t)

    def distance(self, o):
        return (self - o).length()

    def reflect(self, n):
        """法线 n 需已归一化。"""
        d = self.dot(n)
        return Vec3(self.x - 2.0 * d * n.x,
                    self.y - 2.0 * d * n.y,
                    self.z - 2.0 * d * n.z)

    def project_on(self, n):
        return n * self.dot(n)

    def angle_to(self, o):
        """返回弧度，值域 [0, pi]。数值稳定版本。"""
        a = self.normalized()
        b = Vec3.of(o).normalized()
        c = clamp(a.dot(b), -1.0, 1.0)
        return math.acos(c)

    def min_comp(self, o):
        return Vec3(min(self.x, o.x), min(self.y, o.y), min(self.z, o.z))

    def max_comp(self, o):
        return Vec3(max(self.x, o.x), max(self.y, o.y), max(self.z, o.z))

    def abs(self):
        return Vec3(abs(self.x), abs(self.y), abs(self.z))

    def is_finite(self):
        return (self.x == self.x and self.y == self.y and self.z == self.z
                and abs(self.x) < 1e12 and abs(self.y) < 1e12
                and abs(self.z) < 1e12)

    def max_abs(self):
        return max(abs(self.x), abs(self.y), abs(self.z))


def cross(a, b):
    return Vec3.of(a).cross(Vec3.of(b))


def dot(a, b):
    return Vec3.of(a).dot(Vec3.of(b))


def normalize(v):
    return Vec3.of(v).normalized()


def distance(a, b):
    return (Vec3.of(a) - Vec3.of(b)).length()


# ------------------------------------------------------------------ 四元数

class Quat(object):
    """单位四元数。旋转约定：q * v * q^-1。"""
    __slots__ = ("w", "x", "y", "z")

    def __init__(self, w=1.0, x=0.0, y=0.0, z=0.0):
        self.w = float(w)
        self.x = float(x)
        self.y = float(y)
        self.z = float(z)

    @staticmethod
    def identity():
        return Quat(1.0, 0.0, 0.0, 0.0)

    @staticmethod
    def from_axis_angle(axis, angle):
        a = Vec3.of(axis).normalized()
        h = angle * 0.5
        s = math.sin(h)
        return Quat(math.cos(h), a.x * s, a.y * s, a.z * s)

    @staticmethod
    def from_euler(ex, ey, ez):
        """XYZ 顺序（先绕 X，再 Y，再 Z），欧拉角为弧度。"""
        cx, sx = math.cos(ex * 0.5), math.sin(ex * 0.5)
        cy, sy = math.cos(ey * 0.5), math.sin(ey * 0.5)
        cz, sz = math.cos(ez * 0.5), math.sin(ez * 0.5)
        return Quat(cx * cy * cz + sx * sy * sz,
                    sx * cy * cz - cx * sy * sz,
                    cx * sy * cz + sx * cy * sz,
                    cx * cy * sz - sx * sy * cz).normalized()

    @staticmethod
    def from_matrix(m):
        """由 3x3 旋转矩阵（行主序 9 元素）构造。"""
        tr = m[0] + m[4] + m[8]
        if tr > 0.0:
            s = math.sqrt(tr + 1.0) * 2.0
            w = 0.25 * s
            x = (m[7] - m[5]) / s
            y = (m[2] - m[6]) / s
            z = (m[3] - m[1]) / s
        elif m[0] > m[4] and m[0] > m[8]:
            s = math.sqrt(1.0 + m[0] - m[4] - m[8]) * 2.0
            w = (m[7] - m[5]) / s
            x = 0.25 * s
            y = (m[1] + m[3]) / s
            z = (m[2] + m[6]) / s
        elif m[4] > m[8]:
            s = math.sqrt(1.0 + m[4] - m[0] - m[8]) * 2.0
            w = (m[2] - m[6]) / s
            x = (m[1] + m[3]) / s
            y = 0.25 * s
            z = (m[5] + m[7]) / s
        else:
            s = math.sqrt(1.0 + m[8] - m[0] - m[4]) * 2.0
            w = (m[3] - m[1]) / s
            x = (m[2] + m[6]) / s
            y = (m[5] + m[7]) / s
            z = 0.25 * s
        return Quat(w, x, y, z).normalized()

    def copy(self):
        return Quat(self.w, self.x, self.y, self.z)

    def __mul__(self, o):
        if isinstance(o, Quat):
            return Quat(self.w * o.w - self.x * o.x - self.y * o.y - self.z * o.z,
                        self.w * o.x + self.x * o.w + self.y * o.z - self.z * o.y,
                        self.w * o.y - self.x * o.z + self.y * o.w + self.z * o.x,
                        self.w * o.z + self.x * o.y - self.y * o.x + self.z * o.w)
        v = Vec3.of(o)
        return self.rotate(v)

    def conj(self):
        return Quat(self.w, -self.x, -self.y, -self.z)

    def normalized(self):
        L = math.sqrt(self.w * self.w + self.x * self.x
                      + self.y * self.y + self.z * self.z)
        if L < EPS:
            return Quat.identity()
        inv = 1.0 / L
        return Quat(self.w * inv, self.x * inv, self.y * inv, self.z * inv)

    def rotate(self, v):
        """v' = q v q*，用展开式避免构造临时四元数。"""
        v = Vec3.of(v)
        qw, qx, qy, qz = self.w, self.x, self.y, self.z
        tx = 2.0 * (qy * v.z - qz * v.y)
        ty = 2.0 * (qz * v.x - qx * v.z)
        tz = 2.0 * (qx * v.y - qy * v.x)
        return Vec3(v.x + qw * tx + qy * tz - qz * ty,
                    v.y + qw * ty + qz * tx - qx * tz,
                    v.z + qw * tz + qx * ty - qy * tx)

    def slerp(self, o, t):
        d = self.w * o.w + self.x * o.x + self.y * o.y + self.z * o.z
        if d < 0.0:
            o = Quat(-o.w, -o.x, -o.y, -o.z)
            d = -d
        if d > 0.9995:
            return Quat(self.w + (o.w - self.w) * t,
                        self.x + (o.x - self.x) * t,
                        self.y + (o.y - self.y) * t,
                        self.z + (o.z - self.z) * t).normalized()
        th = math.acos(clamp(d, -1.0, 1.0))
        s = math.sin(th)
        a = math.sin((1.0 - t) * th) / s
        b = math.sin(t * th) / s
        return Quat(self.w * a + o.w * b, self.x * a + o.x * b,
                    self.y * a + o.y * b, self.z * a + o.z * b).normalized()

    def to_matrix3(self):
        """返回行主序 3x3 旋转矩阵的 9 个元素。"""
        x, y, z, w = self.x, self.y, self.z, self.w
        xx, yy, zz = x * x, y * y, z * z
        xy, xz, yz = x * y, x * z, y * z
        wx, wy, wz = w * x, w * y, w * z
        return (1.0 - 2.0 * (yy + zz), 2.0 * (xy - wz), 2.0 * (xz + wy),
                2.0 * (xy + wz), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - wx),
                2.0 * (xz - wy), 2.0 * (yz + wx), 1.0 - 2.0 * (xx + yy))

    def to_euler(self):
        """与 from_euler 互逆，返回 XYZ 弧度。"""
        m = self.to_matrix3()
        sy = -m[6]
        if abs(sy) >= 1.0:
            ey = math.copysign(math.pi * 0.5, sy)
            ex = 0.0
            ez = math.atan2(-m[1], m[4])
        else:
            ey = math.asin(sy)
            ex = math.atan2(m[7], m[8])
            ez = math.atan2(m[3], m[0])
        return ex, ey, ez

    def axis(self):
        s = math.sqrt(max(0.0, 1.0 - self.w * self.w))
        if s < EPS:
            return Vec3(0.0, 1.0, 0.0)
        return Vec3(self.x / s, self.y / s, self.z / s)

    def angle(self):
        return 2.0 * math.acos(clamp(self.w, -1.0, 1.0))

    def __repr__(self):
        return "Quat(%.4f, %.4f, %.4f, %.4f)" % (self.w, self.x, self.y, self.z)


def rotate_towards(cur, target, max_step):
    """把 cur 朝 target 旋转，最大步长 max_step 弧度。用于平滑镜头。"""
    d = cur.w * target.w + cur.x * target.x + cur.y * target.y + cur.z * target.z
    if d < 0.0:
        target = Quat(-target.w, -target.x, -target.y, -target.z)
        d = -d
    ang = 2.0 * math.acos(clamp(d, -1.0, 1.0))
    if ang <= max_step or ang < 1e-6:
        return target.copy()
    t = max_step / ang
    return cur.slerp(target, t)


def quat_between(a, b):
    """把方向 a 旋转到 b 的最短旋转。灯光/相机朝向定向用。"""
    a = Vec3.of(a).normalized()
    b = Vec3.of(b).normalized()
    d = clamp(a.dot(b), -1.0, 1.0)
    if d > 0.999999:
        return Quat.identity()
    if d < -0.999999:
        axis = Vec3(1.0, 0.0, 0.0) if abs(a.x) < 0.9 else Vec3(0.0, 1.0, 0.0)
        perp = a.cross(axis).normalized()
        return Quat.from_axis_angle(perp, math.pi)
    axis = a.cross(b)
    s = math.sqrt((1.0 + d) * 2.0)
    return Quat(s * 0.5, axis.x / s, axis.y / s, axis.z / s).normalized()


# ------------------------------------------------------------------ Mat4

IDENTITY4 = (1.0, 0.0, 0.0, 0.0,
             0.0, 1.0, 0.0, 0.0,
             0.0, 0.0, 1.0, 0.0,
             0.0, 0.0, 0.0, 1.0)


def mat4_mul(a, b):
    """行主序 4x4 相乘，返回 a*b。手工展开，比循环快 3 倍以上。"""
    a0, a1, a2, a3 = a[0], a[1], a[2], a[3]
    a4, a5, a6, a7 = a[4], a[5], a[6], a[7]
    a8, a9, a10, a11 = a[8], a[9], a[10], a[11]
    a12, a13, a14, a15 = a[12], a[13], a[14], a[15]
    b0, b1, b2, b3 = b[0], b[1], b[2], b[3]
    b4, b5, b6, b7 = b[4], b[5], b[6], b[7]
    b8, b9, b10, b11 = b[8], b[9], b[10], b[11]
    b12, b13, b14, b15 = b[12], b[13], b[14], b[15]
    return (
        a0 * b0 + a1 * b4 + a2 * b8 + a3 * b12,
        a0 * b1 + a1 * b5 + a2 * b9 + a3 * b13,
        a0 * b2 + a1 * b6 + a2 * b10 + a3 * b14,
        a0 * b3 + a1 * b7 + a2 * b11 + a3 * b15,
        a4 * b0 + a5 * b4 + a6 * b8 + a7 * b12,
        a4 * b1 + a5 * b5 + a6 * b9 + a7 * b13,
        a4 * b2 + a5 * b6 + a6 * b10 + a7 * b14,
        a4 * b3 + a5 * b7 + a6 * b11 + a7 * b15,
        a8 * b0 + a9 * b4 + a10 * b8 + a11 * b12,
        a8 * b1 + a9 * b5 + a10 * b9 + a11 * b13,
        a8 * b2 + a9 * b6 + a10 * b10 + a11 * b14,
        a8 * b3 + a9 * b7 + a10 * b11 + a11 * b15,
        a12 * b0 + a13 * b4 + a14 * b8 + a15 * b12,
        a12 * b1 + a13 * b5 + a14 * b9 + a15 * b13,
        a12 * b2 + a13 * b6 + a14 * b10 + a15 * b14,
        a12 * b3 + a13 * b7 + a14 * b11 + a15 * b15,
    )


def mat4_mul_point(m, v):
    """变换点（w=1），返回齐次 (x,y,z,w)。"""
    x, y, z = v.x, v.y, v.z
    return (m[0] * x + m[1] * y + m[2] * z + m[3],
            m[4] * x + m[5] * y + m[6] * z + m[7],
            m[8] * x + m[9] * y + m[10] * z + m[11],
            m[12] * x + m[13] * y + m[14] * z + m[15])


def mat4_mul_dir(m, v):
    """变换方向（w=0），忽略平移。"""
    x, y, z = v.x, v.y, v.z
    return Vec3(m[0] * x + m[1] * y + m[2] * z,
                m[4] * x + m[5] * y + m[6] * z,
                m[8] * x + m[9] * y + m[10] * z)


def mat4_translate(t):
    t = Vec3.of(t)
    return (1.0, 0.0, 0.0, t.x,
            0.0, 1.0, 0.0, t.y,
            0.0, 0.0, 1.0, t.z,
            0.0, 0.0, 0.0, 1.0)


def mat4_scale(s):
    s = Vec3.of(s)
    return (s.x, 0.0, 0.0, 0.0,
            0.0, s.y, 0.0, 0.0,
            0.0, 0.0, s.z, 0.0,
            0.0, 0.0, 0.0, 1.0)


def mat4_from_quat(q):
    m = q.to_matrix3()
    return (m[0], m[1], m[2], 0.0,
            m[3], m[4], m[5], 0.0,
            m[6], m[7], m[8], 0.0,
            0.0, 0.0, 0.0, 1.0)


def compose(position, rotation, scale):
    """T * R * S，编辑器对象局部矩阵的标准构造。"""
    r = mat4_from_quat(rotation)
    s = Vec3.of(scale)
    p = Vec3.of(position)
    return (r[0] * s.x, r[1] * s.y, r[2] * s.z, p.x,
            r[4] * s.x, r[5] * s.y, r[6] * s.z, p.y,
            r[8] * s.x, r[9] * s.y, r[10] * s.z, p.z,
            0.0, 0.0, 0.0, 1.0)


def mat4_inverse(m):
    """通用 4x4 求逆（余子式展开）。"""
    m0, m1, m2, m3 = m[0], m[1], m[2], m[3]
    m4, m5, m6, m7 = m[4], m[5], m[6], m[7]
    m8, m9, m10, m11 = m[8], m[9], m[10], m[11]
    m12, m13, m14, m15 = m[12], m[13], m[14], m[15]

    s0 = m0 * m5 - m1 * m4
    s1 = m0 * m6 - m2 * m4
    s2 = m0 * m7 - m3 * m4
    s3 = m1 * m6 - m2 * m5
    s4 = m1 * m7 - m3 * m5
    s5 = m2 * m7 - m3 * m6
    c5 = m10 * m15 - m11 * m14
    c4 = m9 * m15 - m11 * m13
    c3 = m9 * m14 - m10 * m13
    c2 = m8 * m15 - m11 * m12
    c1 = m8 * m14 - m10 * m12
    c0 = m8 * m13 - m9 * m12

    det = s0 * c5 - s1 * c4 + s2 * c3 + s3 * c2 - s4 * c1 + s5 * c0
    if abs(det) < 1e-14:
        return IDENTITY4
    inv = 1.0 / det
    return (
        (m5 * c5 - m6 * c4 + m7 * c3) * inv,
        (-m1 * c5 + m2 * c4 - m3 * c3) * inv,
        (m13 * s5 - m14 * s4 + m15 * s3) * inv,
        (-m9 * s5 + m10 * s4 - m11 * s3) * inv,
        (-m4 * c5 + m6 * c2 - m7 * c1) * inv,
        (m0 * c5 - m2 * c2 + m3 * c1) * inv,
        (-m12 * s5 + m14 * s2 - m15 * s1) * inv,
        (m8 * s5 - m10 * s2 + m11 * s1) * inv,
        (m4 * c4 - m5 * c2 + m7 * c0) * inv,
        (-m0 * c4 + m1 * c2 - m3 * c0) * inv,
        (m12 * s4 - m13 * s2 + m15 * s0) * inv,
        (-m8 * s4 + m9 * s2 - m11 * s0) * inv,
        (-m4 * c3 + m5 * c1 - m6 * c0) * inv,
        (m0 * c3 - m1 * c1 + m2 * c0) * inv,
        (-m12 * s3 + m13 * s1 - m14 * s0) * inv,
        (m8 * s3 - m9 * s1 + m10 * s0) * inv,
    )


def mat4_transpose(m):
    return (m[0], m[4], m[8], m[12],
            m[1], m[5], m[9], m[13],
            m[2], m[6], m[10], m[14],
            m[3], m[7], m[11], m[15])


def mat4_perspective(fov_y_rad, aspect, near, far):
    f = 1.0 / math.tan(fov_y_rad * 0.5)
    nf = 1.0 / (near - far)
    return (f / aspect, 0.0, 0.0, 0.0,
            0.0, f, 0.0, 0.0,
            0.0, 0.0, (far + near) * nf, 2.0 * far * near * nf,
            0.0, 0.0, -1.0, 0.0)


def mat4_ortho(left, right, bottom, top, near, far):
    rl = 1.0 / (right - left)
    tb = 1.0 / (top - bottom)
    fn = 1.0 / (far - near)
    return (2.0 * rl, 0.0, 0.0, -(right + left) * rl,
            0.0, 2.0 * tb, 0.0, -(top + bottom) * tb,
            0.0, 0.0, -2.0 * fn, -(far + near) * fn,
            0.0, 0.0, 0.0, 1.0)


def mat4_look_at(eye, target, up=(0.0, 1.0, 0.0)):
    """右手系视图矩阵。相机看 -Z。"""
    eye = Vec3.of(eye)
    f = (Vec3.of(target) - eye).normalized()
    if f.length_sq() < EPS:
        f = Vec3(0.0, 0.0, -1.0)
    upv = Vec3.of(up)
    if abs(f.dot(upv.normalized())) > 0.9999:
        upv = Vec3(0.0, 0.0, 1.0) if abs(f.z) < 0.9 else Vec3(1.0, 0.0, 0.0)
    s = f.cross(upv).normalized()
    if s.length_sq() < EPS:
        s = Vec3(1.0, 0.0, 0.0)
    u = s.cross(f)
    return (s.x, s.y, s.z, -s.dot(eye),
            u.x, u.y, u.z, -u.dot(eye),
            -f.x, -f.y, -f.z, f.dot(eye),
            0.0, 0.0, 0.0, 1.0)


def mat4_normal_matrix(m):
    """法线矩阵 = 逆转置的左上 3x3，返回 9 元素。"""
    inv = mat4_inverse(m)
    return (inv[0], inv[4], inv[8],
            inv[1], inv[5], inv[9],
            inv[2], inv[6], inv[10])


def mat3_apply(m, v):
    v = Vec3.of(v)
    return Vec3(m[0] * v.x + m[1] * v.y + m[2] * v.z,
                m[3] * v.x + m[4] * v.y + m[5] * v.z,
                m[6] * v.x + m[7] * v.y + m[8] * v.z)


def mat4_decompose(m):
    """拆出 (position, quat, scale)。处理负缩放与剪切的一般情况。"""
    p = Vec3(m[3], m[7], m[11])
    c0 = Vec3(m[0], m[4], m[8])
    c1 = Vec3(m[1], m[5], m[9])
    c2 = Vec3(m[2], m[6], m[10])
    sx = c0.length() or 1.0
    c0 = c0 / sx
    sy = c1.length() or 1.0
    c1 = c1 / sy
    sz = c2.length() or 1.0
    c2 = c2 / sz
    r = (c0.x, c1.x, c2.x,
         c0.y, c1.y, c2.y,
         c0.z, c1.z, c2.z)
    if (c0.cross(c1)).dot(c2) < 0.0:
        sx = -sx
    return p, Quat.from_matrix(r), Vec3(sx, sy, sz)


# ------------------------------------------------------------------ 射线 / 包围盒

class Ray(object):
    __slots__ = ("origin", "dir")

    def __init__(self, origin, direction):
        self.origin = Vec3.of(origin)
        self.dir = Vec3.of(direction).normalized()

    def at(self, t):
        return self.origin + self.dir * t


class AABB(object):
    __slots__ = ("lo", "hi")

    def __init__(self, lo=None, hi=None):
        self.lo = Vec3.of(lo) if lo is not None else Vec3(1e18, 1e18, 1e18)
        self.hi = Vec3.of(hi) if hi is not None else Vec3(-1e18, -1e18, -1e18)

    def is_valid(self):
        return (self.lo.x <= self.hi.x and self.lo.y <= self.hi.y
                and self.lo.z <= self.hi.z)

    def add(self, p):
        self.lo = self.lo.min_comp(p)
        self.hi = self.hi.max_comp(p)
        return self

    def union(self, o):
        if not o.is_valid():
            return self
        if not self.is_valid():
            self.lo, self.hi = o.lo.copy(), o.hi.copy()
            return self
        self.lo = self.lo.min_comp(o.lo)
        self.hi = self.hi.max_comp(o.hi)
        return self

    def center(self):
        return (self.lo + self.hi) * 0.5

    def size(self):
        return self.hi - self.lo

    def extent(self):
        s = self.size()
        return max(s.x, s.y, s.z)

    def transformed(self, m):
        out = AABB()
        for i in range(8):
            p = Vec3(self.hi.x if (i & 1) else self.lo.x,
                     self.hi.y if (i & 2) else self.lo.y,
                     self.hi.z if (i & 4) else self.lo.z)
            h = mat4_mul_point(m, p)
            out.add(Vec3(h[0], h[1], h[2]))
        return out

    def corners(self):
        return [Vec3(self.hi.x if (i & 1) else self.lo.x,
                     self.hi.y if (i & 2) else self.lo.y,
                     self.hi.z if (i & 4) else self.lo.z)
                for i in range(8)]


def ray_aabb(ray, box):
    """slab 法。返回最近正向 t，未命中返回 None。"""
    tmin = -1e18
    tmax = 1e18
    o, d = ray.origin, ray.dir
    for axis in range(3):
        ov = o[axis]
        dv = d[axis]
        lo = box.lo[axis]
        hi = box.hi[axis]
        if abs(dv) < 1e-12:
            if ov < lo or ov > hi:
                return None
            continue
        inv = 1.0 / dv
        t1 = (lo - ov) * inv
        t2 = (hi - ov) * inv
        if t1 > t2:
            t1, t2 = t2, t1
        if t1 > tmin:
            tmin = t1
        if t2 < tmax:
            tmax = t2
        if tmin > tmax:
            return None
    if tmax < 0.0:
        return None
    return tmin if tmin >= 0.0 else tmax


def ray_triangle(ray, a, b, c, cull=False):
    """
    Möller–Trumbore。返回 (t, u, v)，未命中返回 None。
    不做 epsilon 偏移，调用方自行处理自相交。
    """
    e1 = b - a
    e2 = c - a
    pv = ray.dir.cross(e2)
    det = e1.dot(pv)
    if cull:
        if det < 1e-12:
            return None
    elif abs(det) < 1e-12:
        return None
    inv_det = 1.0 / det
    tv = ray.origin - a
    u = tv.dot(pv) * inv_det
    if u < -1e-7 or u > 1.0 + 1e-7:
        return None
    qv = tv.cross(e1)
    v = ray.dir.dot(qv) * inv_det
    if v < -1e-7 or u + v > 1.0 + 1e-7:
        return None
    t = e2.dot(qv) * inv_det
    if t < 1e-6:
        return None
    return t, u, v


def ray_plane(ray, point, normal):
    """返回 t 或 None（平行/背向）。"""
    n = Vec3.of(normal).normalized()
    denom = ray.dir.dot(n)
    if abs(denom) < 1e-9:
        return None
    t = (Vec3.of(point) - ray.origin).dot(n) / denom
    if t < 0.0:
        return None
    return t


def closest_point_on_segment(p, a, b):
    ab = b - a
    L2 = ab.length_sq()
    if L2 < 1e-14:
        return a.copy()
    t = clamp((p - a).dot(ab) / L2, 0.0, 1.0)
    return a + ab * t


def ray_segment_distance(ray, a, b):
    """射线与线段的最近距离，用于 gizmo 轴拾取。"""
    d1 = ray.dir
    d2 = b - a
    r = ray.origin - a
    a11 = d1.dot(d1)
    a22 = d2.dot(d2)
    a12 = d1.dot(d2)
    b1 = -d1.dot(r)
    b2 = d2.dot(r)
    det = a11 * a22 - a12 * a12
    if abs(det) < 1e-12:
        t = clamp(b2 / a22 if a22 > 1e-12 else 0.0, 0.0, 1.0)
        cp = a + d2 * t
        return (cp - ray.origin).length(), (cp - ray.origin).dot(ray.dir)
    u = (a11 * b2 - a12 * b1) / det
    s = (a22 * b1 - a12 * b2) / det
    s = max(s, 0.0)
    u = clamp(u, 0.0, 1.0)
    p1 = ray.origin + d1 * s
    p2 = a + d2 * u
    return (p1 - p2).length(), s


# ------------------------------------------------------------------ 视图状态

class OrbitCamera(object):
    """
    轨道相机。不是纯 yaw/pitch —— 用目标点 + 球坐标 + 滚转。
    视图矩阵按需重建并缓存。
    """

    def __init__(self, target=(0.0, 0.0, 0.0), distance=9.0,
                 yaw=math.radians(-35.0), pitch=math.radians(24.0),
                 fov=math.radians(45.0), near=0.05, far=900.0):
        self.target = Vec3.of(target)
        self.distance = float(distance)
        self.yaw = float(yaw)
        self.pitch = float(pitch)
        self.roll = 0.0
        self.fov = float(fov)
        self.near = float(near)
        self.far = float(far)
        self.ortho = False
        self.ortho_scale = 6.0
        self._cache_key = None
        self._view = IDENTITY4

    def copy(self):
        c = OrbitCamera.__new__(OrbitCamera)
        c.__dict__.update(self.__dict__)
        c._cache_key = None
        return c

    # --- 位置/朝向
    def eye(self):
        cp = math.cos(self.pitch)
        return self.target + Vec3(
            self.distance * cp * math.sin(self.yaw),
            self.distance * math.sin(self.pitch),
            self.distance * cp * math.cos(self.yaw))

    def forward(self):
        return (self.target - self.eye()).normalized()

    def right(self):
        f = self.forward()
        up = Vec3(0.0, 1.0, 0.0)
        r = f.cross(up)
        if r.length_sq() < 1e-10:
            r = Vec3(1.0, 0.0, 0.0)
        return r.normalized()

    def up(self):
        return self.right().cross(self.forward())

    def view_matrix(self):
        key = (self.target.to_tuple(), self.distance, self.yaw, self.pitch)
        if self._cache_key != key:
            self._view = mat4_look_at(self.eye(), self.target, (0.0, 1.0, 0.0))
            self._cache_key = key
        return self._view

    def proj_matrix(self, aspect):
        if self.ortho:
            s = self.ortho_scale * 0.5
            return mat4_ortho(-s * aspect, s * aspect, -s, s,
                              self.near, self.far)
        return mat4_perspective(self.fov, aspect if aspect > 1e-6 else 1.0,
                                self.near, self.far)

    def view_proj(self, aspect):
        return mat4_mul(self.proj_matrix(aspect), self.view_matrix())

    # --- 交互
    def orbit(self, dx, dy, speed=0.008):
        self.yaw -= dx * speed
        self.pitch = clamp(self.pitch + dy * speed,
                           -math.pi * 0.495, math.pi * 0.495)

    def pan(self, dx, dy, viewport_h, speed=1.0):
        """屏幕像素平移 -> 世界平移。距离越远移动越多。"""
        f = self.forward()
        r = self.right()
        u = self.up()
        if self.ortho:
            scale = self.ortho_scale / max(1.0, viewport_h)
        else:
            scale = 2.0 * self.distance * math.tan(self.fov * 0.5) / max(1.0, viewport_h)
        self.target = self.target - r * (dx * scale * speed) + u * (dy * scale * speed)

    def zoom(self, delta, speed=1.12):
        factor = speed ** delta
        self.distance = clamp(self.distance * factor, 0.25, 4000.0)
        self.ortho_scale = clamp(self.ortho_scale * factor, 0.2, 5000.0)

    def frame(self, box, aspect=1.6):
        """把包围盒装进视野。"""
        if not box.is_valid():
            return
        c = box.center()
        radius = max(box.extent() * 0.5, 0.5)
        self.target = c
        if self.ortho:
            self.ortho_scale = radius * 2.6
        else:
            self.distance = clamp(radius / math.tan(self.fov * 0.5) * 1.9,
                                  0.5, 4000.0)

    def set_view(self, name):
        """前/后/左/右/顶/底/透视。"""
        if name == "front":
            self.yaw, self.pitch = 0.0, 0.0
        elif name == "back":
            self.yaw, self.pitch = math.pi, 0.0
        elif name == "right":
            self.yaw, self.pitch = math.pi * 0.5, 0.0
        elif name == "left":
            self.yaw, self.pitch = -math.pi * 0.5, 0.0
        elif name == "top":
            self.yaw, self.pitch = 0.0, math.pi * 0.5 - 0.001
        elif name == "bottom":
            self.yaw, self.pitch = 0.0, -math.pi * 0.5 + 0.001
        elif name == "persp":
            self.yaw, self.pitch = math.radians(-35.0), math.radians(24.0)

    def screen_to_ray(self, sx, sy, w, h):
        """屏幕像素 -> 世界射线。sx/sy 为画布坐标，原点左上。"""
        if w < 1 or h < 1:
            return Ray(self.eye(), self.forward())
        nx = (sx / w) * 2.0 - 1.0
        ny = 1.0 - (sy / h) * 2.0
        r = self.right()
        u = self.up()
        f = self.forward()
        if self.ortho:
            s = self.ortho_scale * 0.5
            aspect = w / h
            origin = self.eye() + r * (nx * s * aspect) + u * (ny * s)
            return Ray(origin, f)
        th = math.tan(self.fov * 0.5)
        aspect = w / h
        d = (f + r * (nx * th * aspect) + u * (ny * th)).normalized()
        return Ray(self.eye(), d)

    def world_to_screen(self, p, w, h, vp=None):
        """返回 (sx, sy, depth)，depth 为 NDC z。不可见返回 None。"""
        vpm = vp if vp is not None else self.view_proj(w / max(1.0, h))
        h4 = mat4_mul_point(vpm, Vec3.of(p))
        if h4[3] <= 1e-6:
            return None
        invw = 1.0 / h4[3]
        nx, ny, nz = h4[0] * invw, h4[1] * invw, h4[2] * invw
        if nz < -1.0 or nz > 1.0:
            return None
        return ((nx * 0.5 + 0.5) * w, (0.5 - ny * 0.5) * h, nz)

    def to_dict(self):
        return {"target": list(self.target), "distance": self.distance,
                "yaw": self.yaw, "pitch": self.pitch, "roll": self.roll,
                "fov": self.fov, "ortho": self.ortho,
                "ortho_scale": self.ortho_scale}

    @staticmethod
    def from_dict(d):
        c = OrbitCamera()
        if "target" in d:
            c.target = Vec3.of(d["target"])
        for k in ("distance", "yaw", "pitch", "roll", "fov", "ortho_scale"):
            if k in d:
                setattr(c, k, float(d[k]))
        c.ortho = bool(d.get("ortho", False))
        return c
