"""
math_engine.py - 底层数学引擎
纯标准库实现：向量/矩阵、相机正交基、射线求交、复数 FFT、RK4 积分。
不依赖 numpy / scipy / PIL。向量用 tuple 表示以减少对象开销。
"""
import math

# ---------------- Vec3 ----------------
def v_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])

def v_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])

def v_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)

def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

def v_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])

def v_len(a):
    return math.sqrt(a[0]*a[0] + a[1]*a[1] + a[2]*a[2])

def v_norm(a):
    l = math.sqrt(a[0]*a[0] + a[1]*a[1] + a[2]*a[2])
    if l < 1e-12:
        return (0.0, 0.0, 0.0)
    return (a[0]/l, a[1]/l, a[2]/l)

def v_neg(a):
    return (-a[0], -a[1], -a[2])

def reflect(d, n):
    """R = D - 2(D·N)N"""
    k = 2.0 * v_dot(d, n)
    return (d[0]-k*n[0], d[1]-k*n[1], d[2]-k*n[2])

def refract(d, n, eta):
    """
    斯涅尔定律向量化。N 为表面外法线，eta = n1/n2（相对外法线约定）。
    进入介质与离开介质统一传 eta = 1/ior，函数按 N 朝向自行倒数。
    返回 (折射方向, 是否全反射)。
    """
    cosi = -v_dot(d, n)
    if cosi < 0.0:
        n = v_neg(n)
        cosi = -cosi
        eta = 1.0 / eta
    k = 1.0 - eta * eta * (1.0 - cosi * cosi)
    if k < 0.0:
        return reflect(d, n), True           # 全反射
    s = eta * cosi - math.sqrt(k)
    return v_norm((eta*d[0]+s*n[0], eta*d[1]+s*n[1], eta*d[2]+s*n[2])), False

def fresnel(d, n, eta):
    """Schlick 近似反射率。eta 同样按外法线约定传 1/ior。"""
    cosi = -v_dot(d, n)
    if cosi < 0.0:
        n = v_neg(n)
        cosi = -cosi
        eta = 1.0 / eta
    r0 = ((1.0-eta)/(1.0+eta)) ** 2
    return r0 + (1.0-r0) * (1.0-cosi) ** 5

# ---------------- Camera ----------------
def camera_basis(eye, target, up=(0.0, 1.0, 0.0), roll=0.0):
    """构建相机正交基 F/R/U，roll 为绕视线轴的倾角（弧度）。"""
    f = v_norm(v_sub(target, eye))
    r = v_norm(v_cross(up, f))     # 右手系：f=(0,0,1), up=(0,1,0) -> r=(+1,0,0)
    u = v_norm(v_cross(f, r))      # -> u=(0,+1,0)，屏幕上方为 +y
    c, s = math.cos(roll), math.sin(roll)
    rr = (r[0]*c + u[0]*s, r[1]*c + u[1]*s, r[2]*c + u[2]*s)
    uu = (u[0]*c - r[0]*s, u[1]*c - r[1]*s, u[2]*c - r[2]*s)
    return f, rr, uu

def camera_ray(px, py, width, height, basis, fov):
    """屏幕像素 -> 归一化世界射线方向。用正交基线性组合，无反三角函数。"""
    f, r, u = basis
    tan = math.tan(fov * 0.5)
    nx = (2.0*(px+0.5)/width - 1.0) * (width / height)
    ny = 1.0 - 2.0*(py+0.5)/height
    return v_norm((f[0]+r[0]*nx*tan+u[0]*ny*tan,
                   f[1]+r[1]*nx*tan+u[1]*ny*tan,
                   f[2]+r[2]*nx*tan+u[2]*ny*tan))

# ---------------- Intersections ----------------
def ray_sphere(o, d, center, radius):
    oc = v_sub(o, center)
    b = v_dot(oc, d)
    c = v_dot(oc, oc) - radius*radius
    disc = b*b - c
    if disc < 0.0:
        return None
    sq = math.sqrt(disc)
    t = -b - sq
    if t <= 1e-6:
        t = -b + sq
    if t <= 1e-6:
        return None
    p = v_add(o, v_scale(d, t))
    return (t, p, v_norm(v_sub(p, center)))

def ray_plane(o, d, p0, n):
    den = v_dot(d, n)
    if abs(den) < 1e-9:
        return None
    t = v_dot(v_sub(p0, o), n) / den
    if t <= 1e-6:
        return None
    return (t, v_add(o, v_scale(d, t)), n)

def ray_triangle(o, d, a, b, c):
    """Möller-Trumbore 三角形求交。"""
    e1 = v_sub(b, a); e2 = v_sub(c, a)
    pv = v_cross(d, e2)
    det = v_dot(e1, pv)
    if abs(det) < 1e-9:
        return None
    inv = 1.0 / det
    tv = v_sub(o, a)
    uu = v_dot(tv, pv) * inv
    if uu < 0.0 or uu > 1.0:
        return None
    qv = v_cross(tv, e1)
    vv = v_dot(d, qv) * inv
    if vv < 0.0 or uu+vv > 1.0:
        return None
    t = v_dot(e2, qv) * inv
    if t <= 1e-6:
        return None
    return (t, v_add(o, v_scale(d, t)), v_norm(v_cross(e1, e2)))

def ray_mesh(o, d, points, faces):
    """三角网格求交，返回最近命中的 (t, p, n_out) 或 None。

    法线朝向入射侧（dot(n,d)<0），与 ray_sphere 一致，供折射/反射使用。
    """
    best = None
    for a, b, c in faces:
        if isinstance(a, list):
            a, b, c = a[0], a[1], a[2]
        try:
            pa, pb, pc = points[a], points[b], points[c]
        except (IndexError, TypeError):
            continue
        h = ray_triangle(o, d, pa, pb, pc)
        if h is None:
            continue
        t, p, n = h
        if v_dot(n, d) > 0.0:
            n = v_scale(n, -1.0)
        if best is None or t < best[0]:
            best = (t, p, n)
    return best

def ray_prism(o, d, verts):
    """三角形截面棱柱（沿 z 无限延伸）。verts 为 xy 平面上的 3 个顶点，逆时针。"""
    best = None
    for i in range(3):
        ax, ay = verts[i]
        bx, by = verts[(i+1) % 3]
        ex, ey = bx-ax, by-ay
        length = math.sqrt(ex*ex + ey*ey)
        if length < 1e-9:
            continue
        nx, ny = ey/length, -ex/length          # CCW 顶点 -> 外法线
        den = d[0]*nx + d[1]*ny
        if abs(den) < 1e-9:
            continue
        t = ((ax-o[0])*nx + (ay-o[1])*ny) / den
        if t <= 1e-6:
            continue
        px, py = o[0]+d[0]*t, o[1]+d[1]*t
        inside = True
        for j in range(3):
            cx, cy = verts[j]
            dx, dy = verts[(j+1) % 3][0]-cx, verts[(j+1) % 3][1]-cy
            if dx*(py-cy) - dy*(px-cx) < -1e-6:
                inside = False
                break
        if inside and (best is None or t < best[0]):
            best = (t, (px, py, o[2]+d[2]*t), (nx, ny, 0.0))
    return best

# ---------------- FFT (Cooley-Tukey) ----------------
def fft1d(a, inverse=False):
    """原地一维 FFT，长度必须为 2 的幂。复数用内建 complex 类型。"""
    n = len(a)
    if n == 0:
        return a
    j = 0
    for i in range(1, n):                       # 位反转置换
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    m = 2
    sign = 2.0*math.pi if inverse else -2.0*math.pi
    while m <= n:
        wlen = complex(math.cos(sign/m), math.sin(sign/m))
        half = m >> 1
        for i in range(0, n, m):
            w = 1.0 + 0j
            for k in range(half):
                u = a[i+k]
                v = a[i+k+half] * w
                a[i+k] = u + v
                a[i+k+half] = u - v
                w *= wlen
        m <<= 1
    if inverse:
        inv_n = 1.0 / n
        for i in range(n):
            a[i] *= inv_n
    return a

def fft2d(mat, inverse=False):
    """二维 FFT：先行后列。mat 为 n×n 的复数 list。"""
    n = len(mat)
    a = [list(row) for row in mat]
    for i in range(n):
        fft1d(a[i], inverse)
    t = [list(x) for x in zip(*a)]
    for i in range(n):
        fft1d(t[i], inverse)
    return [list(x) for x in zip(*t)]

def fftshift(mat):
    """把零频搬到中心（偶数尺寸下 shift / ishift 相同）。"""
    n = len(mat)
    h = n >> 1
    m = [row[h:] + row[:h] for row in mat]
    return m[h:] + m[:h]

# ---------------- 三维向量角计算与变换 ----------------
def angle_between(a, b):
    """两向量夹角（弧度）。"""
    la, lb = v_len(a), v_len(b)
    if la < 1e-12 or lb < 1e-12:
        return 0.0
    c = v_dot(a, b)/(la*lb)
    return math.acos(max(-1.0, min(1.0, c)))


def signed_angle(a, b, axis):
    """绕给定轴从 a 转到 b 的有向角（弧度）。"""
    n = v_norm(axis)
    return math.atan2(v_dot(n, v_cross(a, b)), v_dot(a, b))


def direction_to_euler(v):
    """单位方向向量 -> (yaw, pitch)，弧度。yaw 绕 +z 自 +x 起，pitch 为仰角。"""
    x, y, z = v_norm(v)
    return math.atan2(y, x), math.asin(max(-1.0, min(1.0, z)))


def euler_to_direction(yaw, pitch):
    """(yaw, pitch) -> 单位方向向量。"""
    cp = math.cos(pitch)
    return (cp*math.cos(yaw), cp*math.sin(yaw), math.sin(pitch))


def cartesian_to_spherical(v):
    """笛卡尔 -> (r, theta 极角, phi 方位角)。"""
    x, y, z = v
    r = math.sqrt(x*x+y*y+z*z)
    if r < 1e-12:
        return (0.0, 0.0, 0.0)
    return (r, math.acos(max(-1.0, min(1.0, z/r))), math.atan2(y, x))


def spherical_to_cartesian(r, theta, phi):
    """(r, theta, phi) -> 笛卡尔。"""
    st = math.sin(theta)
    return (r*st*math.cos(phi), r*st*math.sin(phi), r*math.cos(theta))


def rotate_axis(v, axis, angle):
    """Rodrigues 轴角旋转。"""
    k = v_norm(axis)
    c, s = math.cos(angle), math.sin(angle)
    kv = v_cross(k, v)
    kd = v_dot(k, v)*(1.0-c)
    return (v[0]*c + kv[0]*s + k[0]*kd,
            v[1]*c + kv[1]*s + k[1]*kd,
            v[2]*c + kv[2]*s + k[2]*kd)


def orthonormal_basis(n):
    """由法线构建正交切空间 (tangent, bitangent, normal)。"""
    n = v_norm(n)
    a = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    t = v_norm(v_cross(a, n))
    return t, v_cross(n, t), n


def mat3_apply(m, v):
    """3x3 矩阵（flat 9 元组）乘向量。"""
    return (m[0]*v[0]+m[1]*v[1]+m[2]*v[2],
            m[3]*v[0]+m[4]*v[1]+m[5]*v[2],
            m[6]*v[0]+m[7]*v[1]+m[8]*v[2])


def mat3_mul(a, b):
    """3x3 矩阵相乘（flat 9 元组）。"""
    out = [0.0]*9
    for i in range(3):
        for j in range(3):
            out[i*3+j] = (a[i*3]*b[j] + a[i*3+1]*b[3+j] + a[i*3+2]*b[6+j])
    return tuple(out)


def lerp3(a, b, t):
    return (a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t, a[2]+(b[2]-a[2])*t)


# ---------------- RK4 ----------------
def rk4_step(pos, vel, dt, accel):
    """相空间 (位置, 速度) 的四阶龙格-库塔单步。"""
    def der(p, v):
        return v, accel(p, v)
    k1p, k1v = der(pos, vel)
    k2p, k2v = der(v_add(pos, v_scale(k1p, dt*0.5)), v_add(vel, v_scale(k1v, dt*0.5)))
    k3p, k3v = der(v_add(pos, v_scale(k2p, dt*0.5)), v_add(vel, v_scale(k2v, dt*0.5)))
    k4p, k4v = der(v_add(pos, v_scale(k3p, dt)), v_add(vel, v_scale(k3v, dt)))
    s = dt / 6.0
    np = (pos[0]+s*(k1p[0]+2*k2p[0]+2*k3p[0]+k4p[0]),
          pos[1]+s*(k1p[1]+2*k2p[1]+2*k3p[1]+k4p[1]),
          pos[2]+s*(k1p[2]+2*k2p[2]+2*k3p[2]+k4p[2]))
    nv = (vel[0]+s*(k1v[0]+2*k2v[0]+2*k3v[0]+k4v[0]),
          vel[1]+s*(k1v[1]+2*k2v[1]+2*k3v[1]+k4v[1]),
          vel[2]+s*(k1v[2]+2*k2v[2]+2*k3v[2]+k4v[2]))
    return np, nv
