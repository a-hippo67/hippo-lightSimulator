"""
imageio.py — 纯标准库 PNG 读写。

写：zlib 压缩 RGB/RGBA，供渲染结果导出。
读：支持 8bit 灰度/RGB/RGBA/调色板 + 非隔行，供图标与少量纹理使用。
不实现 GIF/JPEG，这里不需要。
"""

import struct
import zlib


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def save_png(path, rgb, width, height, alpha=None):
    """
    rgb 为 bytearray/list（长度 w*h*3）。alpha 可给 w*h 的字节序列。
    """
    if alpha is None:
        raw = bytearray()
        stride = width * 3
        for y in range(height):
            raw.append(0)
            raw.extend(rgb[y * stride:(y + 1) * stride])
        color_type = 2
    else:
        raw = bytearray()
        stride = width * 3
        for y in range(height):
            raw.append(0)
            o = y * stride
            a = y * width
            for x in range(width):
                k = o + x * 3
                raw.append(rgb[k])
                raw.append(rgb[k + 1])
                raw.append(rgb[k + 2])
                raw.append(alpha[a + x])
        color_type = 6
    png = (b"\x89PNG\r\n\x1a\n"
           + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8,
                                         color_type, 0, 0, 0))
           + _chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + _chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def load_png(path):
    """返回 (width, height, rgb bytearray, alpha bytearray|None)。失败抛异常。"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG 文件")
    pos = 8
    width = height = 0
    bit_depth = color_type = 0
    idat = bytearray()
    palette = None
    trns = None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(
                ">IIBB", body[:10])
            if bit_depth != 8:
                raise ValueError("仅支持 8bit PNG")
            if body[12] != 0:
                raise ValueError("不支持隔行 PNG")
        elif tag == b"PLTE":
            palette = body
        elif tag == b"tRNS":
            trns = body
        elif tag == b"IDAT":
            idat.extend(body)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError("不支持的 PNG 颜色类型 %d" % color_type)
    stride = width * channels
    out = bytearray(stride * height)
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ft == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                c = prev[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(a, prev[i], c)) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line

    rgb = bytearray(width * height * 3)
    alpha = None
    if color_type == 2:
        rgb[:] = out
    elif color_type == 6:
        alpha = bytearray(width * height)
        for i in range(width * height):
            rgb[i * 3] = out[i * 4]
            rgb[i * 3 + 1] = out[i * 4 + 1]
            rgb[i * 3 + 2] = out[i * 4 + 2]
            alpha[i] = out[i * 4 + 3]
    elif color_type == 0:
        for i in range(width * height):
            v = out[i]
            rgb[i * 3] = v
            rgb[i * 3 + 1] = v
            rgb[i * 3 + 2] = v
    elif color_type == 4:
        alpha = bytearray(width * height)
        for i in range(width * height):
            v = out[i * 2]
            rgb[i * 3] = v
            rgb[i * 3 + 1] = v
            rgb[i * 3 + 2] = v
            alpha[i] = out[i * 2 + 1]
    elif color_type == 3:
        if palette is None:
            raise ValueError("缺少调色板")
        n = width * height
        alpha = bytearray(n)
        for i in range(n):
            pi = out[i] * 3
            rgb[i * 3] = palette[pi]
            rgb[i * 3 + 1] = palette[pi + 1]
            rgb[i * 3 + 2] = palette[pi + 2]
            alpha[i] = trns[out[i]] if trns and out[i] < len(trns) else 255
    return width, height, rgb, alpha
