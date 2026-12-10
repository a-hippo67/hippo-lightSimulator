# 3DEditor

一个纯 Python 标准库 + tkinter 实现的 **几何光学器材编辑器**。它的用途是摆放球镜、
棱镜、变折射率介质、黑洞和观测点，导出成纯文本 TOML 场景文件，交给同目录上一级的
`lightSimulator` 直接加载渲染。**不依赖 numpy / OpenGL / PIL / PySide6**，
所有矩阵运算、网格生成、光栅化、PNG 编解码都是手写的。

## 运行

系统 `python` 若没有 tkinter，用带 tkinter 的解释器：

```bash
"C:/Users/29328/AppData/Local/Programs/Python/Python314/python.exe" app.py
```

启动后自动加载一个光学场景（两个球镜 + 一个棱镜 + 一个观测点）。

## 光学器材编辑

「添加」菜单里有球镜 / 棱镜 / 变折射率柱 / 黑洞 / 观测点五种光学器材。
选中后在右侧「光学器材」区设置类型与参数（折射率 n、梯度 g、质量、FOV 等）。
器材本体仍是普通可编辑网格，可自由移动/旋转/缩放；导出时按世界变换烘焙坐标。

- **文件 → 导出光学场景 TOML**：把场景里所有带光学语义的物体写入 `.toml`。
- **文件 → 导入光学场景 TOML**：读回并重建器材（棱镜网格按拓扑还原）。

导出的文件可被 `lightSimulator` 的「导入」按钮直接读取渲染，形成编辑→渲染闭环。

## 架构

```
core/
  math3d.py    Vec3 / Quat / Mat4 / Ray / AABB / OrbitCamera / 裁剪
  mesh.py      三角网格、8 种参数化图元、OBJ 导入导出、STL 导出
  scene.py     场景图（父子层级）、材质、灯光、序列化
  render.py    双后端渲染管线 + 阴影 + 光栅化
  pick.py      射线拾取（局部空间求交 + AABB 粗剔除）
  history.py   命令模式撤销栈（支持事务合并）
  imageio.py   PNG 读写（zlib + struct）
ui/
  viewport.py  Canvas 绘制调度、鼠标交互、gizmo、框选
  panels.py    大纲树、属性面板
app.py         主窗口、菜单、工具栏、快捷键、文件 IO
```

### 双渲染后端

| | 交互后端 | 成品后端 |
|---|---|---|
| 实现 | `build_draw_list` → Canvas 多边形 | `render_raster` → z-buffer 光栅化 |
| 排序 | 画家算法（按质心深度） | 逐像素深度测试 |
| 速度 | ~1300 图元 30ms | 800×600 约 0.1~0.5s |
| 用途 | 拖动、旋转、实时预览 | F12 导出干净 PNG |

两条路径共用同一套 `_shade()`（Blinn-Phong + 半球环境光 + gamma 校正）
和同一套裁剪逻辑，所以预览和成品的光照是一致的。

## 操作

鼠标：

| 操作 | 功能 |
|---|---|
| 左键点击 | 选择对象（Shift 加选） |
| 左键拖空白 | 框选 |
| 左键拖 gizmo | 轴向移动 / 旋转 / 缩放 |
| 中键拖 | 环绕旋转 |
| 右键拖 | 平移视图 |
| 滚轮 | 缩放 |

键盘：`Q/W/E/R` 工具、`空格` 正交切换、`F` 聚焦全体、`Delete` 删除、
`Ctrl+Z/Y` 撤销重做、`Ctrl+S/O/N` 文件、`F12` 渲染、小键盘 `1/3/7/5` 视图。

## 文件格式

### 光学场景 TOML（全英文，供 lightSimulator 渲染）

共享格式模块在 `../optics_format.py`（两工程共用，单一真相源）。结构：

```toml
[meta]
format = "optical-scene"
version = 1
title = "My Scene"

[[observer]]                 # 观测点（可多个，渲染只用第一个）
name = "camera_1"
eye = [0.0, 0.0, -9.0]
target = [0.0, 0.0, 0.0]
up = [0.0, 1.0, 0.0]
fov = 48.0
roll = 0.0

[[sphere]]                   # 球镜
name = "lens_1"
center = [1.5, 0.55, 2.6]
radius = 1.6
ior = 1.52

[[prism]]                    # 棱镜：3D 三角网格拓扑
name = "prism_1"
ior = 1.5
points = [[1,1,1], [1,2,1], ...]         # 顶点（引用时 1-based）
sides = [[1,2], [1,3], ...]              # 边（点索引对，1-based）
surfaces = [[1,2,13], [5,6,13], ...]     # 三角面（边索引三元组，1-based）

[[grin]]                     # 变折射率介质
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
```

棱镜的 `surfaces` 三条边必须共享恰好三个端点，否则视为非法面。

### 编辑器原生格式

`.3ded` 是 JSON，保存全部对象（含网格顶点）、层级、材质、灯光参数、相机位姿、
视图设置。另支持 OBJ（带世界变换烘焙）和二进制 STL 导入导出。

## 已知限制

- Canvas 后端用画家算法，相交三角面会有排序错误（凸体没问题）。
- 着色是逐面 flat shading，球体会看出多边形分面；需要更平滑要做逐顶点法线插值。
- 光栅化后端不支持网格线和投影阴影（有意为之，成品图更干净）。
- 大纲面板的 Treeview 在 Windows 深色主题下会画一道系统色细边框。
