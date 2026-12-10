"""
physics_engine.py - 中层物理引擎
调用数学引擎，翻译三条物理法则：
  A. 几何光学：斯涅尔折射 / 反射 / 全反射 / 菲涅耳
  B. 广义相对论：弱场测地线偏折（RK4 + 解析近似）
  C. 波动光学：菲涅耳/夫琅禾费衍射、4f 空间滤波
"""
import math

from math_engine import (v_add, v_sub, v_scale, v_dot, v_norm, v_len,
                         v_cross, reflect, refract, fft2d, fftshift, rk4_step)


class GRIN:
    """
    变折射率介质（Gradient-Index）。
    抛物型径向分布 n(r) = n0 * (1 - 0.5*g^2*r^2)，即自聚焦透镜模型。
    光线方程 d(n*dr/ds)/ds = grad(n)，用横向分量步进保证 |v| 恒定。
    """
    def __init__(self, n0=1.55, g=0.42, radius=2.0, z0=-1.0, z1=4.0):
        self.n0, self.g = n0, g
        self.radius, self.z0, self.z1 = radius, z0, z1

    def n_at(self, x, y):
        return self.n0 * (1.0 - 0.5*self.g*self.g*(x*x+y*y))

    def accel(self, pos, vel):
        x, y = pos[0], pos[1]
        vx, vy, vz = vel[0], vel[1], vel[2]
        n = self.n_at(x, y)
        k = -self.n0*self.g*self.g / n
        ax, ay = k*x, k*y
        dot = ax*vx + ay*vy
        return (ax-dot*vx, ay-dot*vy, -dot*vz)

    def inside(self, pos):
        x, y, z = pos
        return self.z0-1e-9 <= z <= self.z1+1e-9 and x*x+y*y <= self.radius*self.radius

    def trace(self, pos, vel, step=0.07, max_steps=160):
        """介质内步进，返回 (末位置, 末方向, 路径点列表)。"""
        pts = [pos]
        accel = self.accel
        for i in range(max_steps):
            pos, vel = rk4_step(pos, vel, step, accel)
            vel = v_norm(vel)
            if i % 3 == 0:
                pts.append(pos)
            if not self.inside(pos):
                pts.append(pos)
                break
        return pos, vel, pts

    def enter_refract(self, pos, d):
        """空气 -> GRIN，入射面 z=z0，外法线朝 -z。"""
        n = self.n_at(pos[0], pos[1])
        return refract(d, (0.0, 0.0, -1.0), 1.0/n)[0]

    def exit_refract(self, pos, vel):
        """GRIN -> 空气，出射面为 z=z1 或圆柱侧面。"""
        x, y, z = pos
        r = math.hypot(x, y)
        if z >= self.z1 or r < self.radius-1e-6:
            n_out = (0.0, 0.0, 1.0)
        else:
            n_out = (x/r, y/r, 0.0) if r > 1e-9 else (0.0, 0.0, 1.0)
        return refract(vel, n_out, 1.0/self.n_at(x, y))[0]



class Geometric:
    """几何光学模块。"""

    @staticmethod
    def ior_at(base_ior, wavelength=0.55, dispersion=0.0):
        """Cauchy 型色散：n(λ)=n₀ + B(1/λ² − 1/0.55²)，波长单位 μm。"""
        if dispersion == 0.0:
            return base_ior
        return base_ior + dispersion*(1.0/(wavelength*wavelength) - 1.0/(0.55*0.55))

    @staticmethod
    def reflect(d, n):
        return reflect(d, n)

    @staticmethod
    def refract(d, n_out, ior):
        """
        n_out 为朝外的表面法线，ior 为材料折射率（外界为 1）。
        返回 (方向, 是否全反射)。eta 统一传 1/ior，函数内部按法线方向自动纠正。
        """
        return refract(d, n_out, 1.0 / ior)

    @staticmethod
    def fresnel(d, n_out, ior):
        """Schlick 近似，返回反射率。"""
        eta = 1.0 / ior
        cosi = -v_dot(n_out, d)
        if cosi < 0.0:
            cosi = -cosi
            eta = 1.0 / eta
        r0 = ((1.0-eta) / (1.0+eta)) ** 2
        return r0 + (1.0-r0) * (1.0-cosi) ** 5


class GR:
    """
    广义相对论模块。取 G=c=1，史瓦西半径 Rs=2M。
    使用弱场横向加速度 a = -2GM/r^3 * r_perp，积分结果给出偏折角 alpha=4GM/(c^2 b)。
    横向力保证只改变方向不改变速率，物理上比直接对 r 加权更正确。
    """

    def __init__(self, mass, G=1.0, c=1.0):
        self.mass = mass
        self.G = G
        self.c = c
        self.GM = G*mass
        self.rs = 2.0 * G * mass / (c*c)

    def accel(self, pos, vel):
        # 内联标量运算：热路径，每步调用 4 次，避免重复向量对象开销
        px, py, pz = pos
        vx, vy, vz = vel
        r2 = px*px + py*py + pz*pz
        if r2 < 1e-9:
            return (0.0, 0.0, 0.0)
        r = math.sqrt(r2)
        rv = px*vx + py*vy + pz*vz
        k = -2.0 * self.GM / (r2*r)
        return (k*(px-rv*vx), k*(py-rv*vy), k*(pz-rv*vz))

    def analytic_deflection(self, b):
        """弱场解析偏折角 alpha = 4GM/(c^2 b)。"""
        return 4.0 * self.G * self.mass / (self.c*self.c * b)

    def analytic_bend(self, o, d):
        """
        远离黑洞时用解析近似直接偏转方向。o 为相对黑洞(原点)的位置，d 为单位方向。
        返回 (新方向, 是否被吞噬)。
        """
        t0 = -v_dot(o, d)
        if t0 <= 0.0:
            return d, False
        b = v_len(v_cross(o, d))
        if b < self.rs * 1.02:
            return d, True
        alpha = self.analytic_deflection(b)
        p = v_add(o, v_scale(d, t0))
        toward = v_norm(v_scale(p, -1.0))
        perp = v_sub(toward, v_scale(d, v_dot(toward, d)))
        pl = v_len(perp)
        if pl < 1e-9:
            return d, False
        perp = v_scale(perp, 1.0/pl)
        return v_norm(v_add(d, v_scale(perp, alpha))), False

    def trace(self, pos, vel, max_steps=150):
        """
        RK4 测地线积分。返回 (末位置, 末方向, 状态)。
        状态: 'captured' / 'escaped' / 'timeout'
        """
        capture = self.rs * 1.02
        accel = self.accel
        for _ in range(max_steps):
            r = v_len(pos)
            if r < capture:
                return pos, vel, 'captured'
            if r > 45.0 and v_dot(pos, vel) > 0.0:
                return pos, vel, 'escaped'
            dt = min(0.9, max(0.012, 0.075*r))
            pos, vel = rk4_step(pos, vel, dt, accel)
            vel = v_norm(vel)
        return pos, vel, 'timeout'


class Wave:
    """波动光学模块，全部基于频域 (FFT/IFFT)。"""

    @staticmethod
    def aperture(kind, n):
        """生成 n×n 复振幅孔径掩膜。kind: circle/ring/slit/double_slit/grating/square/letter_a"""
        mask = [[0j] * n for _ in range(n)]
        c = (n-1) / 2.0

        def segdist(px, py, ax, ay, bx, by):
            dx, dy = bx-ax, by-ay
            t = ((px-ax)*dx + (py-ay)*dy) / (dx*dx+dy*dy)
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            return math.hypot(px-(ax+t*dx), py-(ay+t*dy))

        for y in range(n):
            for x in range(n):
                dx, dy = x-c, y-c
                r = math.hypot(dx, dy)
                if kind == 'circle':
                    v = 1.0 if r < n*0.22 else 0.0
                elif kind == 'ring':
                    v = 1.0 if n*0.17 < r < n*0.235 else 0.0
                elif kind == 'slit':
                    v = 1.0 if abs(dx) < n*0.03 else 0.0
                elif kind == 'double_slit':
                    v = 1.0 if (abs(abs(dx)-n*0.17) < n*0.028 and abs(dy) < n*0.32) else 0.0
                elif kind == 'grating':
                    period = max(3, n//11)
                    v = 1.0 if (abs(dy) < n*0.32 and (x % period) < period//3) else 0.0
                elif kind == 'square':
                    v = 1.0 if (abs(dx) < n*0.24 and abs(dy) < n*0.24) else 0.0
                elif kind == 'letter_a':
                    sx, sy = x/n, y/n
                    d = min(segdist(sx, sy, 0.28, 0.80, 0.50, 0.20),
                            segdist(sx, sy, 0.50, 0.20, 0.72, 0.80),
                            segdist(sx, sy, 0.36, 0.56, 0.64, 0.56))
                    v = 1.0 if d < 0.022 else 0.0
                else:
                    v = 1.0 if r < n*0.2 else 0.0
                mask[y][x] = complex(v, 0.0)
        return mask

    @staticmethod
    def window(n, kind="hann"):
        """频域加窗，抑制频谱泄漏。"""
        if kind == "none":
            return [1.0]*n
        if n < 2:
            return [1.0]*n
        if kind == "hamming":
            return [0.54 - 0.46*math.cos(2.0*math.pi*i/(n-1)) for i in range(n)]
        return [0.5 - 0.5*math.cos(2.0*math.pi*i/(n-1)) for i in range(n)]

    @staticmethod
    def _intensity(spec, compress=True):
        shifted = fftshift(spec)
        vals = [abs(z)**2 for row in shifted for z in row]
        peak = max(vals) or 1.0
        if compress:
            den = math.log1p(peak)
            return [[math.log1p(abs(z)**2)/den for z in row] for row in shifted]
        return [[(abs(z)**2)/peak for z in row] for row in shifted]

    @staticmethod
    def fraunhofer(mask, window="hann"):
        """夫琅禾费衍射：孔径函数的二维 FFT 强度，可选加窗。"""
        n = len(mask)
        w = Wave.window(n, window)
        field = [[mask[y][x]*(w[x]*w[y]) for x in range(n)] for y in range(n)]
        return Wave._intensity(fft2d(field))

    @staticmethod
    def fresnel(mask, wavelength=1.0, z=40.0, window="hann"):
        """菲涅耳衍射：孔径乘二次相位因子后再 FFT。"""
        n = len(mask)
        c = (n-1)/2.0
        w = Wave.window(n, window)
        field = [[0j] * n for _ in range(n)]
        coeff = math.pi / (wavelength*z)
        for y in range(n):
            dy2 = (y-c)**2
            row = field[y]
            mrow = mask[y]
            for x in range(n):
                ph = coeff*((x-c)**2 + dy2)
                row[x] = mrow[x]*(w[x]*w[y]) * complex(math.cos(ph), math.sin(ph))
        return Wave._intensity(fft2d(field))

    @staticmethod
    def filter4f(mask, filt='low', cutoff=0.15):
        """
        4f 系统空间滤波：FFT -> 频域掩膜 -> IFFT -> 幅度。
        filt: low / high / band / none
        """
        spec = fftshift(fft2d(mask))
        n = len(mask)
        c = (n-1)/2.0
        for y in range(n):
            dy2 = (y-c)**2
            for x in range(n):
                fr = math.sqrt((x-c)**2 + dy2) / n
                if filt == 'low':
                    g = 1.0 if fr < cutoff else 0.0
                elif filt == 'high':
                    g = 0.0 if fr < cutoff else 1.0
                elif filt == 'band':
                    g = 1.0 if cutoff*0.4 < fr < cutoff else 0.0
                else:
                    g = 1.0
                spec[y][x] *= g
        out = fft2d(fftshift(spec), inverse=True)
        flat = [abs(z) for row in out for z in row]
        peak = max(flat) or 1.0
        return [[abs(z)/peak for z in row] for row in out]


class GRIN:
    """
    变折射率介质（Gradient-Index），抛物线径向分布 n(r)=n0*(1-0.5*g^2*r^2)。
    即自聚焦透镜模型：光线方程 d(n*dr/ds)/ds = grad(n)，取横向分量步进。
    """
    def __init__(self, n0=1.55, g=0.42, radius=2.0, z0=-1.0, z1=4.0, cx=0.0, cy=0.0):
        self.n0, self.g = n0, g
        self.radius, self.z0, self.z1 = radius, z0, z1
        self.cx, self.cy = cx, cy

    def n_at(self, x, y):
        dx, dy = x-self.cx, y-self.cy
        return self.n0 * (1.0 - 0.5*self.g*self.g*(dx*dx+dy*dy))

    def accel(self, pos, vel):
        dx, dy = pos[0]-self.cx, pos[1]-self.cy
        vx, vy, vz = vel[0], vel[1], vel[2]
        coeff = -self.n0*self.g*self.g / self.n_at(pos[0], pos[1])
        ax, ay, az = coeff*dx, coeff*dy, 0.0
        dot = ax*vx + ay*vy + az*vz
        return (ax-dot*vx, ay-dot*vy, az-dot*vz)

    def inside(self, pos):
        dx, dy = pos[0]-self.cx, pos[1]-self.cy
        return (self.z0-1e-6 <= pos[2] <= self.z1+1e-6 and
                dx*dx + dy*dy <= self.radius*self.radius + 1e-6)

    def trace(self, pos, vel, step=0.07, max_steps=140):
        pts = [pos]
        accel = self.accel
        for i in range(max_steps):
            pos, vel = rk4_step(pos, vel, step, accel)
            vel = v_norm(vel)
            if i % 3 == 0:
                pts.append(pos)
            if not self.inside(pos):
                pts.append(pos)
                break
        return pos, vel, pts

    def enter_refract(self, p, d):
        return refract(d, (0.0, 0.0, -1.0), 1.0/self.n_at(p[0], p[1]))[0]

    def exit_refract(self, p, vel):
        x, y, z = p
        dx, dy = x-self.cx, y-self.cy
        r = math.hypot(dx, dy)
        if z >= self.z1 - 1e-6:
            n_out = (0.0, 0.0, 1.0)
        elif r >= self.radius - 1e-6 and r > 1e-9:
            n_out = (dx/r, dy/r, 0.0)
        else:
            n_out = (0.0, 0.0, 1.0)
        return refract(vel, n_out, 1.0/self.n_at(x, y))[0]
