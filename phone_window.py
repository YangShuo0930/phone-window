"""手机窗口：照着 Mac 的"iPhone 镜像"做的。平时只有圆角的手机屏幕和影子，大小和真手机一样。

锁着时是锁屏页，鼠标移上去出现密码键盘。在上面点密码（或用电脑键盘打）就会连接、点亮、解锁。
- 密码由你自己输入，只在解锁的那几秒里用到，用完就丢掉，不保存，也不写进日志。
- 每次只试一次（见 unlock_phone.py），不会连着乱试。
- 鼠标移到手机顶部，展开外框：左边关闭、最小化、放大；右边主屏幕、最近的 App。按住外框可以拖动。
- 点手机最下面那条横线，或者点右键，回主屏幕。手机横过来，窗口也会跟着转。
- 拖外框的角放大缩小。Ctrl 加：+ 放大，- 缩小，0 真实大小，1 主屏幕，2 最近的 App，3 搜索，L 锁屏，V 粘贴。

不用装别的东西：窗口用 Windows 自带的功能画，画面来自 phone_screen.py。
"""

import ctypes
import functools
import http.client
import io
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt
from pathlib import Path

import av
import pythoncom
import win32api
import win32clipboard
import win32con as wc
import win32event
import win32gui
import win32job
import win32process
import winerror
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
from win32com.propsys import propsys, pscon

import phone_link
import unlock_phone as up
from phone_video import LiveView

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "phone_window.json"  # 位置、大小、密码是几位（不是密码）
LOG = HERE / "phone_window.log"
SCREEN_LOG = HERE / "phone_screen.log"
ICON = HERE / "open-phone.ico"
WALL = HERE / "wallpaper.jpg"  # 想要自己的锁屏壁纸，就放一张在这里；没有就画一张灰色的
CLASS, TITLE, APP_ID = "PhoneWindowForIPhone", "手机", "PhoneWindow.IPhone"

SCREEN_MM = (71.2, 154.4)  # iPhone 15 Pro Max 的屏幕
PT = 430  # 屏幕宽度，按 iPhone 的点数算
RADIUS = 55 / 430  # 屏幕圆角
MIRROR_REST = 120  # 不用相机这么久以后，断开屏幕镜像：两路画面一起传，手机会发热
REST_AFTER = 180  # 手机锁屏这么久以后断开，省手机的电
WM_FRAME = wc.WM_APP + 1
WM_STEP = wc.WM_APP + 2
WM_GLASS = wc.WM_APP + 3
WM_PRIVATE = wc.WM_APP + 4  # 从外面开关隐私：wparam 1 打开，0 关上
WM_PIN = wc.WM_APP + 9  # 从外面开关置顶：wparam 1 打开，0 关上
FONTS = Path(r"C:\Windows\Fonts")

user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32


def log(text):
    try:
        if LOG.exists() and LOG.stat().st_size > 200_000:
            LOG.unlink()
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


@functools.lru_cache(64)
def font(name, size, weight=None):
    f = ImageFont.truetype(str(FONTS / name), max(6, size))
    if weight:
        try:
            f.set_variation_by_axes([weight, 36])
        except (OSError, ValueError):
            pass
    return f


def smooth(size, draw_it, times=4):
    """画一个边缘平滑的形状，返回灰度图。"""
    big = Image.new("L", (size[0] * times, size[1] * times))
    draw_it(ImageDraw.Draw(big), times)
    return big.resize(size, Image.LANCZOS)


@functools.lru_cache(64)
def corner(radius):
    """左上角。苹果的圆角不是正圆，弯得更慢，这几个数就是它的曲线。"""
    n = math.ceil(1.528665 * radius) + 1

    def draw_it(d, t):
        r, points = radius * t, [(0, 1.528665)]
        for a, b, end in (
            ((0, 1.08849296), (0, 0.86840694), (0.07491139, 0.63149379)),
            ((0.16905956, 0.37282383), (0.37282383, 0.16905956), (0.63149379, 0.07491139)),
            ((0.86840694, 0), (1.08849296, 0), (1.528665, 0)),
        ):
            p = points[-1]
            for i in range(1, 17):
                q, m = i / 16, 1 - i / 16
                points.append(tuple(m**3 * p[k] + 3 * m * m * q * a[k] + 3 * m * q * q * b[k] + q**3 * end[k] for k in (0, 1)))
        d.polygon([(x * r, y * r) for x, y in points] + [(n * t, 0), (n * t, n * t), (0, n * t)], fill=255)

    return smooth((n, n), draw_it)


def rounded(size, top, bottom=None):
    """圆角矩形的灰度图，上面两个角和下面两个角可以不一样。"""
    im = Image.new("L", size, 255)
    a, b = corner(round(top, 1)), corner(round(top if bottom is None else bottom, 1))
    im.paste(a, (0, 0))
    im.paste(ImageOps.mirror(a), (size[0] - a.width, 0))
    im.paste(ImageOps.flip(b), (0, size[1] - b.height))
    im.paste(ImageOps.mirror(ImageOps.flip(b)), (size[0] - b.width, size[1] - b.height))
    return im


@functools.lru_cache(1)
def corner_master():
    im = Image.new("L", (436, 436), 255)
    im.paste(corner(256), (0, 0))
    return im


@functools.lru_cache(512)
def corner_quick(half):
    """放大缩小时用的圆角：从一张大的缩小，比重新画快得多。半径按半个像素取整。"""
    r = max(4.0, half / 2)
    n = math.ceil(1.528665 * r) + 1
    k = 256 / r
    return n, corner_master().resize((n, n), Image.BILINEAR, box=(0, 0, min(436, n * k), min(436, n * k)))


def corner_of(radius):
    return corner_quick(round(radius * 2))


def plate(canvas, box, top, low, color, level=1.0):
    """直接在窗口内存上铺一块圆角矩形。"""
    x, y, w, h = box
    (a, mask_a), (b, mask_b) = corner_of(top), corner_of(low)
    middle = [(x + a, y, x + w - a, y + a), (x, y + a, x + w, y + h - b), (x + b, y + h - b, x + w - b, y + h)]
    for part in middle:
        if part[2] > part[0] and part[3] > part[1]:
            if level >= 1:
                canvas.paste(color, part)
            else:
                canvas.paste(color, part, Image.new("L", (part[2] - part[0], part[3] - part[1]), round(255 * level)))
    mask_a, mask_b = faded(mask_a, level), ImageOps.flip(faded(mask_b, level))
    canvas.paste(Image.new("RGBA", mask_a.size, color), (x, y), mask_a)
    canvas.paste(Image.new("RGBA", mask_a.size, color), (x + w - a, y), ImageOps.mirror(mask_a))
    canvas.paste(Image.new("RGBA", mask_b.size, color), (x, y + h - b), mask_b)
    canvas.paste(Image.new("RGBA", mask_b.size, color), (x + w - b, y + h - b), ImageOps.mirror(mask_b))


@functools.lru_cache(256)
def _weaker(level):
    return [round(v * level) for v in range(256)]


def faded(mask, level):
    return mask if level >= 1 else mask.point(_weaker(max(0.0, round(level, 4))))


def ease(t):
    """先快后慢。"""
    return 1 - (1 - min(1.0, max(0.0, t))) ** 3


def soft(t):
    """慢、快、慢。"""
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def haze(im, blur, zoom=1.0):
    """放大一点并变模糊。blur 从 0 到 1。"""
    w, h = im.size
    cut = ((1 - 1 / zoom) * w / 2, (1 - 1 / zoom) * h / 2, w - (1 - 1 / zoom) * w / 2, h - (1 - 1 / zoom) * h / 2)
    if blur < 0.01:
        return im if zoom <= 1.001 else im.resize((w, h), Image.BILINEAR, box=cut)
    k = 1 + 11 * blur
    small = im.resize((max(8, round(w / k)), max(8, round(h / k))), Image.BOX if blur > 0.1 else Image.BILINEAR, box=cut)
    return small.filter(ImageFilter.GaussianBlur(0.5 + 1.9 * blur)).resize((w, h), Image.BICUBIC)


# ----- 液态玻璃 -----
# 外框是一块玻璃：后面的画面模糊地透过来，靠近边缘时光会拐弯，左上和右下有高光。
# 颜色顺序都是 BGRA，和窗口内存一样。


def grow(im, size, box=None):
    """缩放。这里的图都不透明，跳过 Pillow 处理透明度的两步，快一倍多。"""
    im.load()
    return im._new(im.im.resize(size, Image.BILINEAR, box or (0, 0, *im.size)))


class View4:
    """窗口后面的画面，缩小、弄模糊以后的样子。soft 很模糊，用在中间；clear 清楚一点，用在边上折射。"""

    K = 4

    def __init__(self, small, x, y, tone, u):
        k = self.K
        self.x, self.y, self.tone, self.size, self.u = x, y, tone, small.size, u
        clear = small.filter(ImageFilter.GaussianBlur(2.2 * u / k))
        soft = small.filter(ImageFilter.GaussianBlur(9 * u / k))
        self.soft, self.clear = self.stain(soft, tone, 0.0), self.stain(clear, tone, 0.14)

    @staticmethod
    def stain(im, tone, less):
        """颜色鲜一点，再罩上一层薄薄的白（后面亮）或黑（后面暗）。"""
        grey = im.convert("RGB").convert("L")
        grey = Image.merge("RGBA", (grey, grey, grey, Image.new("L", im.size, 255)))
        vivid = Image.blend(grey, im, 1.6)
        light = Image.blend(vivid, Image.new("RGBA", im.size, (255, 255, 255, 255)), 0.42 - less) if tone < 1 else None
        dark = Image.blend(vivid, Image.new("RGBA", im.size, (34, 31, 30, 255)), 0.48 - less) if tone > 0 else None
        return light if dark is None else dark if light is None else Image.blend(light, dark, tone)

    def piece(self, picture, box, size):
        """桌面上 box 这一块，放大成 size。"""
        k, (wide, high) = self.K, self.size
        l, t, r, b = (box[0] - self.x) / k, (box[1] - self.y) / k, (box[2] - self.x) / k, (box[3] - self.y) / k
        dx, dy = max(0.0, -l) - max(0.0, r - wide), max(0.0, -t) - max(0.0, b - high)
        l, r, t, b = max(0.0, l + dx), min(wide, r + dx), max(0.0, t + dy), min(high, b + dy)
        return grow(picture, size, (l, t, max(l + 0.5, r), max(t + 0.5, b)))


def cap(size, radius, inset=0):
    """一条带子，上面两个角是圆的，往下一直是满的。inset：往里缩多少。"""
    w, h = size[0] - 2 * inset, size[1] - inset
    n, m = corner_of(max(4, radius - inset))
    im = Image.new("L", (w, h), 255)
    im.paste(m, (0, 0))
    im.paste(ImageOps.mirror(m), (w - n, 0))
    if not inset:
        return im
    out = Image.new("L", size)
    out.paste(im, (inset, inset))
    return out


@functools.lru_cache(16)
def slope(a, b, c, d):
    """四个角的亮度，中间慢慢过渡。"""
    im = Image.new("L", (2, 2))
    im.putdata([a, b, c, d])
    return im.resize((66, 66), Image.BILINEAR, box=(0.5, 0.5, 1.5, 1.5))


@functools.lru_cache(32)
def pill(size):
    return smooth(size, lambda d, t: d.rounded_rectangle((0, 0, size[0] * t - 1, size[1] * t - 1), size[1] * t / 2, fill=255))


@functools.lru_cache(96)
def band(high, r_half, phone_half, side, depth, u, tone, upper):
    """外框上面或下面的一条，只画够放两个圆角那么宽。返回（后面的画面留多少，自己加上什么）。
    下面那条画好以后转半圈，所以光也是反过来给的。"""
    radius, phone = r_half / 2, phone_half / 2
    n = max(corner_of(radius)[0], corner_of(phone)[0] + side) + 6
    size = (2 * n + 16, high)
    im = Image.new("RGBA", size)
    light = slope(255, 120, 150, 105 if upper else 130).resize(size, Image.BILINEAR)
    if upper:  # 上沿往下的一层微光
        fall = Image.new("L", (1, high))
        fall.putdata([round(255 * (0.20 - 0.10 * tone) * max(0.0, 1 - y / (20 * u)) ** 1.6) for y in range(high)])
        lay(im, (255, 255, 255, 255), (0, 0), fall.resize(size))
    mask = inner = cap(size, radius)
    for i, strong in enumerate((0.95 - 0.35 * tone, 0.42 - 0.2 * tone, 0.2 - 0.1 * tone, 0.09)):  # 边上的高光，越往里越淡
        outer, inner = inner, cap(size, radius, i + 1)
        lay(im, (255, 255, 255, 255), (0, 0), faded(ImageChops.multiply(ImageChops.subtract(outer, inner), light), strong))
    for i, strong in ((3, 0.035), (2, 0.06), (1, 0.15)):  # 手机屏幕陷在玻璃里，旁边有一点暗
        edge = Image.new("L", size)
        edge.paste(cap((size[0] - 2 * side + 2 * i, high - depth + i), phone + i), (side - i, depth - i))
        lay(im, (0, 0, 0, 255), (0, 0), faded(edge, strong))
    rest = ImageChops.multiply(ImageChops.invert(im.getchannel("A")), mask)
    im = ImageChops.multiply(im, Image.merge("RGBA", (mask,) * 4))
    im = ImageChops.lighter(im, Image.new("RGBA", size, (0, 0, 0, 1)))  # 圆角外面留一点看不见的底，好拖角
    rest = Image.merge("RGBA", (rest,) * 4)
    return (rest, im) if upper else (rest.transpose(Image.ROTATE_180), im.transpose(Image.ROTATE_180))


WORDS = {"home": "主屏幕", "apps": "最近的 App", "private": "打开隐私", "pin": "窗口置顶", "power": "锁屏", "volume-up": "音量 +", "volume-down": "音量 −", "silent": "静音"}


def between(wide, u):
    """右边四个按钮，一个到下一个多远。窗口很小时挤近一点，不碰到左边的圆点。"""
    return min(36, max(22, math.floor((wide / u - 136) / 1.5) / 2))


def places(wide, u):
    """工具栏上每个按钮的中心，从外框的左边算。"""
    step = between(wide, u)
    right = {name: wide - (28 + step * i) * u for i, name in enumerate(("pin", "private", "apps", "home"))}
    return {"close": 20 * u, "minimize": 41 * u, "zoom": 62 * u, **right}


@functools.lru_cache(48)
def bar_picture(u, tone, over, button, word, private=False, pinned=False, step=36):
    im = Image.new("RGBA", (round(420 * u), round(44 * u) + 2))
    glass_bar(im, im.width, u, tone, over, button, word, private, pinned, step)
    return im


class Pane:
    """玻璃上不跟着背景变的东西：高光、按钮、贴着手机的一圈暗边。算好一次，后面反复用。"""

    BEND = 6

    def __init__(self):
        self.key, self.parts = None, None

    @staticmethod
    def depth(side, top, radius):
        """上下两条带子有多高：要把手机的圆角包进去。"""
        c = corner_of(radius)[0]
        return top + c + 2, max(corner_of(radius + side)[0], side + c) + 2

    def set(self, w, h, side, top, radius, u, tone, over=None, button=None, private=False, pinned=False):
        """w、h 是手机屏幕的大小。圆角和按钮都是算好的小块，换大小时只要重新拼。"""
        tone = round(tone * 12) / 12
        key = (w, h, side, top, radius, u, tone, over, button, private, pinned)
        if key == self.key:
            return
        self.key = key
        self.w, self.h, self.side, self.top, self.radius, self.u = w, h, side, top, radius, u
        self.wide, self.high = w + 2 * side, h + top + side
        self.r_top, self.r_low = 24 * u, radius + side
        self.up, self.low = self.depth(side, top, radius)
        half = round(radius * 2)
        a_rest, a_over = (self._stretch(im, self.wide) for im in band(self.up, round(48 * u), half, side, top, u, tone, True))
        b_rest, b_over = (self._stretch(im, self.wide) for im in band(self.low, half + 2 * side, half, side, side, u, tone, False))
        mid = self.high - self.up - self.low
        self.parts = [((0, 0, self.wide, self.up), a_rest, a_over), ((0, self.high - self.low, self.wide, self.high), b_rest, b_over)]
        for x in (0, self.wide - side):
            line = (x, self.up - 1, x + side, self.up)
            self.parts.append(((x, self.up, x + side, self.up + mid), *(im.crop(line).resize((side, mid), Image.NEAREST) for im in (a_rest, a_over))))
        # 工具栏：左边三个圆点，右边一颗胶囊，中间空着
        step = between(self.wide, u)
        small = round((60 + 3 * step) * u)  # 胶囊占多宽，字再占 104
        room = self.wide - small - round(104 * u)
        word = over in WORDS and room > round((60 if over == "home" else 84) * u)
        bar = bar_picture(u, tone, over, button, word, private, pinned, step)
        n, m = round(76 * u), small + round(104 * u) if word else small
        for piece, x in ((bar.crop((0, 0, n, top)), 0), (bar.crop((bar.width - m, 0, bar.width, top)), self.wide - m)):
            inv = ImageChops.invert(piece.getchannel("A"))
            inv, box = Image.merge("RGBA", (inv,) * 4), (x, 0, x + piece.width, top)
            a_rest.paste(ImageChops.multiply(a_rest.crop(box), inv), box[:2])
            a_over.paste(ImageChops.add(ImageChops.multiply(a_over.crop(box), inv), piece), box[:2])

    @staticmethod
    def _stretch(im, wide):
        """两头的圆角不动，中间拉长。"""
        n = im.width // 2 - 8
        out = Image.new("RGBA", (wide, im.height))
        out.paste(im.crop((0, 0, n, im.height)), (0, 0))
        out.paste(im.crop((im.width - n, 0, im.width, im.height)), (wide - n, 0))
        middle = im.crop((n, 0, im.width - n, im.height))
        out.paste(grow(middle, (wide - 2 * n, im.height)), (n, 0))
        return out

    def draw(self, view, x, y, bend=1.0):
        """玻璃放在桌面的 (x, y)。返回几条带子：(位置, 图)，颜色已经乘过透明度。"""
        out = []
        for box, rest, over in self.parts:
            sheet = self._sheet(view, x, y, box, bend)
            out.append((box, ImageChops.add(ImageChops.multiply(sheet, rest), over)))
        return out

    def _sheet(self, view, x, y, box, bend):
        """这一条后面透过来的画面。先画一半大小（反正是模糊的），再放大。"""
        W, H, u, n = self.wide, self.high, self.u, self.BEND
        size = (box[2] - box[0], box[3] - box[1])
        half = (size[0] // 2 + 1, size[1] // 2 + 1)
        im = None
        for i in range(n):  # 从最外面一圈到里面，光拐弯越来越少
            d = round(8 * u * i / (n - 1) / 2)
            s = bend * 24 * u * (1 - math.sqrt(1 - (1 - i / (n - 1)) ** 2))
            zoom_x, zoom_y = (W - 2 * s) / W, (H - 2 * s) / H
            at = lambda px, py: (x + s + px * zoom_x, y + s + py * zoom_y)
            l, t = (d if box[0] == 0 else 0), (d if box[1] == 0 else 0)  # 这一圈在这条带子里占哪一块
            r, b = half[0] - (d if box[2] == W else 0), half[1] - (d if box[3] == H else 0)
            if r <= l or b <= t:
                break
            part = view.piece(view.clear if i < n - 2 else view.soft, (*at(box[0] + 2 * l, box[1] + 2 * t), *at(box[0] + 2 * r, box[1] + 2 * b)), (r - l, b - t))
            if im is None:
                im = part
            elif size[0] < W:
                im.paste(part, (l, t))
            else:
                upper = box[1] == 0
                mask = cap(part.size, (self.r_top if upper else self.r_low) / 2 - d)
                im.paste(part, (l, t), mask if upper else ImageOps.flip(mask))
        return grow(im, (half[0] * 2, half[1] * 2)).crop((0, 0, *size))


def glass_bar(im, wide, u, tone, over, button, label, private=False, pinned=False, step=36):
    """工具栏：三个圆点、四个按钮。按钮放在一颗小玻璃胶囊里。wide 是整个外框的宽。"""
    mid, items = 22 * u, 1.0
    ink = tuple(round(a + (b - a) * tone) for a, b in zip((66, 62, 60), (246, 246, 246)))
    # 胶囊
    w, h = round((42 + 3 * step) * u), round(30 * u)
    x, y, shape = round(wide - 7 * u) - w, round(mid - h / 2), pill((w, h))
    room = round(8 * u)
    dim = Image.new("L", (w + 2 * room, h + 2 * room))
    dim.paste(shape, (room, room + round(1.5 * u)))
    dim = dim.filter(ImageFilter.GaussianBlur(3 * u))
    dim.paste(0, (room, room), shape)
    lay(im, (0, 0, 0, 255), (x - room, y - room), faded(dim, 0.16 * items))
    lay(im, (255, 255, 255, 255), (x, y), faded(shape, (0.40 - 0.27 * tone) * items))
    light = slope(255, 110, 130, 235).resize((w, h), Image.BILINEAR)
    outer = shape
    for i, strong in enumerate((1.0, 0.4, 0.15)):
        inner = Image.new("L", (w, h))
        inner.paste(pill((w - 2 * i - 2, h - 2 * i - 2)), (i + 1, i + 1))
        lay(im, (255, 255, 255, 255), (x, y), faded(ImageChops.multiply(ImageChops.subtract(outer, inner), light), strong * (1 - 0.5 * tone) * items))
        outer = inner
    spots = {**places(wide, u), **{name: wide - (28 + step * i) * u for i, name in enumerate(("pin", "private", "apps", "home"))}}
    word = "关闭隐私" if over == "private" and private else "取消置顶" if over == "pin" and pinned else WORDS.get(over)
    if word and label:
        f = font("msyh.ttc", round(12 * u))
        note = Image.new("L", (math.ceil(f.getlength(word)) + 4, round(24 * u)))
        ImageDraw.Draw(note).text((note.width - 2, note.height / 2), word, font=f, fill=255, anchor="rm")
        lay(im, (*ink, 255), (round(x - 8 * u) - note.width, round(mid - note.height / 2)), note)
    lights = over in LIGHTS or button in LIGHTS
    for name, cx in spots.items():
        glyph = icon(name, u)
        if name in LIGHTS:
            r, g, b = LIGHTS[name][0]
            if button == name:
                r, g, b = round(r * 0.82), round(g * 0.82), round(b * 0.82)
            n = round(16 * u)
            disc = lamp(n, 6.4 * u)
            at = (round(cx - n / 2), round(mid - n / 2))
            lay(im, (0, 0, 0, 255), at, faded(lamp(n, 6.9 * u), 0.14 * items))
            lay(im, (b, g, r, 255), at, faded(disc, items))
            shine = ImageChops.multiply(ImageChops.subtract(disc, ImageChops.offset(disc, 0, max(1, round(1.2 * u)))), disc)
            lay(im, (255, 255, 255, 255), at, faded(shine, 0.45 * items))
            color, level = (10, 20, 60), 0.62 if lights else 0
        else:
            n, on = (round((step - 1) * u), round(25 * u)), (name == "private" and private) or (name == "pin" and pinned)
            if on:  # 打开着：白色的底、深色的图标，和 iPhone 控制中心一样
                at, plate_ = (round(cx - n[0] / 2), round(mid - n[1] / 2)), pill(n)
                lay(im, (0, 0, 0, 255), (at[0], at[1] + max(1, round(0.8 * u))), faded(plate_, 0.12))
                lay(im, (255, 255, 255, 255), at, faded(plate_, 0.78 if button == name else 0.94))
            elif name in (over, button):
                back, strong = ((0, 0, 0, 255), 0.15 if button == name else 0.075) if tone < 0.5 else ((255, 255, 255, 255), 0.26 if button == name else 0.15)
                lay(im, back, (round(cx - n[0] / 2), round(mid - n[1] / 2)), faded(pill(n), strong * items))
            color, level = (66, 62, 60) if on else ink, 1.0
        if level:
            lay(im, (*color, 255), (round(cx - glyph.width / 2), round(mid - glyph.height / 2)), faded(glyph, items * level))


@functools.lru_cache(16)
def lamp(n, r):
    return smooth((n, n), lambda d, t: d.ellipse((n * t / 2 - r * t, n * t / 2 - r * t, n * t / 2 + r * t, n * t / 2 + r * t), fill=255))


# ----- 机身侧边的按键 -----

# 在哪一边、中心在屏幕高度的哪里、多长：照 iPhone 15 Pro Max 的机身量的
KNOBS = {"silent": ("left", 0.196, 0.052), "volume-up": ("left", 0.300, 0.072), "volume-down": ("left", 0.393, 0.072), "power": ("right", 0.345, 0.113)}


@functools.lru_cache(256)
def knob_end(room, out, off, size, r):
    """按键的一头（圆角）。out：露出多少，off：从第几像素开始，都可以是小数，所以放大缩小时不会一格一格地跳。"""
    return smooth((room, size), lambda d, t: d.rounded_rectangle(((room - out) * t, off * t, (room + 4 * r + 2) * t, (size + 4 * r) * t), r * t, fill=255), 8)


@functools.lru_cache(128)
def knob(room, out, start, end, s, edge, state):
    """一个金属按键，从手机屏幕的边后面伸出来。room：屏幕外面有多宽；out：露出多少；start、end：从哪里到哪里；这三个的单位是八分之一像素。
    s：手机现在的大小。返回（颜色，形状，从第几像素开始），颜色顺序是 BGRA。state：over 鼠标在上面，down 按下去了。"""
    out, start, end = out / 8, start / 8, end / 8
    first = math.floor(start)
    long, thick, r = math.ceil(end) - first, max(out, 4.6 * s), min(1.9 * s, max(0.4, out))
    row = Image.new("RGB", (room * 4, 1))
    lift = {"over": 30, "down": -10}.get(state, 0)
    for x in range(room * 4):  # 从外到里：一条亮边、深色的金属、贴着屏幕的暗缝
        t = min(1.0, max(0.0, (x / 4 - (room - out)) / thick))
        grey = 156 - 330 * t if t < 0.22 else 83 - 18 * (t - 0.22) if t < 0.78 else 73 - 190 * (t - 0.78)
        row.putpixel((x, 0), tuple(max(0, min(255, round(grey + lift + warm))) for warm in (-3, 0, 3)))
    color = row.resize((room, long), Image.BOX)
    ends = Image.new("L", (1, long))  # 两头收暗一点，看着是圆的
    ends.putdata([round(100 * max(0.0, 1 - max(0.0, min(first + y + 0.5 - start, end - first - y - 0.5)) / (2.6 * s)) ** 1.5) for y in range(long)])
    color.paste((26, 25, 24), (0, 0), ends.resize((room, long)))
    color = color.convert("RGBA")
    size = max(2, min(long // 2, math.ceil(r + 2)))
    head, tail = knob_end(room, out, start - first, size, r), ImageOps.flip(knob_end(room, out, first + long - end, size, r))
    shape = head.crop((0, size - 1, room, size)).resize((room, long))
    shape.paste(head, (0, 0))
    shape.paste(tail, (0, long - size))
    turn = {"right": Image.FLIP_LEFT_RIGHT, "top": Image.TRANSPOSE, "bottom": Image.ROTATE_90}.get(edge)
    return (color, shape, first) if turn is None else (color.transpose(turn), shape.transpose(turn), first)


# ----- 隐私：磨砂玻璃 -----


@functools.lru_cache(1)
def grain():
    """磨砂的颗粒：很细的一层，加上稍微粗一点、很淡的一层。围着 24 上下变。只算一次，铺满用。"""
    fine, rough = Image.effect_noise((512, 512), 2.4), Image.effect_noise((512, 512), 128).filter(ImageFilter.GaussianBlur(1.1))
    return ImageChops.add(fine, rough.point([round(128 + (v - 128) * 0.05) for v in range(256)]), 1, -232).point([min(48, v) for v in range(256)])


class Frost:
    """盖在手机画面上的磨砂玻璃：画面化开成一片颜色，字和人都看不出来。level 是盖上了多少，0 到 1，中间每一步都是真的越来越糊。"""

    WIDE, BLUR = 40, 0.13  # 最糊的时候短边缩到多少个点；模糊的半径占短边多少
    LOW, HIGH, VIVID = 74, 238, 0.45  # 最暗和最亮变成多少；颜色鲜多少

    def __init__(self):
        self.key, self.sheet = None, None

    def _sheet(self, size):
        """玻璃本身的样子：细颗粒，左上角亮一点点，边上什么也没有。"""
        if self.key != size:
            sheet = slope(255, 90, 60, 0).resize(size, Image.BICUBIC).point([round(v * 12 / 255) for v in range(256)])
            rough = Image.new("L", size)
            for x in range(0, size[0], 512):
                for y in range(0, size[1], 512):
                    rough.paste(grain(), (x, y))
            sheet = ImageChops.add(sheet, rough)
            self.sheet, self.key = Image.merge("RGBA", (sheet, sheet, sheet, Image.new("L", size, 255))), size
        return self.sheet

    def small(self, size, level):
        """这一步要先缩到多大，再模糊多少个点。"""
        short = min(size)
        blur = self.BLUR * short * level ** 1.6
        k = min(short / self.WIDE, max(1.0, blur / 1.1))
        return (max(8, round(size[0] / k)), max(8, round(size[1] / k))), math.sqrt(max(0.0, blur * blur - (0.45 * k) ** 2)) / k

    def cover(self, im, size, level=1.0, bgr=False):
        """给画面盖上玻璃，放大成 size。im 是 RGB 或者 BGR 的，出来还是原来的顺序，多一层不透明的 A。"""
        small, blur = self.small(size, level)
        if im.size != small:
            im = im.resize(small, Image.BOX if im.width >= small[0] else Image.BILINEAR)
        grey = im.convert("L", (0.114, 0.587, 0.299, 0) if bgr else (0.299, 0.587, 0.114, 0))
        im = Image.blend(Image.merge("RGB", (grey, grey, grey)), im, 1 + self.VIVID * level)
        if blur > 0.15:
            im = im.filter(ImageFilter.GaussianBlur(blur))
        im = im.point([round(v + (self.LOW + v * (self.HIGH - self.LOW) / 255 - v) * level) for v in range(256)] * 3).convert("RGBA")
        if small != size:
            im = im._new(im.im.resize(size, Image.BICUBIC, (0, 0, *small)))
        done = ImageChops.add(im, self._sheet(size), 1, -24)
        return done if level >= 1 else Image.blend(im, done, level)


user32.PrintWindow.argtypes = [wt.HWND, wt.HANDLE, wt.UINT]
gdi32.SetStretchBltMode.argtypes = [wt.HANDLE, ctypes.c_int]
user32.GetWindow.argtypes, user32.GetWindow.restype = [wt.HWND, wt.UINT], wt.HWND
gdi32.StretchBlt.argtypes = [wt.HANDLE, *[ctypes.c_int] * 4, wt.HANDLE, *[ctypes.c_int] * 4, wt.DWORD]


class Behind(threading.Thread):
    """窗口后面有什么。截屏会把我们自己也截进去，所以直接向后面的每个窗口要它的画面，按前后顺序叠在桌面上。
    只在鼠标移过来、外框露出来的时候看；画面缩小以后只留在内存里，给玻璃用，不存也不发。"""

    ROOM = 100  # 四周多拼一圈，拖窗口、放大时不用等

    def __init__(self, hwnd, tell):
        super().__init__(daemon=True)
        self.hwnd, self.tell, self.on = hwnd, tell, threading.Event()
        self.place, self.u, self.quick, self.begun = None, 1.0, False, False
        self.view = View4(Image.new("RGBA", (8, 8), (238, 236, 235, 255)), 0, 0, 0.0, 1.0)  # 还没看到之前用素色
        self.view.n = 0
        self.kept = {}  # 窗口：(位置, 缩小的画面, 什么时候拿的, 花了多久)

    def follow(self, on, place, u, quick):
        """place：外框在桌面上的位置和大小。quick：外框正露着，看勤一点。"""
        self.place, self.u, self.quick = place, u, quick
        if on:
            self.on.set()
            if not self.begun:
                self.begun = True
                self.start()
        else:
            self.on.clear()

    def run(self):
        while True:
            try:
                self._watch()
            except Exception:
                log("looking behind the window stopped, trying again: " + traceback.format_exc()[-300:])
                time.sleep(3)

    def _watch(self):
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        self.big, self.little = Layer(0), Layer(0)
        tone, before, n, at, listed, windows, wrong = None, None, self.view.n, 0.0, 0.0, [], 0
        while True:
            self.on.wait()
            began = time.time()
            try:
                if began - listed > 0.2:
                    listed, windows = began, self._windows()
                left, top, small = self._put_together(windows, began)
                x, y, w, h = self.place
                u, k = self.u, View4.K
                # 工具栏后面亮不亮：亮就用浅色玻璃、深色图标，暗就反过来，中间慢慢换
                bar = small.crop(((x - left) // k, (y - top) // k, (x + w - left) // k, round((y + 44 * u - top) / k)))
                grey = bar.convert("RGB").convert("L").resize((1, 1), Image.BOX).getpixel((0, 0))
                if tone is None:
                    goal = tone = 1.0 if grey < 118 else 0.0
                elif not 104 < grey < 132:
                    goal = 1.0 if grey < 118 else 0.0
                step = min(0.1, began - at) / 0.3
                new_tone = min(goal, tone + step) if goal > tone else max(goal, tone - step)
                at, now = began, (left, top, small.tobytes())
                changed = now != before or new_tone != tone
                if changed:
                    before, tone, n = now, new_tone, n + 1
                    view = View4(small, left, top, tone, u)
                    view.n = n
                    self.view = view
                    self.tell()
            except Exception:
                changed, wrong = False, wrong + 1
                if wrong in (1, 100):
                    log("cannot look behind the window: " + traceback.format_exc()[-300:])
            time.sleep(max(0.004, (0.4 if not self.quick else 0.02 if changed else 0.05) - (time.time() - began)))

    def _windows(self):
        """后面有哪些窗口，从前到后，最后是桌面。"""
        found, at, own = [], self.hwnd, win32api.GetCurrentProcessId()
        x, y, w, h = self.place
        for _ in range(2000):
            at = user32.GetWindow(at, wc.GW_HWNDNEXT)
            if not at:
                break
            if not user32.IsWindowVisible(at) or user32.IsIconic(at):
                continue
            box, hidden = wt.RECT(), wt.DWORD()
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(at), 9, ctypes.byref(box), 16):
                continue
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wt.HWND(at), 14, ctypes.byref(hidden), 4)
            box = box.left, box.top, box.right, box.bottom
            if hidden.value or box[2] - box[0] < 30 or box[3] - box[1] < 30 or win32process.GetWindowThreadProcessId(at)[1] == own:
                continue
            desk = win32gui.GetClassName(at) == "Progman"
            style = win32gui.GetWindowLong(at, wc.GWL_EXSTYLE)
            if style & wc.WS_EX_TRANSPARENT and not desk:
                continue
            if style & wc.WS_EX_LAYERED and not user32.GetLayeredWindowAttributes(wt.HWND(at), None, None, None):
                continue  # 形状不规则的浮层、影子
            full = not user32.IsZoomed(at) and not desk
            found.append((at, box, desk, full))
            if desk:
                break
            if box[0] <= x and box[1] <= y and box[2] >= x + w and box[3] >= y + h and not full:
                break
        for old in set(self.kept) - {one[0] for one in found}:
            del self.kept[old]
        return found

    def _put_together(self, windows, now):
        k, room, (x, y, w, h) = View4.K, self.ROOM, self.place
        left, top = (x - room) // k * k, (y - room) // k * k
        size = ((w + 2 * room) // k + 1, (h + 2 * room) // k + 1)
        out = Image.new("RGBA", size, (60, 58, 56, 255))
        for hwnd, box, desk, round_corners in reversed(windows):
            if box[0] >= left + size[0] * k or box[1] >= top + size[1] * k or box[2] <= left or box[3] <= top:
                continue
            kept = self.kept.get(hwnd)
            old = kept is None or now - kept[1] > (15 if desk else max(0.15, 12 * kept[2])) or kept[3] != (box[2] - box[0], box[3] - box[1])
            if old and not user32.IsHungAppWindow(hwnd):
                a = time.time()
                im = self._ask(hwnd, box)
                if im is not None:
                    self.kept[hwnd] = kept = im, now, time.time() - a, (box[2] - box[0], box[3] - box[1])
            if kept is None:
                continue
            im, at = kept[0], ((box[0] - left) // k, (box[1] - top) // k)
            out.paste(im, at, rounded(im.size, 3) if round_corners and min(im.size) > 20 else None)
        return left, top, out

    def _ask(self, hwnd, box):
        """向一个窗口要它现在的画面，缩小到四分之一。"""
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        size, k = (r - l, b - t), View4.K
        self.big.room(size)
        if not user32.PrintWindow(hwnd, self.big.dc, 2):
            return None
        wide, high = box[2] - box[0], box[3] - box[1]
        small = max(1, wide // k), max(1, high // k)
        paper = self.little.room(small)
        gdi32.SetStretchBltMode(self.little.dc, 4)
        gdi32.StretchBlt(self.little.dc, 0, 0, *small, self.big.dc, box[0] - l, box[1] - t, wide, high, 0x00CC0020)
        gdi32.GdiFlush()
        im = paper.crop((0, 0, *small))
        im.putalpha(255)
        return im


# ----- 把点击和按键按顺序发给手机 -----


class Finger:
    """手机在拍的时候，平常的触摸送不到。这时电脑当一个蓝牙鼠标，iPhone 的辅助触控把它当手指。只在拍的时候开着。"""

    command = [str(HERE / "phone_finger.exe")]

    def __init__(self, tell):
        self.tell, self.job, self.ready, self.dead, self.began = tell, None, False, False, 0.0
        self.down_at, self.spot, self.taps = None, None, 0  # 什么时候按下的；最后的位置；这次一共点了几下

    def start(self):
        if self.job:
            return
        self.ready, self.dead, self.began, self.down_at, self.spot, self.taps = False, False, time.time(), None, None, 0
        try:
            self.job = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            self.dead = True
            return log(f"Bluetooth touch: {type(exc).__name__}")
        threading.Thread(target=self._listen, args=(self.job,), daemon=True).start()

    def _listen(self, job):
        for line in job.stdout:
            word = line.decode("utf-8", "replace").strip()
            if job is not self.job:
                return
            if word.startswith("phone "):
                if self.ready != (word != "phone 0"):
                    self.ready = not self.ready
                    log("Bluetooth touch ready after %.1f s" % (time.time() - self.began) if self.ready else "Bluetooth touch gone")
                    self.tell()
            elif word.startswith(("trouble", "again")):
                log("Bluetooth touch: " + word)
        if job is self.job:  # 自己停了：电脑没开蓝牙，或者 Windows 不让
            self.ready, self.dead = False, True
            log("Bluetooth touch: program ended")
            self.tell()

    def _say(self, words):
        job = self.job
        try:
            job.stdin.write((words + "\n").encode())
        except (OSError, ValueError, AttributeError):
            self.ready = False

    def show(self):
        self._say("show")  # 十分钟内，没配对过的手机也能在蓝牙列表里看到这台电脑

    def put(self, x, y, held):
        spot = (round(min(max(x, 0), 1) * 32767), round(min(max(y, 0), 1) * 32767))
        self.taps += held and self.down_at is None
        if held and self.down_at is None:
            if spot != self.spot:  # 先到位再按下
                self._say("%d %d 0" % spot)
                time.sleep(0.03)
            self.down_at = time.time()
        elif not held and self.down_at is not None:
            time.sleep(max(0.0, self.down_at + 0.07 - time.time()))  # 太快的一下，手机不当点击
            self.down_at = None
        self.spot = spot
        self._say("%d %d %d" % (*spot, held))

    def stop(self):
        if self.job:
            if self.down_at is not None:
                self._say("%d %d 0" % self.spot)
            job, self.job, self.ready, self.down_at = self.job, None, False, None
            try:
                job.stdin.close()  # 它自己会停
            except OSError:
                pass


class Mirror:
    """手机的「屏幕镜像」：相机开着时也有流畅的画面。要在手机的控制中心里选 Phone Window 才会来。

    接收是另一个程序（phone_airplay.py），这里只把它送来的画面解开。"""

    command = [os.path.join(sys.base_prefix, "python.exe"), "-I", str(HERE / "phone_airplay.py")]

    def __init__(self, tell):
        self.tell, self.job, self.frame, self.count, self.at, self.begun = tell, None, None, 0, 0.0, 0.0

    def start(self):
        if self.job or time.time() - self.begun < 20:  # 出错自己停了，也不要一直重开
            return
        self.begun = time.time()
        try:
            self.job = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            return log(f"mirroring: {type(exc).__name__}")
        threading.Thread(target=self._listen, args=(self.job,), daemon=True).start()

    def _listen(self, job):
        decoder, began, first = None, 0.0, 0
        while job is self.job:
            head = job.stdout.read(4)
            if len(head) < 4:
                break
            body = job.stdout.read(int.from_bytes(head, "big"))
            kind, data = body[:1], body[1:]
            if kind == b"V":
                if decoder is None:
                    decoder = av.CodecContext.create("h264", "r")
                    decoder.thread_count, decoder.thread_type = 4, "SLICE"
                if self.frame is None:
                    began, first = time.time(), self.count
                try:
                    frames = decoder.decode(av.Packet(data[1:]))
                except av.error.FFmpegError:  # 少了一张，等下一张
                    continue
                for frame in frames:
                    self.frame, self.at, self.count = frame, time.time(), self.count + 1
                if frames:
                    self.tell()
            elif kind == b"S":
                words = data.decode("utf-8", "replace")
                if words in ("disconnected", "paused 1"):
                    if self.frame is not None:
                        log("mirroring: %d pictures in %.0f s" % (self.count - first, time.time() - began))
                    self.frame = None
                    if words == "disconnected":  # 只是停一下的话，接着用原来的解码器
                        decoder = None
                    self.tell()
                if words.split()[0] in ("connected", "disconnected", "asked", "learned", "trouble", "size", "log", "sound"):
                    log("mirroring: " + words)
        if job is self.job:
            self.job = self.frame = None
            log("mirroring: receiver ended")
            self.tell()

    def stop(self):
        job, self.job, self.frame = self.job, None, None
        if job:
            try:
                job.stdin.close()  # 它自己会停，手机上的镜像也就断开
            except OSError:
                pass


class Hands(threading.Thread):
    finger = None

    def __init__(self):
        super().__init__(daemon=True)
        self.jobs, self.ready, self.conn = [], threading.Condition(), None
        self.told = False

    def add(self, kind, path=None, payload=None):
        with self.ready:
            i = len(self.jobs) - 1
            while kind in ("move", "hover") and i >= 0 and self.jobs[i][0] in ("move", "hover") and self.jobs[i][0] != kind:
                i -= 1
            if kind in ("move", "hover") and i >= 0 and self.jobs[i][0] == kind:
                self.jobs[i] = (kind, path, payload)  # 只留最新的位置，不会越积越慢
            else:
                self.jobs.append((kind, path, payload))
            self.ready.notify()

    def hover(self, x, y):
        # 手机上的鼠标箭头跟过来（只有位置，不会按下任何东西）
        self.add("hover", "/key", {"pointer": [round(x, 5), round(y, 5)]})

    def touch(self, kind, x, y):
        point = {"type": "release" if kind == "up" else "contact", "x": int(min(max(x, 0), 1) * 65535), "y": int(min(max(y, 0), 1) * 65535)}
        self.add("move" if kind == "move" else "touch", "/touch", point)

    def button(self, name):
        self.add("button", "/button", {"name": name, "state": "press"})

    def wait(self, seconds):
        self.add("wait", None, seconds)

    def clear(self):
        with self.ready:
            self.jobs.clear()

    def run(self):
        while True:
            with self.ready:
                while not self.jobs:
                    self.ready.wait()
                kind, path, payload = self.jobs.pop(0)
            if kind == "wait":
                time.sleep(payload)
                continue
            finger = self.finger
            if finger and finger.ready and kind in ("touch", "move", "hover"):
                if kind == "hover":
                    finger.put(*payload["pointer"], finger.down_at is not None)
                else:
                    finger.put(payload["x"] / 65535, payload["y"] / 65535, payload["type"] == "contact")
                continue
            for last in (False, True):
                try:
                    if self.conn is None:
                        self.conn = http.client.HTTPConnection("127.0.0.1", phone_link.PORT, timeout=5)
                    self.conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"} | phone_link.headers())
                    answer = self.conn.getresponse()
                    answer.read()
                    if kind == "touch" and not self.told:  # 只记有没有送到，不记点了哪里
                        self.told = True
                        log(f"first click sent, answer {answer.status}")
                    break
                except (OSError, http.client.HTTPException) as exc:
                    self.conn = None
                    if last:
                        log(f"{kind} not sent: {type(exc).__name__}")


# 键盘上的位置（扫描码）对应手机要的编号
SCAN = {0x01: 0x29, 0x0C: 0x2D, 0x0D: 0x2E, 0x0E: 0x2A, 0x0F: 0x2B, 0x1A: 0x2F, 0x1B: 0x30, 0x1C: 0x28, 0x1D: 0xE3, 0x27: 0x33, 0x28: 0x34, 0x29: 0x35, 0x2A: 0xE1, 0x2B: 0x31, 0x33: 0x36, 0x34: 0x37, 0x35: 0x38, 0x36: 0xE5, 0x38: 0xE2, 0x39: 0x2C, 0x3A: 0x39}
SCAN |= {0x02 + i: 0x1E + i for i in range(10)}
for _row, _keys in ((0x10, "qwertyuiop"), (0x1E, "asdfghjkl"), (0x2C, "zxcvbnm")):
    SCAN |= {_row + i: 0x04 + ord(ch) - 97 for i, ch in enumerate(_keys)}
EXTENDED = {0x48: 0x52, 0x50: 0x51, 0x4B: 0x50, 0x4D: 0x4F, 0x1D: 0xE3, 0x38: 0xE6, 0x53: 0x4C, 0x47: 0x4A, 0x4F: 0x4D, 0x1C: 0x28}


# ----- 连接手机、解锁 -----


class Grey:
    """一张画面的明暗，直接从视频里读，不用先变成图片（那要 20 毫秒，画面会顿一下）。"""

    size = (1290, 2796)

    def __init__(self, frame):
        plane = frame.planes[0]
        self.data, self.line = bytes(plane), plane.line_size
        self.full = int(frame.color_range) == 2

    def getpixel(self, spot):
        level = self.data[spot[1] * self.line + spot[0]]
        return level if self.full else min(255, max(0, round((level - 16) * 255 / 219)))


class View(LiveView):
    """手机的实时画面，加上手机现在转到了哪个方向（把画面顺时针转多少度才是正的）。"""

    rotation = 0
    online = True  # 画面程序说手机还在不在
    tell = None  # 有新画面时叫谁
    camera, parked, back = None, False, False  # 手机正在用 camera 还是 microphone，画面先停着；手机锁着；画面就要回来了
    refused = 0.0  # 什么时候想接回画面、手机没答应
    shot = None  # 手机在拍的时候没有视频，来的是一张张截图

    def alive(self):
        """连着没有。手机屏幕不动时一帧都不会来，所以不能看"多久没有新画面"。"""
        return self.frame is not None and self.online

    def _turn(self, data):
        config = json.loads(data)
        turn = config.get("rotation", (config.get("display") or {}).get("rotation"))
        if turn in (0, 90, 180, -90):
            self.rotation = turn

    def _read(self):
        self._turn(up.open_page(up.HOST + "/codec", timeout=10).read())
        self.online = True
        decoder = self._decoder()
        with up.open_page(up.HOST + "/stream.bin", timeout=1800) as stream:
            self.back = True
            while not self.stopped:
                head = stream.read(4)
                if len(head) < 4:
                    raise EOFError("video stream ended")
                body = stream.read(int.from_bytes(head, "big"))
                kind, data = body[0], body[1:]
                if kind in (3, 4):
                    self._turn(data)
                if kind == 5:
                    state = json.loads(data)
                    self.online = bool(state.get("online", True))
                    if state.get("camera"):
                        self.camera, self.parked, self.back = state["camera"], bool(state.get("locked")), False
                        if state.get("refused"):
                            self.refused = time.time()
                        if self.parked:
                            self.shot = None
                    else:
                        self.back = True  # 等第一张新画面到了再换
                    if self.tell:
                        self.tell()
                if kind == 6 and self.camera and not self.parked:
                    self.shot = Image.open(io.BytesIO(data)).convert("RGB")
                    if self.tell:
                        self.tell()
                if kind > 2:
                    continue
                if kind == 2:
                    decoder = self._decoder()
                for frame in decoder.decode(av.Packet(data)):
                    with self.lock:
                        self.frame, self.at, self.count = frame, time.time(), self.count + 1
                        if self.back:
                            self.camera, self.parked, self.back, self.shot = None, False, False, None
                    if self.tell:
                        self.tell()  # 马上告诉窗口，不等下一次查看


class Link:
    power, powered = None, 0.0  # 手机的电量：(多少, 在不在充电)；上次问的时间
    """在后台连接、看画面、解锁。窗口只读这里的结果。"""

    def __init__(self, hands, on_frame):
        self.hands, self.on_frame = hands, on_frame
        self.live, self.server = None, None
        self.busy, self.text, self.error, self.wrong = False, "", "", 0
        self.digits = 4  # 密码是几位，窗口告诉它
        self.page = None  # 手机停在输密码的画面时：密码是几位
        self.light = None  # 画面最亮的地方，None = 没有画面
        self.locked, self.locked_asked = None, 0.0  # 画面黑了或者像密码页的时候问来的：手机锁着没有；None = 还不知道，"?" = 手机不回答
        self.wary = False  # 窗口停在锁屏页：屏幕亮了也先问一句，来通知的时候也会亮
        self.done = 0  # 每次成功进到画面加 1
        self.jobs = queue.Queue()
        self.silent = 0
        self.noted, self.again_at = 0, 0.0  # 画面程序的话读到了哪里；上次重连是什么时候
        self.box, self.spare = None, None  # 看管画面程序的盒子；提前备好、等着开始的下一个画面程序
        self.acted = 0.0  # 上次按手机的时间
        self.filming = 0.0  # 连的时候手机开着相机、不让连：从什么时候开始的
        self.jobs.put(("get_ready", ()))
        threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()

    # 给 unlock_phone.unlock 用的三个动作
    def image(self):
        start = time.time()
        while time.time() - start < 6:
            live = self.live
            # 按过以后要等一张更新的；0.35 秒都没有新的，就是屏幕没动，最后一张就是现在的样子
            if live and live.alive() and (live.at > self.acted or time.time() - self.acted > 0.35):
                im = live.image()
                if im is not None:
                    return im.convert("L")
            time.sleep(0.01)
        raise up.Stop("看不到手机画面")

    def post(self, path, payload):
        up.RealPhone.post(self, path, payload)
        self.acted = time.time()

    def _ask(self, payload, answer, seconds):
        """请画面程序做一件事，它在自己的记录里回答；返回回答后面的字，没等到就是 None。"""
        try:
            size = SCREEN_LOG.stat().st_size
            up.open_page(up.HOST + "/key", payload, timeout=1).read()
            start = time.time()
            while time.time() - start < seconds:
                with SCREEN_LOG.open("rb") as f:
                    f.seek(size)
                    for line in f.read().split(b"\n")[:-1]:
                        if line.startswith(answer):
                            return line[len(answer):].strip()
                time.sleep(0.015)
        except (OSError, http.client.HTTPException):
            pass
        return None

    def keyboard(self):
        """给手机插上一个键盘。插着的时候手机不会弹出屏幕键盘，所以只在输密码时插。"""
        up.RealPhone.post(self, "/key", {"keyboard": "on"})

    def unlocked(self):
        """直接问手机锁着没有。问不到就当作不知道，继续看画面。"""
        return self._ask({"ask": "lock"}, b"phone locked:", 2.5) == b"False"

    def sleep(self, seconds):
        time.sleep(seconds)

    def _work(self):
        while True:
            name, args = self.jobs.get()
            self.busy, self.error = True, ""
            try:
                getattr(self, "_" + name)(*args)
            except up.WrongCode:
                self.wrong += 1
                log("the phone did not take the passcode")
                self.error = "密码不对，再输一次" if self.wrong < 3 else "密码又不对，先停一下，想好再输"
            except up.Stop as stop:
                self.error = str(stop).split("，")[0]
                log("stopped: " + self.error)
            except Exception as exc:  # 不写出内容，只写在哪一行
                where = traceback.extract_tb(exc.__traceback__)[-1]
                log(f"{type(exc).__name__} at {Path(where.filename).name}:{where.lineno}")
                self.error = "出了点问题，再试一次"
            finally:
                args = None
                self.busy, self.text = False, ""

    def _start(self, *how):
        """开一个画面程序，放进它自己的盒子里：窗口没了，它也跟着没。"""
        old = SCREEN_LOG.exists() and SCREEN_LOG.stat().st_size > 300_000
        with SCREEN_LOG.open("wb" if old and self.server is None else "ab") as notes:  # 它说的话（不含按了什么键）
            self.noted = notes.seek(0, 2)
            server = subprocess.Popen(
                [str(Path(sys.executable).with_name("python.exe")), "-u", "-W", "ignore", str(HERE / "phone_screen.py"), *how],
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdin=subprocess.PIPE,
                stdout=notes,
                stderr=notes,
            )
        box = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(box, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(box, win32job.JobObjectExtendedLimitInformation, info)
        win32job.AssignProcessToJobObject(box, int(server._handle))
        return server, box

    def _said(self):
        """这一次的画面程序说过的话。"""
        try:
            with SCREEN_LOG.open("rb") as f:
                f.seek(self.noted)
                return f.read(400_000)
        except OSError:
            return b""

    def _get_ready(self):
        """备好下一个画面程序：先把该读的都读进来，要用时一句话就开始，省两秒。它在这之前不碰手机。"""
        if self.server is None and (self.spare is None or self.spare[0].poll() is not None):
            self.spare = self._start("serve", "wait")

    def _take_spare(self):
        spare, self.spare = self.spare, None
        if spare is None or spare[0].poll() is not None:
            return None
        try:
            spare[0].stdin.write(b"go\n")
            spare[0].stdin.flush()
        except OSError:
            return None
        return spare

    def _connect(self):
        if self.live and self.live.alive():
            return self._take_back()
        self.text, began = "正在连接手机", time.time()
        self._drop_live()
        if not up.screen_running():
            for attempt in range(3):
                self._stop_server()
                self.server, self.box = self._take_spare() or self._start("serve")
                start = time.time()
                while time.time() - start < 25 and self.server.poll() is None and not up.screen_running():
                    time.sleep(0.03)
                if up.screen_running():
                    break
                if b"microphone is in use" in self._said():  # 苹果不让一边拍一边看
                    self._stop_server()
                    self.filming = self.filming or time.time()
                    raise up.Stop("手机正在用相机，用完再试")
                self.text = "再找一次手机"
            else:
                self._stop_server()
                raise up.Stop("找不到手机，点亮手机再试")
        self.live = View()
        self.live.tell = self.on_frame
        start = time.time()
        while self.live.image() is None:
            if time.time() - start > 15:
                self._drop_live()
                raise up.Stop("画面没有出来，再试一次")
            time.sleep(0.05)
        self.post("/key", {"usages": []})  # 先打开输入通道，不然第一下滑动会被当成点击
        self.hands.told = False
        self.filming = 0.0
        log("connected in %.1f s" % (time.time() - began))

    def _take_back(self):
        """手机正在用相机，画面让开了：要操作手机，先把画面接回来。"""
        if getattr(self.live, "camera", None):
            self.text, start = "正在接回画面", time.time()
            self.post("/key", {"camera": "take"})
            while self.live.camera and self.live.refused < start and time.time() - start < 6:
                time.sleep(0.03)
            if self.live.camera:
                raise up.Stop("手机正在用相机，用完再试")

    def _open_page(self):
        """点亮，打开输密码的画面，返回密码是几位。手机没锁时返回 None。"""
        self.text, began = "正在点亮手机", time.time()
        trouble, dark = None, False
        slept = plugged = False
        for turn, (step, wait) in enumerate((("look", 0), ("home", 1.2), ("home", 3.6), ("swipe", 1.5), ("home", 3.0))):
            if step == "home":
                self.post("/button", {"name": "home", "state": "press"})
                if turn > 1 and not plugged:
                    plugged = True
                    self.keyboard()  # 输密码用插上的键盘，解锁后在 _show 里拔掉
            elif step == "swipe":
                up.swipe_up(self)
            start = asked = time.time()
            while True:
                if turn > 1 and time.time() - asked > 0.5:  # 面容可能已经解锁了
                    if self.unlocked():
                        break
                    asked = time.time()
                try:
                    trouble, im = None, self.image()
                except up.Stop as stop:
                    trouble = stop
                    break
                self.page = self._asks(im)
                if self.page:
                    if not plugged:
                        self.keyboard()
                    log("passcode page after %.1f s (%s %d)" % (time.time() - began, step, turn))
                    return self.page
                dark, past = im.getextrema()[1] < 12, time.time() - start
                if past >= wait or (turn == 1 and slept and not dark and past > 0.45):  # 刚点亮：接着按第二下，不多等
                    break
                time.sleep(0.03)
            if turn > 1 and not trouble and up.dots(im, 10 - self.digits) is not None and not self.unlocked():  # 锁着，要的位数却不一样：说清楚，不乱输
                raise up.Stop(f"手机要 {10 - self.digits} 位密码，这里记的是 {self.digits} 位")
            slept = slept or (step == "look" and (dark or bool(trouble)))
            if not trouble and not dark and self.unlocked():  # 本来就没锁，或者面容解锁了
                log("not locked, seen after %.1f s" % (time.time() - began))
                return None
        if trouble:
            raise trouble
        return None

    def _asks(self, im):
        return self.digits if up.dots(im, self.digits) is not None else None

    def _prepare(self):
        """输第一位时就开始：先把手机连上、点亮。"""
        self._connect()
        self._open_page()

    def _unlock(self, code):
        self._connect()
        if self._open_page() == len(code):
            self.text, began = "正在解锁", time.time()
            up.unlock(self, code)
            log("unlocked in %.1f s" % (time.time() - began))
            self.wrong = 0
        elif self.page:
            raise up.Stop(f"手机密码是 {self.page} 位")
        self.page = None
        self.done += 1

    def _warm(self):
        """鼠标移过来时先悄悄连上，这样输完密码很快就能打开。连不上不提示。"""
        try:
            self._connect()
            time.sleep(0.1)
        except up.Stop as stop:
            log("not reachable: " + str(stop).split("，")[0])

    def _view(self):
        self._connect()
        start = time.time()
        while self.light is None and time.time() - start < 0.8:
            time.sleep(0.02)
        if self.light is not None and self.light < 12:
            self.text = "正在点亮手机"
            self.post("/button", {"name": "home", "state": "press"})
            time.sleep(1.5)
        self.done += 1

    def _rest(self):
        self._drop_live()
        self._stop_server()
        log("resting")
        self._get_ready()

    def do(self, name, *args):
        self.jobs.put((name, args))

    def _drop_live(self):
        if self.live:
            self.live.stopped = True
        self.live, self.light, self.page = None, None, None

    def _put_pointer_away(self):
        """走之前把手机上的鼠标收好，辅助触控关回去，不然手机上会留下一个灰色圆钮。"""
        if up.screen_running() and self._ask({"pointer": "off"}, b"pointer put away", 5) is None:
            log("the pointer was not put away")

    def _stop_server(self):
        if self.server:
            self._put_pointer_away()
        if self.server and self.server.poll() is None:
            subprocess.run(["taskkill", "/PID", str(self.server.pid), "/T", "/F"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if self.server:
            try:
                win32job.TerminateJobObject(self.box, 0)  # 看管它的小程序先没了也能停掉
            except win32job.error:
                pass
            start = time.time()
            while up.screen_running() and time.time() - start < 4:
                time.sleep(0.1)
        self.server = None

    def _again(self):
        """点击送不到手机了：换一个新的画面程序，画面和触摸一起接回来。"""
        self.text = "正在重新连接"
        log("connecting again")
        self._drop_live()
        self._stop_server()
        self._connect()

    def _check_server(self):
        """每秒核对一次：手机转到了哪个方向；有没有点击送不出去。"""
        live = self.live
        try:
            live._turn(up.open_page(up.HOST + "/codec", timeout=2).read())
            self.silent = 0
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            self.silent += 1
            if self.silent >= 3 and live:  # 画面程序三次都不回答
                live.online = False
        if self.server is None:
            return
        try:
            with SCREEN_LOG.open("rb") as f:
                f.seek(self.noted)
                new = f.read(400_000)
        except OSError:
            return
        self.noted += len(new)
        if (b"dispatch failed" in new or b"hid worker crashed" in new) and time.time() - self.again_at > 15:
            self.again_at = time.time()
            log("touch does not arrive")
            self.do("again")

    def _watch(self):
        """看手机现在是黑屏、在输密码的画面，还是正常画面；有新画面就告诉窗口。"""
        count, checked, asked = -1, 0.0, 0.0
        while True:
            live = self.live
            told = getattr(live, "tell", None)  # 有新画面时它自己会说
            time.sleep(0.04 if told else 0.008)
            if live is None:
                time.sleep(0.1)
                continue
            if live.count != count and not told:
                count = live.count
                self.on_frame()
            if time.time() - checked < 0.4:
                continue
            checked = time.time()
            if checked - self.powered > (240 if self.power else 45) and live.alive() and not self.busy:  # 电量，画在锁屏页上
                self.powered = checked
                try:
                    level, charging = (self._ask({"ask": "battery"}, b"phone battery:", 1.5) or b"").split()
                    self.power = (int(level), charging == b"True")
                except ValueError:
                    self.power = None
            if checked - asked > 1 and not self.busy:
                asked = checked
                self._check_server()
            frame = live.frame
            if frame is None or not live.alive():
                self.light = None
                continue
            try:
                small = frame.reformat(width=162, height=352).to_image().convert("L")
                self.light = small.getextrema()[1]
                page = None
                if self.light >= 12 and not self.busy:
                    im = Grey(frame) if told else live.image().convert("L")
                    page = self._asks(im) if im else None
                if self.light >= 12 and not page and not self.wary:
                    self.locked = None
                elif not self.busy and (not self.locked or (self.wary and self.light >= 12)) and checked - self.locked_asked > 0.7:
                    answer = self._ask({"ask": "lock"}, b"phone locked:", 1)
                    self.locked, self.locked_asked = {b"True": True, b"False": False}.get(answer, "?"), checked
                if not self.busy:
                    self.page = page if self.locked else None
            except Exception as exc:
                log("watch: " + type(exc).__name__)


# ----- 锁屏页 -----


def wallpaper(size=(923, 2000)):
    """自己的壁纸（wallpaper.jpg），没有就画一张安静的灰色。"""
    try:
        with Image.open(WALL) as im:
            return ImageOps.fit(im.convert("RGB"), size, Image.LANCZOS)
    except OSError:
        pass
    small = (92, 200)
    base = Image.linear_gradient("L").resize(small)
    glow = Image.radial_gradient("L").resize((190, 190))  # 中间暗，四周亮
    rim = glow.getpixel((95, 0))
    light = Image.new("L", small, rim)
    light.paste(glow, (-49, -60))
    base = ImageChops.add(base.point([round(92 - v * 0.2) for v in range(256)]), light.point([round(46 * (t := max(0.0, 1 - v / rim)) * t * (3 - 2 * t)) for v in range(256)]))
    im = Image.merge("RGB", [base.point([min(255, round(v * k)) for v in range(256)]) for k in (0.98, 1.0, 1.05)])
    im = im.resize(size, Image.BICUBIC)
    grain = Image.effect_noise(size, 5).convert("L")  # 一点点颗粒，不然看得出一条条的色带
    return Image.blend(im, ImageChops.overlay(im, Image.merge("RGB", [grain] * 3)), 0.5)


@functools.lru_cache(1)
def lock_pictures():
    """锁屏页的三张图，都是这里画的：壁纸；加上按键和灵动岛；字的形状（标题、Emergency、Cancel、Wi-Fi）。"""
    wall = wallpaper()
    soft_wall = wall.filter(ImageFilter.GaussianBlur(28))
    keys = soft_wall.point([round(v * 0.82) for v in range(256)] * 3)
    ink = Image.new("L", wall.size)
    disc = smooth((190, 190), lambda d, t: d.ellipse((0, 0, 190 * t - 1, 190 * t - 1), fill=255))
    plate = Image.blend(soft_wall, Image.new("RGB", wall.size, (255, 255, 255)), 0.2)
    d, di = ImageDraw.Draw(keys), ImageDraw.Draw(ink)
    letters = dict(zip("23456789", ("ABC", "DEF", "GHI", "JKL", "MNO", "PQRS", "TUV", "WXYZ")))
    for k, (x, y) in LockPage.KEYS.items():
        at = (round(x - 95), round(y - 95))
        keys.paste(plate.crop((*at, at[0] + 190, at[1] + 190)), at, disc)
        d.text((x, y if k in "0" else y - 15), k, font=font("SegUIVar.ttf", 80, 400), fill=(255, 255, 255), anchor="mm")
        if k in letters:
            wide = [(ch, font("SegUIVar.ttf", 22, 650).getlength(ch) + 6) for ch in letters[k]]
            left = x - (sum(n for _, n in wide) - 6) / 2
            for ch, n in wide:
                d.text((left, y + 45), ch, font=font("SegUIVar.ttf", 22, 650), fill=(255, 255, 255), anchor="lm")
                left += n
    d.rounded_rectangle((327, 24, 596, 103), 39, fill=(0, 0, 0))
    for word, x, y, n in (("Enter Passcode", 461, 405, 44), ("Emergency", 225, 1840, 37), ("Cancel", 701, 1840, 37)):
        di.text((x, y), word, font=font("SegUIVar.ttf", n, 400), fill=255, anchor="mm")
    di.text((777, 62), "\ue701", font=font("SegoeIcons.ttf", 42), fill=255, anchor="mm")
    return wall, keys, ink


class LockPage:
    """锁屏页。位置都量自手机的截图，截图宽 923、高 2000。"""

    WHITE = (252, 252, 252)
    KEYS = {k: (221.3 + 240.4 * (i % 3), 796 + 231.8 * (i // 3)) for i, k in enumerate("123456789 0") if k != " "}

    def __init__(self, w, h):
        self.w, self.h, self.p, self.q = w, h, w / PT, w / 923  # p：iPhone 的一个点；q：截图的一个像素
        q, self.r = self.q, 95 * self.q
        wall, keys, ink = lock_pictures()
        self.wall, self.full = wall.resize((w, h), Image.LANCZOS), keys.resize((w, h), Image.LANCZOS)
        self.keys = {k: (x * q, y * q) for k, (x, y) in self.KEYS.items()}
        n = math.ceil(self.r * 2) + 2
        self.disc = smooth((n, n), lambda d, t: d.ellipse((t, t, (1 + 2 * self.r) * t, (1 + 2 * self.r) * t), fill=255))
        ink = ink.resize((w, h), Image.LANCZOS)
        cut = lambda *box: (ink.crop([round(v * q) for v in box]), (round(box[0] * q), round(box[1] * q)))
        self.words = {"title": cut(40, 370, 883, 440), "emergency": cut(110, 1805, 340, 1875), "cancel": cut(630, 1805, 780, 1875), "wifi": cut(750, 36, 804, 90)}
        self.minute = self.bar_key = None

    @staticmethod
    def dim(im):
        return im.point([round(10 + v * 0.6) for v in range(256)] * 3)

    def _clock(self):
        now = time.localtime()
        if self.minute != (now.tm_hour, now.tm_min):
            self.minute = (now.tm_hour, now.tm_min)
            p, mid = self.p, self.w / 2
            self.clock = Image.new("L", (self.w, self.h))
            d = ImageDraw.Draw(self.clock)
            d.text((mid, 60 * p), "\ue72e", font=font("SegoeIcons.ttf", round(17 * p)), fill=240, anchor="mm")
            d.text((mid, 118 * p), f"{now.tm_mon}月{now.tm_mday}日 星期{'一二三四五六日'[now.tm_wday]}", font=font("msyhbd.ttc", round(19 * p)), fill=235, anchor="mm")
            d.text((mid, 190 * p), time.strftime("%H:%M", now), font=font("SegUIVar.ttf", round(104 * p), 560), fill=250, anchor="mm")
            d.rounded_rectangle((mid - 67 * p, 919 * p, mid + 67 * p, 924 * p), 2.5 * p, fill=225)
        return self.clock

    def _bar(self, power):
        """状态栏：时间是现在的；电量是连上以后问手机的，没问到就不画。"""
        now = time.strftime("%H:%M")
        if self.bar_key != (now, power):
            self.bar_key, q = (now, power), self.q
            bar = Image.new("L", (self.w, round(100 * q)))
            ImageDraw.Draw(bar).text((113 * q, 60.5 * q), now, font=font("SegUIVar.ttf", round(37 * q), 620), fill=255, anchor="mm")
            if power:
                mask, at = self.words["wifi"]
                bar.paste(mask, at)
                level, _ = power
                x0, y0, x1, y1 = 808, 46, 865, 77

                def cell(d, t):
                    k = q * t
                    d.rounded_rectangle((0, 0, (x1 - x0) * k, (y1 - y0) * k), 9.5 * k, fill=140)
                    d.pieslice(((x1 - x0 - 5) * k, 10 * k, (x1 - x0 + 6.5) * k, 21 * k), -90, 90, fill=140)
                    d.rectangle(((x1 - x0) * k, 9 * k, (x1 - x0 + 1.6) * k, 22 * k), fill=0)

                size = (math.ceil(66 * q), math.ceil((y1 - y0) * q) + 1)
                shape = smooth(size, cell)
                full = shape.point([min(255, round(v * 255 / 140)) for v in range(256)])
                full.paste(0, (round((x1 - x0) * level / 100 * q), 0, *size))
                shape = ImageChops.lighter(shape, full)
                number = Image.new("L", size)
                ImageDraw.Draw(number).text(((x1 - x0) / 2 * q, ((y1 - y0) / 2 - 1.5) * q), str(level), font=font("SegUIVar.ttf", round((29 if level < 100 else 25) * q), 700), fill=255, anchor="mm")
                bar.paste(ImageChops.multiply(shape, ImageChops.invert(number.point([round(v * 0.86) for v in range(256)]))), (round(x0 * q), round(y0 * q)))
            self.bar = bar
        return self.bar

    def _put(self, im, mask, level, at=(0, 0)):
        if level > 0.004:
            im.paste(self.WHITE, (round(at[0]), round(at[1])), faded(mask, level))

    def _text(self, im, word, x, y, size, level, name="msyh.ttc"):
        """在截图上的 (x, y) 居中写字。"""
        f = font(name, round(size * self.q))
        mask = Image.new("L", (math.ceil(f.getlength(word)) + 8, round(size * self.q * 1.8)))
        ImageDraw.Draw(mask).text((mask.width / 2, mask.height / 2), word, font=f, fill=255, anchor="mm")
        self._put(im, mask, level, (x * self.q - mask.width / 2, y * self.q - mask.height / 2))

    def draw(self, pad=0.0, typed=0, n=4, title="", lit=None, wave=False, shake=0.0, clock=1.0, leave=0.0, erase=True, power=None):
        """pad：输密码的画面出现了多少（0 到 1）；leave：解锁时消失了多少；lit：刚按过的键有多亮；title 空着就用手机上的那句。"""
        q, level = self.q, pad * (1 - soft(leave))
        im = self.wall.copy() if level <= 0 else self.full.copy() if level >= 1 else Image.blend(self.wall, self.full, level)
        self._put(im, self._clock(), (1 - pad) * clock, (0, -34 * self.p * pad))
        if level <= 0:
            return im
        for k, bright in (lit or {}).items():
            if k in self.keys and bright > 0:
                x, y = self.keys[k]
                self._put(im, self.disc, 0.45 * bright * level, (x - self.disc.width / 2, y - self.disc.height / 2))
        self._put(im, self._bar(power), level)
        if title:
            self._text(im, title, 461.5, 405, 42, level)
        else:
            self._put(im, self.words["title"][0], level, self.words["title"][1])
        self._put(im, self.words["emergency"][0], level, self.words["emergency"][1])
        if erase and typed:
            self._text(im, "Delete", 701.5, 1840, 37, level, "SegUIVar.ttf")
        elif erase:
            self._put(im, self.words["cancel"][0], level, self.words["cancel"][1])
        size = (round((n * 79.5 + 40) * q), round(60 * q))

        def rings(dr, t):
            for i in range(n):
                x, y, r = (size[0] / 2 + (i - (n - 1) / 2) * 79.5 * q) * t, size[1] / 2 * t, 14 * q * t
                bright = round(165 + 90 * math.sin(time.time() * 6 - i * 0.9)) if wave else 255
                if i < typed:
                    dr.ellipse((x - r, y - r, x + r, y + r), fill=bright)
                else:
                    dr.ellipse((x - r, y - r, x + r, y + r), outline=bright, width=max(1, round(2.9 * q * t)))

        self._put(im, smooth(size, rings), level, (self.w / 2 - size[0] / 2 + shake * self.p, 486 * q - size[1] / 2))
        return im

    def hit(self, x, y):
        for k, (kx, ky) in self.keys.items():
            if (x - kx) ** 2 + (y - ky) ** 2 <= (self.r * 1.08) ** 2:
                return k
        if abs(y - 1840 * self.q) < 60 * self.q and abs(x - 701.5 * self.q) < 115 * self.q:
            return "delete"
        return ""


# ----- 外框和工具栏上的小图标 -----


@functools.lru_cache(16)
def icon(name, u):
    n = round(20 * u)

    def draw_it(d, t):
        k, c = u * t, n * t / 2
        if name == "home":  # 九宫格
            for i in range(9):
                x, y = c + (i % 3 - 1) * 4.5 * k, c + (i // 3 - 1) * 4.5 * k
                d.rounded_rectangle((x - 1.55 * k, y - 1.55 * k, x + 1.55 * k, y + 1.55 * k), 0.8 * k, fill=255)
        elif name == "apps":  # 一叠卡片
            d.rounded_rectangle((c - 2.6 * k, c - 7 * k, c + 7 * k, c + 7 * k), 2.6 * k, outline=255, width=round(1.45 * k))
            for x, half in ((-4.9, 5.6), (-7.3, 4.3)):
                d.rounded_rectangle((c + (x - 0.65) * k, c - half * k, c + (x + 0.65) * k, c + half * k), 0.65 * k, fill=255)
        elif name == "private":  # 眼睛，上面划一道
            r = 9.8 * k  # 上下眼皮是两段大圆弧，眼角在左右 7.8 的地方
            drop = math.sqrt(r * r - (7.8 * k) ** 2)
            for s in (1, -1):
                middle = c + s * drop
                a = math.degrees(math.asin(7.8 * k / r))
                d.arc((c - r, middle - r, c + r, middle + r), (270 if s > 0 else 90) - a, (270 if s > 0 else 90) + a, fill=255, width=round(1.65 * k))
            d.ellipse((c - 2.5 * k, c - 2.5 * k, c + 2.5 * k, c + 2.5 * k), fill=255)
            d.line((c - 5.6 * k, c - 7.2 * k, c + 7.6 * k, c + 5.4 * k), fill=0, width=round(1.5 * k))
            d.line((c - 6.6 * k, c - 6.3 * k, c + 6.6 * k, c + 6.3 * k), fill=255, width=round(1.65 * k))
            for s in (1, -1):
                d.ellipse((c + (6.6 * s - 0.82) * k, c + (6.3 * s - 0.82) * k, c + (6.6 * s + 0.82) * k, c + (6.3 * s + 0.82) * k), fill=255)
        elif name == "pin":  # 图钉，斜着
            a = math.radians(38)
            at = lambda x, y: (c + (x * math.cos(a) - (y + 0.5) * math.sin(a)) * k, c + (x * math.sin(a) + (y + 0.5) * math.cos(a)) * k)

            def stroke(x0, y0, x1, y1, wide):  # 两头是圆的
                d.line((*at(x0, y0), *at(x1, y1)), fill=255, width=round(wide * k))
                for x, y in (at(x0, y0), at(x1, y1)):
                    d.ellipse((x - wide / 2 * k, y - wide / 2 * k, x + wide / 2 * k, y + wide / 2 * k), fill=255)

            stroke(-3.1, -7.2, 3.1, -7.2, 1.7)
            d.polygon([at(*p) for p in ((-2.2, -7), (2.2, -7), (2.7, -1.4), (4.6, 1.2), (-4.6, 1.2), (-2.7, -1.4))], fill=255)
            stroke(-4.5, 1.1, 4.5, 1.1, 1.6)
            stroke(0, 1.2, 0, 7.4, 1.45)
        elif name == "close":
            for s in (1, -1):
                d.line((c - 2.6 * k, c - 2.6 * k * s, c + 2.6 * k, c + 2.6 * k * s), fill=255, width=round(1.35 * k))
        elif name == "minimize":
            d.line((c - 3.4 * k, c, c + 3.4 * k, c), fill=255, width=round(1.4 * k))
        elif name == "zoom":
            for s in (1, -1):
                d.polygon([(c - 3 * k * s, c - 3 * k * s), (c + 1.4 * k * s, c - 3 * k * s), (c - 3 * k * s, c + 1.4 * k * s)], fill=255)

    return smooth((n, n), draw_it, 6)


def lay(im, color, at, mask):
    """按比例混合四个通道，得到的颜色正好是"已乘过透明度"的，边缘才不会发白。"""
    im.paste(Image.new("RGBA", mask.size, color), at, mask)


LIGHTS = {"close": ((255, 95, 87), (226, 70, 63)), "minimize": ((254, 188, 46), (225, 161, 22)), "zoom": ((40, 200, 64), (24, 172, 41))}


# ----- 一层可以半透明的窗口 -----


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


gdi32.CreateCompatibleDC.restype = gdi32.CreateDIBSection.restype = gdi32.SelectObject.restype = wt.HANDLE
gdi32.CreateCompatibleDC.argtypes = gdi32.DeleteDC.argtypes = gdi32.DeleteObject.argtypes = [wt.HANDLE]
gdi32.SelectObject.argtypes = [wt.HANDLE, wt.HANDLE]
gdi32.CreateDIBSection.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.c_void_p, ctypes.c_void_p, wt.HDC, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD]


class Layer:
    def __init__(self, hwnd):
        self.hwnd, self.size, self.dc, self.bitmap, self.paper = hwnd, None, gdi32.CreateCompatibleDC(None), None, None
        self.shown = None, None  # 上次放上去的那块多大、在哪

    def show(self, im, place, alpha=255, order="BGRA"):
        """im 的颜色已经乘过透明度。位置、大小、内容一次换好，不会闪。"""
        if im.size != self.size:
            self._new(im.size)
        data = im.tobytes("raw", order)
        ctypes.memmove(self.bits, data, len(data))
        self.push(place, alpha)

    def room(self, size):
        """放大缩小时用：内存留得比窗口大一点，不用每变一次大小就重新要一块。返回可以直接画的图。"""
        if self.size is None or size[0] > self.size[0] or size[1] > self.size[1]:
            self._new(tuple((v // 256 + 2) * 256 for v in size))
        return self.canvas()

    def _new(self, size):
        head = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size[0], -size[1], 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = ctypes.c_void_p()
        new = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.dc, new)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        self.bitmap, self.size = new, size

    def close(self):
        """不用了，内存还回去。"""
        self.paper = None
        gdi32.DeleteDC(self.dc)
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        self.dc = self.bitmap = self.size = None

    def canvas(self):
        """窗口自己的那块内存，当作一张图来画（颜色顺序是 BGRA）。画完要 push 才看得到。"""
        if self.paper is None or self.paper[0] != self.bitmap:
            memory = (ctypes.c_ubyte * (self.size[0] * self.size[1] * 4)).from_address(self.bits.value)
            paper = Image.frombuffer("RGBA", self.size, memory, "raw", "RGBA", 0, 1)
            paper.readonly = 0  # 直接画在这块内存上，不要另外复制一份
            self.paper = self.bitmap, paper
        return self.paper[1]

    def push(self, place, alpha=255, size=None):
        self.shown = size or self.size, place or self.shown[1]
        size, zero, blend = wt.SIZE(*(size or self.size)), wt.POINT(0, 0), (ctypes.c_ubyte * 4)(0, 0, max(0, min(255, round(alpha))), 1)
        where = ctypes.byref(wt.POINT(*place)) if place else None
        user32.UpdateLayeredWindow(self.hwnd, None, where, ctypes.byref(size), self.dc, ctypes.byref(zero), 0, blend, 2)


class Beat(threading.Thread):
    """屏幕每刷新一次，叫窗口画下一步。上一步还没画完就不催，鼠标的消息才不会排队。"""

    def __init__(self, window):
        super().__init__(daemon=True)
        self.window, self.on, self.due, self.begun = window, threading.Event(), False, False

    def start_(self):
        self.window.stepped, self.due = time.time(), False
        self.on.set()
        if not self.begun:
            self.begun = True
            self.start()

    def stop_(self):
        self.on.clear()

    def run(self):
        while self.on.wait():
            if ctypes.windll.dwmapi.DwmFlush():
                time.sleep(0.008)
            if not self.due and self.on.is_set():
                self.due = True
                try:
                    win32gui.PostMessage(self.window.hwnd, WM_STEP, 0, 0)
                except win32gui.error:
                    return


def whirl(pool, canvas, im, size, centre, angle, scale=1.0, shape=None):
    """把 im 绕中心转 angle 度、放大 scale 倍，画在 canvas 左上角 size 那么大的一块里，中心落在 centre。
    切成一条一条，几个线程同时画；shape 是有颜色的地方（宽、高、角度），外面不用算。返回还没做完的活。"""
    (wide, high), (cx, cy), turn = size, centre, math.radians(angle)
    c, s = math.cos(turn) / scale, math.sin(turn) / scale
    a, b, d = im.width / 2 - c * cx - s * cy, im.height / 2 + s * cx - c * cy, 64
    w, h, tilt = shape or (im.width * scale, im.height * scale, angle)
    k, m = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
    corners = [(cx + x * k - y * m, cy + x * m + y * k) for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]

    def strip(top, low):
        canvas.im.paste(0, (0, top, wide, low))
        spots = [x for x, y in corners if top <= y <= low]
        for (xa, ya), (xb, yb) in zip(corners, corners[1:] + corners[:1]):
            spots += [xa + (xb - xa) * (y - ya) / (yb - ya) for y in (top, low) if ya != yb and min(ya, yb) <= y <= max(ya, yb)]
        if spots:
            left, right = max(0, math.floor(min(spots)) - 1), min(wide, math.ceil(max(spots)) + 1)
            if left < right:
                canvas.im.transform((left, top, right, low), im.im, Image.AFFINE, (c, s, a + c * left + s * top, -s, c, b - s * left + c * top), Image.BILINEAR, 1)

    im.load()
    return [pool.submit(strip, y, min(high, y + d)) for y in range(0, high, d)]


class Roll(threading.Thread):
    """滚轮：手指按在屏幕上跟着走，越接近越慢，停稳了再松开。轻轻碰一下不会变成点击。"""

    def __init__(self, touch, place):
        super().__init__(daemon=True)
        self.touch, self.place, self.lock, self.on = touch, place, threading.Lock(), threading.Event()
        self.held, self.owed, self.last, self.at, self.pos, self.stepped, self.slop = False, 0.0, 0.0, (0.5, 0.5), 0.5, 0.0, 0.011
        self.start()

    def turn(self, x, y, amount, slop):
        """x、y：鼠标在窗口里的位置（0 到 1）；amount：要走多远，1 是整个屏幕高；slop：手机要手指走这么远才开始滚。"""
        with self.lock:
            now = time.time()
            if not self.held:
                if now - self.last > 0.25:
                    self.owed = 0.0
                self.at, self.slop = (x, y), slop
            self.last, self.owed = now, self.owed + amount
            if self.held or abs(self.owed) >= slop:
                self.on.set()

    def stop(self, quiet=False):
        with self.lock:
            self._up(quiet)
            self.owed = 0.0
            self.on.clear()

    def _up(self, quiet=False):
        if self.held and not quiet:
            self.touch("up", *self.place(self.at[0], self.pos))
        self.held = False

    def _step(self):
        now = time.time()
        if not self.held:
            if abs(self.owed) < self.slop:
                self.owed = 0.0
                return self.on.clear()
            self.held, self.pos, self.stepped = True, self.at[1], now
            self.owed += math.copysign(self.slop, self.owed)
            return self.touch("down", *self.place(self.at[0], self.pos))
        go = self.owed * (1 - math.exp(-min(0.04, now - self.stepped) / 0.06))
        self.stepped = now
        if not 0.08 < self.pos + go < 0.92:  # 到边上了：松开，从原来的地方接着滑
            return self._up()
        if abs(self.owed) < 0.0015 and now - self.last > 0.06:
            self._up()
            self.owed = 0.0
            return self.on.clear()
        if abs(go) > 0.0001:
            self.pos, self.owed = self.pos + go, self.owed - go
            self.touch("move", *self.place(self.at[0], self.pos))
        return None

    def run(self):
        while True:
            self.on.wait()
            with self.lock:
                if self.on.is_set():
                    self._step()
            time.sleep(0.008)


# ----- 窗口 -----


def pin_card(hwnd):
    """告诉 Windows：把这个窗口固定到任务栏以后，叫什么名字、用什么图标、点一下该运行什么。身份要最后写。"""
    pythoncom.CoInitialize()
    store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
    card = (
        (pscon.PKEY_AppUserModel_RelaunchCommand, f'"{Path(sys.executable).with_name("pythonw.exe")}" -W ignore "{HERE / "phone_window.py"}"'),
        (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, TITLE),
        (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{ICON},0"),
        (pscon.PKEY_AppUserModel_ID, APP_ID),
    )
    for key, value in card:
        store.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
    store.Commit()


class Window:
    def __init__(self, link_class=Link, hidden=False):
        self.saved = self._load()
        self.n, self.typed, self.sent = self.saved.get("digits", 4), "", False
        self.mode = "lock"  # lock 锁屏页，live 手机画面
        self.move = None  # 正在播放的动画：(名字, 多长)
        self.pad = self.frame = 0.0  # 密码键盘、外框出现了多少
        self.lit, self.error, self.error_at, self.shake_at = {}, "", 0.0, 0.0
        self.zoom, self.zoom_goal, self.turn = self.saved.get("zoom", 1.0), None, 0
        self.last, self.keep, self.keep_next, self.keep_at = None, None, None, 0.0  # 最后的画面；锁屏页的背景
        self.black_since, self.dark_since, self.bright, self.locked_at, self.seen_done = None, None, 0, 0.0, 0
        self.grab, self.button, self.over = None, None, None  # 鼠标正按着什么、按着哪个按钮、停在哪个按钮上
        self.point, self.keys_down, self.flicked = (0.5, 0.5), set(), (0.0, 0.0, 0.0)  # flicked：左右滑攒了多少、上次什么时候来的、上次什么时候翻的页
        self.top_at = self.pad_at = self.over_since = self.warm_at = self.warmed = 0.0
        self.drawn_frame = None
        self.sizing, self.still, self.size_goal, self.drawn_size, self.corner_key, self.stepped = False, None, None, None, None, 0.0
        self.held_at = self.volume_at = self.side_at = 0.0
        self.typing = False  # 正在打字，手机上插着键盘
        self.slide = self.slide_line = 0.0  # 侧边的按键伸出来了多少
        self.middle, self.hushed = None, False  # hushed：点了 Cancel，键盘先别出来
        self.private = bool(self.saved.get("private"))  # 隐私：手机照常用，窗口里的画面盖着磨砂玻璃
        self.pinned = bool(self.saved.get("pinned"))  # 置顶：一直浮在别的窗口上面
        self.veil, self.frost = float(self.private), Frost()  # veil：盖上了多少
        self.veiling = None  # 正在盖上或拿开：(什么时候开始的, 从多少开始)
        grain()
        self.pane, self.inside, self.framed, self.shell, self.shell_key, self.told = Pane(), None, False, None, None, False
        self.beat, self.helper = Beat(self), ThreadPoolExecutor(1)
        self.crew = ThreadPoolExecutor(max(2, min(12, (os.cpu_count() or 4) - 2)))  # 转动时一起画的几个线程
        self.spin, self.upright_at = None, None  # 正在横竖转换；横过来之前窗口在哪
        corner_master()  # 先备好，第一次拖角时不会卡一下
        self.born, self.tries = time.time(), 6  # 打开以后自己去连手机，连不上隔一会儿再试，最多六次
        self.away = self.floating = False  # 正在重新连接；刚打开、浮在最前面
        self.shot, self.shot_from, self.hint, self.shots = None, None, None, 0  # 手机在拍时来的截图：正显示的那张；第一张从哪个画面慢慢换过来；屏幕上方的一句话 (字, 到什么时候)
        self.filmed = 0.0  # 镜像连着的时候，上次用相机是什么时候
        self.aside_at, self.aside_n = 0.0, 0  # 画面什么时候让开的；那时一共画过多少次
        self.camera, self.resting, self.taking, self.refused = None, None, 0.0, 0.0  # 手机在用相机（或麦克风），画面让开了；那时显示的图；什么时候点了接回；什么时候没接成
        self.pending, self.dirty, self.painted, self.minute, self.focus = False, True, 0, "", False
        self.shade_key = self.base_key = self.page = self.drawn_key = self.drawn_data = self.border_key = None
        self.fade, self.leaving, self.told_lock = 0.0, False, None
        self.going, self.tucked, self.gone_n = None, False, 0  # 正在出现或收起：(往哪边, 什么时候开始, 从多少开始)；已经收进任务栏，和手机断开了
        self.pace, self.paced_at = None, 0.0
        self.before, self.look_at, self.ignored, self.worked = None, None, 0, None  # worked：点击有过反应的那次连接
        wclass = win32gui.WNDCLASS()
        wclass.lpszClassName, wclass.hCursor = CLASS, win32gui.LoadCursor(0, wc.IDC_ARROW)
        wclass.hInstance, wclass.lpfnWndProc = win32api.GetModuleHandle(None), self._message
        win32gui.RegisterClass(wclass)
        shade = win32gui.WNDCLASS()
        shade.lpszClassName, shade.hInstance, shade.lpfnWndProc = CLASS + "Shadow", wclass.hInstance, win32gui.DefWindowProc
        win32gui.RegisterClass(shade)
        self.shade = win32gui.CreateWindowEx(
            wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE, CLASS + "Shadow", "", wc.WS_POPUP, 0, 0, 10, 10, 0, 0, wclass.hInstance, None
        )
        self.hwnd = 0
        self.hwnd = win32gui.CreateWindowEx(
            wc.WS_EX_LAYERED | wc.WS_EX_APPWINDOW, CLASS, TITLE, wc.WS_POPUP | wc.WS_MINIMIZEBOX | wc.WS_SYSMENU, 0, 0, 10, 10, 0, 0, wclass.hInstance, None
        )
        try:
            pin_card(self.hwnd)
        except Exception as exc:
            log("taskbar card not written: " + str(exc))
        ctypes.windll.imm32.ImmAssociateContext(self.hwnd, None)  # 打字直接交给手机的输入法
        if ICON.exists():
            for kind, size in ((wc.ICON_BIG, 48), (wc.ICON_SMALL, 24)):
                win32gui.SendMessage(self.hwnd, wc.WM_SETICON, kind, win32gui.LoadImage(0, str(ICON), wc.IMAGE_ICON, size, size, wc.LR_LOADFROMFILE))
        self.glass, self.ground = Layer(self.hwnd), Layer(self.shade)
        self.behind = Behind(self.hwnd, self._new_view)
        self.hands = Hands()
        self.finger = self.hands.finger = Finger(self._new_frame)
        self.mirror, self.smooth = Mirror(self._new_frame), False  # 屏幕镜像来的画面；画面程序知不知道不用截图了
        self.hands.start()
        self.roll = Roll(self.hands.touch, lambda x, y: self._to_phone(x * self.w, y * self.h))
        self.link = link_class(self.hands, self._new_frame)
        self.link.digits = self.n
        self._place_first()
        self.paint()
        if not hidden:
            win32gui.ShowWindow(self.shade, wc.SW_SHOWNOACTIVATE)
            win32gui.ShowWindow(self.hwnd, wc.SW_SHOWNOACTIVATE)
            self.over_window = win32gui.GetForegroundWindow()
            self._float(True)
            self._stack()
        user32.SetTimer(self.hwnd, 1, 10, None)

    # 大小和位置。self.x, self.y, self.w, self.h 是手机屏幕在桌面上的位置和大小

    def _load(self):
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self):
        self.saved = {"cx": self.x + self.w // 2, "cy": self.y + self.h // 2, "zoom": round(self.zoom, 3), "digits": self.n, "private": self.private, "pinned": self.pinned}
        try:
            CONFIG.write_text(json.dumps(self.saved), encoding="utf-8")
        except OSError:
            pass

    def _use_monitor(self, monitor):
        """这个屏幕上 1 毫米是多少像素，用来做到和真手机一样大。"""
        info = win32api.GetMonitorInfo(monitor)
        dc = gdi32.CreateDCW(info["Device"], None, None, None)
        wide = gdi32.GetDeviceCaps(dc, 4)
        gdi32.DeleteDC(dc)
        left, top, right, bottom = info["Monitor"]
        value = (right - left) / wide if wide else 0
        self.monitor, self.work = monitor, info["Work"]
        self.mm = value if 2.5 < value < 14 else 6.0
        self.u = round(self.mm * 0.21, 2)  # 外框和工具栏用的单位，不跟着手机放大
        self.side, self.top = round(9 * self.u), round(44 * self.u)

    def _limits(self):
        left, top, right, bottom = self.work
        tall = (bottom - top - self.top - self.side) / (SCREEN_MM[1] * self.mm)
        return 0.55, max(0.7, min(2.6, tall))

    def _set_size(self, zoom, hold=None):
        """hold：哪个点不动，(0.5, 0.5) 是中间，(0, 0) 是左上角。"""
        low, high = self._limits()
        self.zoom = min(high, max(low, zoom))
        short = round(SCREEN_MM[0] * self.mm * self.zoom)
        long = round(short * 2796 / 1290)
        w, h = (long, short) if self.turn in (90, -90) else (short, long)
        if hold == (0.5, 0.5) and hasattr(self, "w"):  # 记住真正的中心，一步步取整才不会越走越偏
            if self.middle is None or self.middle[:4] != (self.x, self.y, self.w, self.h):
                self.middle = (0, 0, 0, 0, self.x + self.w / 2, self.y + self.h / 2)
            cx, cy = self.middle[4:]
            self.x, self.y = math.floor(cx - w / 2 + 0.5), math.floor(cy - h / 2 + 0.5)
            self.middle = (self.x, self.y, w, h, cx, cy)
        elif hold and hasattr(self, "w"):
            self.x, self.y = round(self.x + (self.w - w) * hold[0]), round(self.y + (self.h - h) * hold[1])
        self.w, self.h, self.short, self.long = w, h, short, long
        self.radius = RADIUS * short
        if self.sizing:  # 正在放大缩小：其他的等停下来再算
            return
        self.mask = rounded((w, h), self.radius)
        inner = Image.new("L", (w, h))
        inner.paste(rounded((w - 2, h - 2), self.radius - 1), (1, 1))
        self.edge = faded(ImageChops.subtract(self.mask, inner), 0.2)  # 屏幕边上一圈很淡的亮线
        self._rims()
        self.white = Image.new("RGBA", (w, h), (255, 255, 255, 255))
        self.last = None if self.last is None or self.last.size != (w, h) else self.last
        self.page, self.base_key, self.shade_key, self.dirty = None, None, None, True

    # 放大缩小。拖角的时候窗口每次都不一样大，全部重画来不及，所以只拼几小块，跟着屏幕的节奏画

    def _start_sizing(self):
        if self.sizing:
            return
        self._end_veil()
        self.sizing, self.drawn_size, self.steps, self.sized_at = True, None, 0, time.time()
        self.still = self._rest_picture() if self.mode == "live" and self.camera else None if self.mode == "live" else self._lock_picture()  # 锁屏页用开始那一刻的画面
        self.beat.start_()

    def _end_sizing(self):
        if not self.sizing:
            return
        self.sizing, self.still, self.size_goal, self.drawn_frame = False, None, None, None
        self.beat.stop_()
        self._set_size(self.zoom)
        self.paint()
        long = time.time() - self.sized_at
        if self.steps > 12 and long > 0.3:
            log("resizing: %d pictures a second" % (self.steps / long))

    def _size_step(self):
        """屏幕每刷新一次来一下。"""
        now = time.time()
        dt, self.stepped = min(0.05, now - self.stepped), now
        if self.grab == "size":
            if self.size_goal is not None:
                x0, y0, w0, h0, _ = self.grab_at
                self.x, self.y, self.w, self.h = x0, y0, w0, h0
                self._set_size(self.size_goal, self.held)
        elif self.zoom_goal is not None:  # 平滑地放大缩小
            if abs(self.zoom_goal - self.zoom) < 0.004:
                self._set_size(self.zoom_goal, (0.5, 0.5))
                self.zoom_goal = None
                self._keep_inside()
                self._end_sizing()
                self._save()
                return None
            self._set_size(self.zoom + (self.zoom_goal - self.zoom) * (1 - math.exp(-14 * dt)), (0.5, 0.5))
        else:
            return self._end_sizing()
        live = self.link.live
        frame = live.frame if live and self.still is None else None
        self._look_behind(True)
        new = (self.x, self.y, self.w, self.h, round(self.frame, 3), self.over, self.button, self.focus, self.fade, self.behind.view.n, self.slide)
        if new != self.drawn_size or frame is not self.drawn_frame:
            self.drawn_size, self.drawn_frame = new, frame
            self._draw_sizing(frame)
            self.steps += 1
        return None

    def _draw_sizing(self, frame):
        w, h, side, top = self.w, self.h, self.side, self.top
        size = (w + 2 * side, h + top + side)
        canvas = self.glass.room(size)
        if frame is not None and self.veil > 0:
            im = self._frosted(frame, 1.0)
            self._quick_frame(canvas, size)
        elif frame is not None:  # 缩小手机画面的同时画外框，两件事一起做
            job = self.helper.submit(frame.reformat, width=round(self.short * 1296 / 1290), height=round(self.long * 2816 / 2796), format="bgra", interpolation="AREA", threads=6)
            self._quick_frame(canvas, size)
            small = job.result()
            plane = small.planes[0]
            im = Image.frombuffer("RGBA", (plane.line_size // 4, small.height), plane, "raw", "RGBA", 0, 1).crop((0, 0, self.short, self.long))
            im = self._upright(im, self.turn)
        else:
            still = self.still or self._covered(self.last) or Image.new("RGB", (w, h))
            r, g, b = still.convert("RGB").resize((w, h), Image.BILINEAR).split()
            im = Image.merge("RGBA", (b, g, r, Image.new("L", (w, h), 255)))
            self._quick_frame(canvas, size)
        self._inlay(canvas, im, side, top)
        self.glass.push((self.x - side, self.y - top), 255 * self.fade, size)
        self._shadow()
        self.painted += 1

    def _inlay(self, canvas, im, side, top):
        """把手机画面放进 canvas 的 (side, top)。四个圆角：先记住下面的颜色，盖上画面，再把圆角外面补回来。颜色顺序是 BGRA。"""
        w, h = im.size
        c, radius = corner_of(self.radius)
        rim = corner_of(self.radius - 1)[1]
        n = c + 2
        inner = Image.new("L", (n, n), 255)
        inner.paste(0, (0, 0, n, 1))
        inner.paste(0, (0, 0, 1, n))
        inner.paste(rim, (1, 1))
        outer = Image.new("L", (n, n), 255)
        outer.paste(radius, (0, 0))
        line = faded(ImageChops.subtract(outer, inner), 0.0 if self.private else 0.2)
        spots = [(0, 0, False, False), (w - n, 0, True, False), (0, h - n, False, True), (w - n, h - n, True, True)]
        grounds = [canvas.crop((side + x, top + y, side + x + n, top + y + n)) for x, y, _, _ in spots]
        canvas.paste(im, (side, top))
        for box in ((n, 0, w - n, 1), (n, h - 1, w - n, h), (0, n, 1, h - n), (w - 1, n, w, h - n)):  # 边上很淡的亮线
            strip = im.crop(box)
            canvas.paste(strip if self.private else Image.blend(strip, Image.new("RGBA", strip.size, (255, 255, 255, 255)), 0.2), (side + box[0], top + box[1]))
        white = Image.new("RGBA", (n, n), (255, 255, 255, 255))
        for (x, y, mirror, flip), ground in zip(spots, grounds):
            mask, light = outer, line
            if mirror:
                mask, light = ImageOps.mirror(mask), ImageOps.mirror(light)
            if flip:
                mask, light = ImageOps.flip(mask), ImageOps.flip(light)
            ground.paste(im.crop((x, y, x + n, y + n)), (0, 0), mask)
            ground.paste(white, (0, 0), light)
            canvas.paste(ground, (side + x, top + y))

    def _quick_frame(self, canvas, size):
        """外框。颜色顺序是 BGRA。"""
        side, top, (wide, high), e = self.side, self.top, size, self.frame
        canvas.paste((0, 0, 0, 0), (0, 0, wide, top - side))
        canvas.paste((0, 0, 0, 1), (0, top - side, wide, high))
        if e > 0:
            self._set_pane()
            for box, im in self.pane.draw(self.behind.view, self.x - side, self.y - top, min(1.0, e)):
                canvas.paste(im if e >= 1 else Image.blend(canvas.crop(box), im, e), box[:2])
        else:
            plate(canvas, (side - 1, top - 1, self.w + 2, self.h + 2), self.radius + 1, self.radius + 1, (0, 0, 0, 255), 0.3)
        self._put_knobs(canvas, side, top)

    def _place_first(self):
        cx, cy = self.saved.get("cx"), self.saved.get("cy")
        monitor = None
        if cx is not None:
            try:
                monitor = win32api.MonitorFromPoint((cx, cy), wc.MONITOR_DEFAULTTONULL)
            except win32api.error:
                monitor = None
        first = not monitor
        self._use_monitor(monitor or win32api.MonitorFromPoint((10, 10), wc.MONITOR_DEFAULTTOPRIMARY))
        self._set_size(self.zoom)
        left, top, right, bottom = self.work
        self.x = right - self.w - round(12 * self.mm) if first else cx - self.w // 2
        self.y = top + (bottom - top - self.h) // 2 if first else cy - self.h // 2
        self._keep_inside()

    def _keep_inside(self):
        left, top, right, bottom = self.work
        self.x = min(max(self.x, left + self.side), max(left + self.side, right - self.w - self.side))
        self.y = min(max(self.y, top + self.top), max(top + self.top, bottom - self.h - self.side))

    def _float(self, on):
        """刚打开时浮在最前面，不抢键盘；用户点了它或换了窗口，就变回普通窗口。置顶打开着就一直在最前面。"""
        self.floating = on
        where = wc.HWND_TOPMOST if on or self.pinned else wc.HWND_NOTOPMOST
        win32gui.SetWindowPos(self.hwnd, where, 0, 0, 0, 0, wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_NOACTIVATE)

    def _stack(self):
        win32gui.SetWindowPos(self.shade, self.hwnd, 0, 0, 0, 0, wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_NOACTIVATE)

    # 画外框、工具栏、影子

    def _spots(self):
        """工具栏上每个按钮的中心，按手机屏幕左上角算。"""
        y = -self.top + 22 * self.u
        return {name: (x - self.side, y) for name, x in places(self.w + 2 * self.side, self.u).items()}

    def _knobs(self, turn=None, size=None):
        """侧边按键在哪：贴着哪条边，左上角（按手机屏幕左上角算），宽和高。手机横过来，它们跟着转。"""
        turn, (w, h) = self.turn if turn is None else turn, size or (self.w, self.h)
        room, out = self.side, {}
        for name, (edge, at, long) in KNOBS.items():
            if turn in (90, 180):  # 手机的上面转到了右边、下面
                at = 1 - at
            edge = {0: edge, 180: "right" if edge == "left" else "left", 90: "top" if edge == "left" else "bottom", -90: "bottom" if edge == "left" else "top"}[turn]
            if edge in ("left", "right"):
                out[name] = (edge, -room if edge == "left" else w, (at - long / 2) * h, room, long * h)
            else:
                out[name] = (edge, (at - long / 2) * w, -room if edge == "top" else h, long * w, room)
        return out

    def _put_knobs(self, canvas, x0, y0, turn=None, size=None):
        if self.slide <= 0:
            return
        s = self.u * min(1.5, self.zoom)  # 手机多大，按键就多粗
        for name, (edge, x, y, w, h) in self._knobs(turn, size).items():
            state = "down" if self.button == name and self.over == name else "over" if self.over == name else ""
            out = min(0.92 * self.side, {"over": 5.6, "down": 2.6}.get(state, 4.6) * s) * self.slide
            along, long = (y, h) if edge in ("left", "right") else (x, w)
            color, shape, first = knob(self.side, max(1, round(out * 8)), round(along * 8), round((along + long) * 8), round(s, 2), edge, state)
            x, y = (x, first) if edge in ("left", "right") else (first, y)
            if canvas.mode == "RGBa":  # 转动时用的图，颜色顺序是 RGB
                b, g, r, a = color.split()
                color = Image.merge("RGBA", (r, g, b, a)).convert("RGBa")
            canvas.paste(color, (x0 + x, y0 + y), shape)

    def _beside(self, where, px, py):
        """鼠标是不是在手机有按键的那两条边旁边。窗口外面一点点也算，这样按键来得及出来。"""
        if where == "none":
            try:
                x, y = win32gui.GetCursorPos()
            except win32gui.error:
                return False
            px, py = x - self.x, y - self.y
        out, near = 24 * self.u, 14 * self.u
        across, along, wide, long = (py, px, self.h, self.w) if self.turn in (90, -90) else (px, py, self.w, self.h)
        return -out < along < long + out and (-out < across < near or wide - near < across < wide + out)

    def _look_behind(self, on):
        place = (self.x - self.side, self.y - self.top, self.w + 2 * self.side, self.h + self.top + self.side)
        self.behind.follow(on or not self.behind.view.n, place, self.u, self.frame > 0)  # 刚打开时先看一眼，备着

    def _new_view(self):
        """窗口后面变了（在另一个线程里叫的）。"""
        if not self.told:
            self.told = True
            try:
                win32gui.PostMessage(self.hwnd, WM_GLASS, 0, 0)
            except win32gui.error:
                pass

    def _set_pane(self):
        self.pane.set(self.w, self.h, self.side, self.top, self.radius, self.u, self.behind.view.tone, self.over, self.button, self.private, self.pinned)

    def _bands(self):
        """外框分成四条：上、下、左、右。"""
        up, low = Pane.depth(self.side, self.top, self.radius)
        wide, high = self.w + 2 * self.side, self.h + self.top + self.side
        return [(0, 0, wide, up), (0, high - low, wide, high), (0, up, self.side, high - low), (wide - self.side, up, wide, high - low)]

    def _base(self):
        """手机屏幕以外的部分，颜色顺序是 BGRA。平时只有一圈细线；鼠标移上来，玻璃慢慢显出来，光也慢慢弯过去。"""
        e, view = round(min(1.0, self.frame), 3), self.behind.view
        key = (self.w, self.h, e, self.over, self.button, self.private, self.pinned, self.slide) + ((view.n, self.x, self.y) if e > 0 else ())
        if key == self.base_key:
            return self.base
        size = (self.w + 2 * self.side, self.h + self.top + self.side)
        if self.shell_key != (size, self.radius, self.top):
            shell = Image.new("RGBA", size)
            # 手机边上留一圈几乎看不见的底，鼠标到这里能展开外框、拖角
            shell.paste((0, 0, 0, 1), (0, self.top - self.side, *size))
            lay(shell, (0, 0, 0, 255), (self.side - 1, self.top - 1), faded(rounded((self.w + 2, self.h + 2), self.radius + 1), 0.3))
            self.shell, self.shell_key, self.base = shell, (size, self.radius, self.top), shell.copy()
        if e > 0:
            self._set_pane()
            for box, im in self.pane.draw(view, self.x - self.side, self.y - self.top, e):
                self.base.paste(im if e >= 1 else Image.blend(self.shell.crop(box), im, e), box[:2])
        else:
            self.base = self.shell.copy()
        self._put_knobs(self.base, self.side, self.top)
        self.base_key = key
        return self.base

    def _reframe(self):
        """只换外框（后面的画面变了、窗口挪了、鼠标移到按钮上），手机画面不动，所以很快。"""
        full = (self.w + 2 * self.side, self.h + self.top + self.side)
        if self.move or self.sizing or self.dirty or self.inside is None or self.inside.size != (self.w, self.h) or self.glass.size != full:
            return False
        self.framed = False
        base, canvas = self._base(), self.glass.canvas()
        for box in self._bands():
            canvas.paste(base.crop(box), box[:2])
            l, t = max(0, box[0] - self.side), max(0, box[1] - self.top)  # 盖住了手机屏幕的哪一块
            r, b = min(self.w, box[2] - self.side), min(self.h, box[3] - self.top)
            if r > l and b > t:
                at = (l + self.side, t + self.top)
                canvas.paste(self.inside.crop((l, t, r, b)), at, self.mask.crop((l, t, r, b)))
                canvas.paste(self.white.crop((l, t, r, b)), at, self.rim.crop((l, t, r, b)))
        self.glass.push((self.x - self.side, self.y - self.top), 255 * self.fade)
        self.drawn_key = self.base_key
        self._shadow()
        return True

    def _shadow(self):
        """照着 Mac 的影子：很大很柔的一层往下落，加上贴着边的一层。先在小图上算，再放大。"""
        if self.spin:  # 转的时候影子自己跟着转
            return
        e, u, k = self.frame, self.u, 6
        key = (self.w, self.h, round(e, 2), self.focus, round(self.fade, 2))
        place = None
        side, top = self.side * e, self.top * e
        w, h = self.w + 2 * side, self.h + top + side
        room = round(70 * u)
        cx, cy = self.x + self.w / 2, self.y + self.h / 2 + (side - top) / 2
        size = (round((w + 2 * room) / k), round((h + 2 * room) / k))
        place = (round(cx - size[0] * k / 2), round(cy - size[1] * k / 2))
        if (key, place) == self.shade_key:
            return
        if self.shade_key and key == self.shade_key[0] and not self.sizing:  # 只是挪了位置
            self.ground.push(place, 255 * self.fade)
            self.shade_key = (key, place)
            return
        if (self.sizing or 0 < e < 1) and self._quick_shadow(w, h, room, place, (size[0] * k, size[1] * k)):
            return
        small = Image.new("L", (size[0] * 2, size[1] * 2))
        mx, my, half_w, half_h = size[0], size[1], w / k, h / k
        ImageDraw.Draw(small).rounded_rectangle((mx - half_w, my - half_h, mx + half_w, my + half_h), self.radius * 2 / k, fill=255)
        small = small.resize(size, Image.BOX)
        strong = 0.5 if self.focus else 0.34  # 和 Mac 一样，正在用的窗口影子更深
        far = ImageChops.offset(small, 0, round(16 * u / k)).filter(ImageFilter.GaussianBlur(21 * u / k))
        near = ImageChops.offset(small, 0, round(3 * u / k)).filter(ImageFilter.GaussianBlur(5 * u / k))
        alpha = ImageChops.add(faded(far, strong), faded(near, 0.2)).resize((size[0] * k, size[1] * k), Image.BICUBIC)
        zero = Image.new("L", alpha.size)
        self.ground.show(Image.merge("RGBA", (zero, zero, zero, alpha)), place, 255 * self.fade)
        self.shade_key = (key, place)

    def _quick_shadow(self, w, h, room, place, size):
        """影子的四个角先算好，中间的每一段都是一样的，拉长就行。"""
        u, k = self.u, 6
        n = (room + round(self.radius) + round(84 * u)) // k * k
        if 2 * n + 2 * k > min(size):
            return False
        key = (round(self.radius), round(self.frame, 2), self.focus, n)
        if self.corner_key != key:
            small = Image.new("L", (4 * n // k, 4 * n // k))
            at = 2 * room / k
            ImageDraw.Draw(small).rounded_rectangle((at, at, 4 * n / k - at, 4 * n / k - at), self.radius * 2 / k, fill=255)
            small = small.resize((2 * n // k, 2 * n // k), Image.BOX)
            strong = 0.5 if self.focus else 0.34
            far = ImageChops.offset(small, 0, round(16 * u / k)).filter(ImageFilter.GaussianBlur(21 * u / k))
            near = ImageChops.offset(small, 0, round(3 * u / k)).filter(ImageFilter.GaussianBlur(5 * u / k))
            alpha = ImageChops.add(faded(far, strong), faded(near, 0.2)).resize((2 * n, 2 * n), Image.BICUBIC)
            zero = Image.new("L", alpha.size)
            self.corners, self.corner_key = Image.merge("RGBA", (zero, zero, zero, alpha)), key
        tile, (wide, high) = self.corners, size
        canvas = self.ground.room(size)
        for sx, dx in ((0, 0), (n, wide - n)):
            for sy, dy in ((0, 0), (n, high - n)):
                canvas.paste(tile.crop((sx, sy, sx + n, sy + n)), (dx, dy))
        for sy, dy in ((0, 0), (n, high - n)):
            canvas.paste(tile.crop((n, sy, n + 1, sy + n)).resize((wide - 2 * n, n), Image.NEAREST), (n, dy))
        for sx, dx in ((0, 0), (n, wide - n)):
            canvas.paste(tile.crop((sx, n, sx + n, n + 1)).resize((n, high - 2 * n), Image.NEAREST), (dx, n))
        canvas.paste(tile.getpixel((n, n)), (n, n, wide - n, high - n))
        self.ground.push(place, 255 * self.fade, size)
        self.shade_key = None
        return True

    # 画手机里的内容

    def _new_frame(self):
        if self.mode == "live" and not self.pending:
            self.pending = True
            try:
                win32gui.PostMessage(self.hwnd, WM_FRAME, 0, 0)
            except win32gui.error:  # 窗口刚关掉
                self.pending = False

    def _upright(self, im, turn):
        return {90: lambda: im.transpose(Image.ROTATE_270), -90: lambda: im.transpose(Image.ROTATE_90), 180: lambda: im.transpose(Image.ROTATE_180)}.get(turn, lambda: im)()

    def _raw(self):
        """手机现在的画面，竖着的，缩到窗口的大小。"""
        live = self.link.live
        frame = live.frame if live else None
        if frame is None:
            return None
        w, h = self.short, self.long
        small = frame.reformat(width=round(w * 1296 / 1290), height=round(h * 2816 / 2796), format="bgra", interpolation="AREA")
        plane = small.planes[0]
        im = Image.frombuffer("RGB", (small.width, small.height), bytes(plane), "raw", "BGRX", plane.line_size, 1)
        return im.crop((0, 0, w, h))

    LIGHT = 0.25

    def _sharp(self, frame, turn=None):
        """手机现在的画面，窗口大小，BGRA。turn=0：竖着的，不跟着窗口转。"""
        w, h = self.short, self.long
        small = frame.reformat(width=round(w * 1296 / 1290), height=round(h * 2816 / 2796), format="bgra", interpolation="AREA", threads=6)
        plane = small.planes[0]
        return self._upright(Image.frombuffer("RGBA", (plane.line_size // 4, small.height), bytes(plane), "raw", "RGBA", 0, 1).crop((0, 0, w, h)), self.turn if turn is None else turn)

    def _frosted(self, frame, level, turn=None):
        """直接从手机的画面做出盖着玻璃的样子，颜色顺序是 BGRA。越糊要的画面越小，所以很快。"""
        if level < self.LIGHT:  # 刚开始的一小段几乎是清楚的，要整张大画面，最慢：清楚的和微微糊的同时做，再混起来
            clear = self.helper.submit(self._sharp, frame)
            soft_ = self._frosted(frame, self.LIGHT)
            return Image.blend(clear.result(), soft_, level / self.LIGHT)
        (w, h), _ = self.frost.small((self.short, self.long), level)
        if w < 160:  # 太小了缩不准，多要一点，后面再缩
            w, h = 160, round(160 * self.long / self.short)
        small = frame.reformat(width=round(w * 1296 / 1290), height=round(h * 2816 / 2796), format="bgra", interpolation="AREA", threads=6)
        plane = small.planes[0]
        im = Image.frombytes("RGB", (small.width, small.height), bytes(plane), "raw", "RGBX", plane.line_size, 1).crop((0, 0, w, h))
        if turn is not None:
            return self.frost.cover(self._upright(im, turn), (self.short, self.long), level, True)
        return self.frost.cover(self._upright(im, self.turn), (self.w, self.h), level, True)

    def _covered(self, im):
        """隐私打开时，手机画面盖着磨砂玻璃。"""
        if self.veil <= 0 or im is None:
            return im
        return self.frost.cover(im.convert("RGB"), im.size, self.veil).convert("RGB")

    def _rims(self):
        """屏幕边上很淡的亮线，盖着磨砂玻璃时不要。"""
        self.rim = Image.new("L", (self.w, self.h)) if self.private else self.edge

    def _switch(self):
        """打开或关上隐私。能动的时候跟着屏幕刷新一步一步变，别的时候直接变。"""
        self.private = not self.private
        self._rims()
        self._save()
        log("privacy " + ("on" if self.private else "off"))
        live = self.link.live
        if self.mode != "live" or self.camera or self.move or self.sizing or self.fade < 1 or not live or live.frame is None or self.inside is None:
            self.veiling, self.veil, self.dirty = None, float(self.private), True
            return
        self.veiling, self.dirty, self.steps = (time.time(), self.veil), False, 0
        self.beat.start_()

    def _end_veil(self):
        """变完了，或者中间来了别的事。"""
        if self.veiling:
            if self.steps > 12:
                log("privacy: %d pictures a second" % (self.steps / max(0.01, time.time() - self.veiling[0])))
            self.veiling, self.veil, self.dirty = None, float(self.private), True
            self.beat.stop_()

    def _veil_step(self):
        """屏幕每刷新一次来一下。"""
        frame = self.link.live.frame if self.link.live else None
        t = (time.time() - self.veiling[0]) / (0.5 if self.private else 0.45)
        if t >= 1 or frame is None or self.move or self.mode != "live":
            return self._end_veil()
        self.veil = self.veiling[1] + (float(self.private) - self.veiling[1]) * soft(t)
        self._base()
        if self.base_key != self.drawn_key and not self._reframe():
            return self._end_veil()
        if self.veil > 0.002:
            self._place(self._frosted(frame, self.veil))
            self.steps += 1
        return None

    def _place(self, im):
        """把画面放进窗口里手机屏幕的位置，圆角外面补回来。"""
        self.inside = im
        canvas = self.glass.canvas()
        canvas.paste(im, (self.side, self.top))
        for box, at, ground, mask, rim, white in self._borders():
            piece = im.crop(box)
            canvas.paste(ground, at)
            canvas.paste(piece, at, mask)
            canvas.paste(white, at, rim)
        self.glass.push((self.x - self.side, self.y - self.top))
        self.painted += 1

    def _live_picture(self):
        im = self._raw()
        now = time.time()
        if im is None:
            return self.last
        if max(high for _, high in im.getextrema()) < 12:  # 黑了：先留着最后的画面，等确定锁屏再播动画
            self.black_since = self.black_since or now
            return im if self.link.locked is False else self.last or im  # 没锁：手机上放的就是黑的
        self.black_since = None
        im = self._upright(im, self.turn)
        if self.last is not None and im.size == self.last.size and im.tobytes() == self.last.tobytes():
            return self.last
        self.last = im
        if now - self.keep_at > 0.6:  # 留着半秒前的画面，锁屏时屏幕变暗的那一下不算
            self.keep, self.keep_next, self.keep_at = self.keep_next, im, now
        return im

    def _rest_picture(self):
        """手机在用相机或麦克风，画面让开了：最后的画面变糊变暗，写上一句话。"""
        if not self.camera and self.resting and self.resting[1].size == (self.w, self.h):  # 正在换回来，还用刚才那张
            return self.resting[1]
        if self.camera and self.shot is not None:
            im = self._covered(self._shot_picture())
            self.resting = None, im
            return self._hinted(im) if self.hint else im
        if self.last is None:  # 刚改过大小
            self._live_picture()
        kind, words = self.camera or "camera", "用完自动回来"
        if self.taking:
            words = "正在接回画面"
        elif time.time() - self.refused < 6:
            words = "先在手机上退出相机，画面就回来"
        key = (kind, words, self.w, self.h, self.private, id(self.last))
        if self.resting is None or self.resting[0] != key:
            im = self.last if self.last is not None else Image.new("RGB", (self.w, self.h))
            if im.size != (self.w, self.h):
                im = im.resize((self.w, self.h), Image.BILINEAR)
            im = LockPage.dim(haze(self._covered(im).convert("RGB"), 1.0)).point([round(v * 0.72) for v in range(256)] * 3)
            d, p, (x, y) = ImageDraw.Draw(im), self.short / PT, (self.w / 2, self.h / 2)
            sign, what = ("\ue722", "相机") if kind == "camera" else ("\ue720", "麦克风")
            d.text((x, y - 50 * p), sign, font=font("SegoeIcons.ttf", round(40 * p)), fill=(245, 245, 245), anchor="mm")
            d.text((x, y + 4 * p), "手机正在用" + what, font=font("msyh.ttc", round(20 * p)), fill=(250, 250, 250), anchor="mm")
            d.text((x, y + 36 * p), words, font=font("msyh.ttc", round(14 * p)), fill=(190, 190, 192), anchor="mm")
            self.resting = key, im
        return self.resting[1]

    def _shot_picture(self):
        """手机在拍：这时没有平常的视频，来的是屏幕镜像的画面，没开镜像就是截图，每秒四五张。缩到窗口的大小。"""
        shot = self.shot
        if isinstance(shot, av.VideoFrame):
            turned = shot.width > shot.height
            high = round(self.w * shot.height / shot.width) if turned else self.long
            shot = shot.reformat(self.w if turned else self.short, min(high, self.h) if turned else high, "rgb24").to_image()
        if shot.width <= shot.height:
            return self._upright(shot.resize((self.short, self.long), Image.BILINEAR, reducing_gap=2.0), self.turn)
        if self.w > self.h:
            return shot.resize((self.w, self.h), Image.BILINEAR, reducing_gap=2.0)
        small, im = shot.resize((self.w, round(self.w * shot.height / shot.width)), Image.BILINEAR, reducing_gap=2.0), Image.new("RGB", (self.w, self.h))
        im.paste(small, (0, (self.h - small.height) // 2))
        return im

    def _hinted(self, im):
        """画面上方的一句话，写在深色的小圆条里，过几秒自己消失。"""
        p, words = self.short / PT, self.hint[0]
        face = font("msyh.ttc", round(13 * p))
        w, h = round(face.getlength(words) + 30 * p), round(32 * p)
        x, y = (self.w - w) // 2, round((70 if self.h > self.w else 24) * p)
        dark = smooth((w, h), lambda d, k: d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), h * k / 2, fill=200))
        im = im.copy()
        im.paste((28, 28, 30), (x, y, x + w, y + h), dark)
        ImageDraw.Draw(im).text((self.w / 2, y + h / 2), words, font=face, fill=(245, 245, 247), anchor="mm")
        return im

    def _filming(self):
        """手机在拍，蓝牙还没连上：有截图时告诉一声怎么办，没有时试着接回画面。"""
        now = time.time()
        if self.shot is None:
            return self._take() if now - self.aside_at > 4 else None
        words = "正在连接触控，稍等一下"
        if self.finger.dead:
            words = "点不了屏幕：先打开电脑的蓝牙"
        elif now - self.finger.began > 5:
            self.finger.show()
            words = "想点屏幕：手机「设置 → 蓝牙」里点这台电脑"
        self.hint, self.dirty = (words, now + 5), True

    def _blind(self):
        """手机在拍，又看不到画面或者没连上蓝牙：这时点了也没用。"""
        return bool(self.camera) and (self.shot is None or not self.finger.ready)

    def _step_aside(self, camera):
        """画面让开，或者回来了：按着的都松开，两张图慢慢换过去。"""
        if (camera is None) != (self.camera is None):
            self.roll.stop(quiet=True)
            self.keys_down, self.look_at, self.taking, self.refused = set(), None, 0.0, 0.0
            self.shot, self.hint = None, None
            if self.grab == "phone":
                self.grab = None
            if camera:
                self.hands.clear()
                self.camera, self.aside_at, self.smooth, self.aside_n = camera, time.time(), None, self.painted
                self.hands.add("key", "/key", {"finger": True})
                self.finger.start()
                self._rest_picture()
            else:
                self.finger.stop()
            if camera:
                log("phone uses its %s, picture stands aside" % camera)
            else:
                took = max(0.1, time.time() - self.aside_at)
                log("picture is back, meanwhile %d other pictures came (%.1f a second), %d drawn, %s, %d touches" % (self.shots, self.shots / took, self.painted - self.aside_n, "mirrored" if self.smooth else "screenshots", self.finger.taps))
            self.shots = 0
            if self.mode == "live" and not self.move and self._live_picture() is not None:
                self._play("aside", 0.32)
        self.camera, self.dirty = camera, True

    def _take(self):
        """点了一下：试着现在就把画面接回来。手机真的在拍的时候，苹果不答应。"""
        if not self.taking:
            self.taking, self.dirty = time.time(), True
            self.hands.add("key", "/key", {"camera": "take"})

    def _page_now(self):
        if self.page is None:
            self.page = LockPage(self.w, self.h)
        return self.page

    def _waiting(self):
        return self.sent

    def _lock_picture(self, pad=None, clock=1.0, leave=0.0):
        now = time.time()
        t = now - self.shake_at
        shake = 13 * math.sin(t * 40) * max(0.0, 1 - t / 0.5) if t < 0.5 else 0.0
        lit = {k: 1.0 if at is None else max(0.0, 1 - (now - at) / 0.32) for k, at in self.lit.items()}
        title = (self.link.text or "正在连接手机") if self._waiting() else self.error
        return self._page_now().draw(self.pad if pad is None else pad, len(self.typed), self.n, title, lit, self._waiting(), shake, clock, leave, not self.sent, self.link.power)

    def _progress(self):
        return min(1.0, self.gone / self.move[1])

    def _advance(self):
        """动画从画出第一张时开始算；电脑偶尔卡一下，也不会跳过一大段。"""
        now = time.time()
        self.gone += min(0.05, now - self.drawn_at) if self.drawn_at else 0.0
        self.drawn_at = now

    def _picture(self):
        """现在手机屏幕上该是什么。返回 None 表示和刚才一样，不用重画。"""
        if self.move and self.move[0] == "open":  # 解锁：键盘散开，画面从模糊变清楚，轻轻落下来
            t = self._progress()
            live = self._covered(self._live_picture())
            if live is None:
                return self._lock_picture()
            e = ease(t)
            im = haze(live, (1 - e) ** 1.4, 1 + 0.1 * (1 - e))
            cover = 1 - soft(t / 0.5)
            return Image.blend(im, self._lock_picture(leave=t / 0.4), cover) if cover > 0.004 else im
        if self.move and self.move[0] == "close":  # 锁屏：画面退后、变模糊，时间浮出来
            t = self._progress()
            back = self.keep or self.keep_next or self.last
            page = self._lock_picture(pad=0.0, clock=soft((t - 0.35) / 0.65))
            if back is None or back.size != (self.w, self.h):
                return page
            back = self._covered(back)
            return Image.blend(haze(back, ease(t), 1 + 0.05 * ease(t)), page, soft((t - 0.1) / 0.75))
        if self.mode == "live" and self.link.busy and self.link.live is None and self.last is not None:
            im = LockPage.dim(self._covered(self.last))
            ImageDraw.Draw(im).text((self.w / 2, self.h / 2), self.link.text or "正在重新连接", font=font("msyh.ttc", round(20 * self.short / PT)), fill=(250, 250, 250), anchor="mm")
            return im
        if self.mode == "live" and self.move and self.move[0] == "aside":
            t = soft(self._progress())
            return Image.blend(self._covered(self._live_picture()), self._rest_picture(), t if self.camera else 1 - t)
        if self.mode == "live" and self.move and self.move[0] == "shot":
            return Image.blend(self.shot_from, self._rest_picture(), soft(self._progress())) if self.camera and self.shot_from.size == (self.w, self.h) else self._rest_picture()
        if self.mode == "live" and self.camera:
            return self._rest_picture() if self.dirty else None
        if self.mode == "live":
            before = self.last
            im = self._live_picture()
            return None if im is before and not self.dirty else self._covered(im)
        return self._lock_picture()

    # 横竖转换：整个手机转过去。跟着屏幕的节奏画，转的时候手机里的画面照样在动

    def _set_turn(self, turn):
        """窗口换成横的或者竖的。横过来放不下会往里挪，转回来时回到原来的地方。"""
        place, centre = (self.x, self.y, self.w, self.h), (self.x + self.w / 2, self.y + self.h / 2)
        home = self.upright_at[1] if self.upright_at and self.upright_at[0] == place else None  # 横着的时候被用户挪过，就不回去了
        lying, self.turn, self.last = self.turn in (90, -90), turn, None
        self._set_size(self.zoom, (0.5, 0.5))
        if home and lying and turn not in (90, -90):
            self.x, self.y = round(home[0] - self.w / 2), round(home[1] - self.h / 2)
        self._keep_inside()
        self.upright_at = ((self.x, self.y, self.w, self.h), (home if lying else centre)) if turn in (90, -90) and (home or not lying) else None

    def _start_turn(self, turn):
        self._end_veil()
        old, before = self.turn, (self.x + self.w / 2, self.y + self.h / 2, self.short)
        still = self._upright(self._rest_picture().convert("RGB"), {90: -90, -90: 90}.get(old, old)) if self.camera else None  # 画面让开了：转那张不动的
        self._set_turn(turn)
        u, k, room, edge = self.u, 6, round(70 * self.u), self.side + 2
        ground = Image.new("RGBA", (self.short + 2 * edge, self.long + 2 * edge))
        plate(ground, (edge - 1, edge - 1, self.short + 2, self.long + 2), self.radius + 1, self.radius + 1, (0, 0, 0, 255), 0.3)
        self._put_knobs(ground, edge, edge, 0, (self.short, self.long))
        # 影子：糊好的小图留着，转的时候只转它，不用每张重新糊
        size = (round((self.short + 2 * room) / k), round((self.long + 2 * room) / k))
        small = Image.new("L", (size[0] * 2, size[1] * 2))
        half_w, half_h = self.short / k, self.long / k
        ImageDraw.Draw(small).rounded_rectangle((size[0] - half_w, size[1] - half_h, size[0] + half_w, size[1] + half_h), self.radius * 2 / k, fill=255)
        small = small.resize(size, Image.BOX)
        far = faded(small.filter(ImageFilter.GaussianBlur(21 * u / k)), 0.5 if self.focus else 0.34)
        near = faded(small.filter(ImageFilter.GaussianBlur(5 * u / k)), 0.2)
        self.spin = {"old": old, "step": (turn - old + 180) % 360 - 180, "from": before, "ground": ground, "edge": edge, "shade": (far, near, k), "frame": None, "job": None, "steps": 0, "at": 0.0, "beat": 0.0167, "next": ((),), "began": 0.0}
        if still is not None:
            r, g, b = still.resize((self.short, self.long)).split()
            still = Image.merge("RGBA", (b, g, r, Image.new("L", r.size, 255)))
        self.spin["still"] = still
        frame = self.link.live.frame if self.link.live else None
        self.spin["face"], self.spin["frame"] = self._turn_face(frame, self.spin), frame
        self._play("turn", 0.5)
        most = math.ceil(max(1.0, before[2] / self.short) * math.hypot(*ground.size)) + 4
        self.spin["pages"] = [(self.glass, self.ground), (Layer(self.hwnd), Layer(self.shade))]  # 两页轮着用：一页给屏幕看，另一页画下一张
        for glass, ground in self.spin["pages"]:
            glass.room((most, most))
            ground.room((most + 2 * room, most + 2 * room))
        self._spin_draw(0.0)
        self.beat.start_()

    def _turn_face(self, frame, spin):
        """转动用的那张图：竖着的手机，连圆角、边上的亮线和侧边的按键。隐私打开时也盖着磨砂玻璃。"""
        im = spin["still"]
        if im is None and frame is not None:
            im = self._frosted(frame, 1.0, 0) if self.private or self.veil > 0 else self._sharp(frame, 0)
        face, edge = spin["ground"].copy(), spin["edge"]
        if im is None:
            im = Image.new("RGBA", (face.width - 2 * edge, face.height - 2 * edge), (0, 0, 0, 255))
        self._inlay(face, im, edge, edge)
        return face

    def _spin_step(self):
        """屏幕每刷新一次来一下。"""
        if not self.move or self.move[0] != "turn":  # 中间来了别的动画
            return self._end_turn(False)
        self._advance()
        spin, frame, now = self.spin, self.link.live.frame if self.link.live else None, time.time()
        beat = min(0.034, max(0.004, now - spin["at"])) if spin["at"] else 0.0167
        spin["beat"], spin["at"] = spin["beat"] * 0.7 + beat * 0.3, now
        t = self._spin_show()
        if t >= 1:
            return self._end_turn(True)
        if spin["job"] and spin["job"].done():
            spin["face"], spin["job"] = spin["job"].result(), None
        if spin["still"] is None and frame is not None and frame is not spin["frame"] and spin["job"] is None:
            spin["frame"], spin["job"] = frame, self.helper.submit(self._turn_face, frame, spin)
        self._spin_draw(min(1.0, (self.gone + spin["beat"]) / self.move[1]))  # 画的是下一次刷新时该有的样子
        return None

    def _spin_draw(self, t):
        """开始画 t 这一刻的样子，几个线程一起画，不等它们画完。"""
        spin, e = self.spin, soft(t)
        glass, ground = spin["pages"][spin["steps"] % 2]
        angle, (x0, y0, short) = spin["old"] + spin["step"] * e, spin["from"]
        x, y = self.x + self.w / 2, self.y + self.h / 2
        x, y, scale = x0 + (x - x0) * e, y0 + (y - y0) * e, (short + (self.short - short) * e) / self.short
        c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))

        def room(w, h):  # 转过去以后占多大，左上角在桌面哪里，中心在里面的哪一点
            wide, high = math.ceil((w * c + h * s) * scale) + 3, math.ceil((w * s + h * c) * scale) + 3
            at = math.floor(x - wide / 2), math.floor(y - high / 2)
            return (wide, high), at, (x - at[0], y - at[1])

        size, at, centre = room(*spin["face"].size)
        jobs = whirl(self.crew, glass.canvas(), spin["face"], size, centre, angle, scale)
        far, near, k = spin["shade"]
        down = 16 * self.u
        full, spot, middle = room(far.width * k, far.height * k + 2 * down)
        small, turned = (math.ceil(full[0] / k) + 1, math.ceil(full[1] / k) + 1), []
        for im, drop in ((far, down), (near, 3 * self.u)):
            p, q = math.cos(math.radians(angle)) / scale, math.sin(math.radians(angle)) / scale
            u, v = middle[0] / k, (middle[1] + drop) / k
            turned.append(im.transform(small, Image.AFFINE, (p, q, im.width / 2 - p * u - q * v, -q, p, im.height / 2 + q * u - p * v), Image.BILINEAR))
        alpha = ImageChops.add(*turned)
        zero = Image.new("L", small)
        shade = Image.merge("RGBA", (zero, zero, zero, alpha))
        jobs += whirl(self.crew, ground.canvas(), shade, full, (small[0] * k / 2, small[1] * k / 2), 0, k, ((far.width * k + 2 * down) * scale, (far.height * k + 2 * down) * scale, angle))
        spin["next"] = jobs, t, (glass, at, size), (ground, spot, full), shade, spin["face"]

    def _spin_show(self):
        """画好的那一张放上屏幕。"""
        jobs, t, phone, shade = self.spin["next"][:4]
        for job in jobs:
            job.result()
        for page, at, size in (shade, phone):
            page.push(at, 255 * self.fade, size)
        self.dirty, self.shade_key, self.drawn_key = False, None, None
        if not self.spin["steps"]:
            self.spin["began"] = time.time()
        self.spin["steps"] += 1
        self.painted += 1
        return t

    def _end_turn(self, done):
        spin, self.spin = self.spin, None
        if not self.sizing:
            self.beat.stop_()
        for job in spin["next"][0]:  # 还在画的先等它画完，再动那两页
            job.result()
        for page in spin["pages"][1]:
            page.close()
        self.shade_key, self.frame_line, self.dirty = None, 0.0, True
        if done:
            self.move, self.frame = None, 0.0
            self._land()
            if spin["steps"] > 5:
                log("turning: %d pictures a second" % ((spin["steps"] - 1) / max(0.01, self.drawn_at - spin["began"])))

    def _land(self):
        """转完停下来：直接画好放上去，不走平常那条慢的路，手机里正在放的视频才不会顿一下。"""
        frame = self.link.live.frame if self.link.live else None
        if frame is None or self.camera or self.fade < 1 or self.mode != "live":
            return self.paint()
        hidden = self.private or self.veil > 0
        im, base = self._frosted(frame, 1.0) if hidden else self._sharp(frame), self._base()
        if self.glass.size != base.size:
            self.glass._new(base.size)
        self.glass.canvas().paste(base, (0, 0))
        self._place(im)
        self.dirty, self.drawn_key, self.drawn_data = False, self.base_key, None
        self._shadow()
        b, g, r = (self._sharp(frame) if hidden else im).split()[:3]
        self.last = Image.merge("RGB", (r, g, b))
        return None

    def _glance(self):
        """现在画面的小样，用来看点了以后有没有变化。"""
        frame = self.link.live.frame if self.link.live else None
        return frame.reformat(width=162, height=352).to_image().convert("L") if frame is not None else None

    def _did_it_work(self, now, link):
        """手机偶尔会不理我们的触摸，也不说。连着点了三下（刚连上时两下）画面都一点没变，就自己重新接一次，不用再输密码。"""
        after, before, self.before = self._glance(), self.before, None
        if after is None or before is None or self.mode != "live" or link.busy or self.camera:
            return
        change = ImageChops.difference(before, after)
        for x, y in (self.point, getattr(self, "pointed", None) or self.point):  # 鼠标小圆点自己的变化不算
            change.paste(0, (int(x * 162) - 13, int(y * 352) - 13, int(x * 162) + 14, int(y * 352) + 14))
        if change.getextrema()[1] >= 20:
            self.ignored, self.worked = 0, link.live
        else:
            self.ignored += 1
        if self.ignored >= (3 if self.worked is link.live else 2) and now - link.again_at > 60:
            self.ignored, link.again_at = 0, now
            log("clicks change nothing")
            link.do("again")

    def _borders(self):
        """屏幕的四个圆角和边上的亮线：每张画面都要重新盖上去的几小块。"""
        key = (self.base_key, self.w, self.h, self.private)
        if self.border_key != key:
            w, h, base = self.w, self.h, self.base
            c = next(i for i in range(min(w, h) // 2) if self.mask.getpixel((0, i)) == 255 and self.mask.getpixel((i, 0)) == 255) + 1
            boxes = [(0, 0, w, 2), (0, h - 2, w, h), (0, 0, 2, h), (w - 2, 0, w, h)]
            boxes += [(x, y, x + c, y + c) for x in (0, w - c) for y in (0, h - c)]
            self.border = []
            for box in boxes:
                at = (box[0] + self.side, box[1] + self.top)
                ground = base.crop((*at, box[2] + self.side, box[3] + self.top))
                self.border.append((box, at, ground, self.mask.crop(box), self.rim.crop(box), self.white.crop(box)))
            self.border_key = key
        return self.border

    def _quick(self):
        """实时画面走的快路：只换手机屏幕那一块，直接写进窗口的内存。不合适时返回 False，用平常的画法。"""
        link = self.link
        frame = link.live.frame if link.live else None
        if frame is None or self.dirty or self.camera or self.fade < 1 or self.veiling or self.mode != "live" or self.move or self.drawn_key is None or self.drawn_key != self.base_key:
            return False
        w, h, now = self.short, self.long, time.time()
        size = (217, 473) if self.veil > 0 else (round(w * 1296 / 1290), round(h * 2816 / 2796))
        small = frame.reformat(width=size[0], height=size[1], format="bgra", interpolation="AREA")
        plane = small.planes[0]
        data = bytes(plane)
        if data == self.drawn_data:  # 和窗口上的一样，不用再画
            self.black_since = None
            return True
        raw = Image.frombuffer("RGBA", (plane.line_size // 4, small.height), data, "raw", "RGBA", 0, 1)
        if max(high for _, high in raw.resize((24, 52), Image.NEAREST).getextrema()[:3]) < 12:
            return False  # 可能黑屏了，让平常的画法仔细看
        self.black_since, self.drawn_data = None, data
        im = clear = self._upright(raw.crop((0, 0, 216, 470) if self.veil > 0 else (0, 0, w, h)), self.turn)
        if self.veil > 0:
            im = self.frost.cover(clear.convert("RGB"), (self.w, self.h), 1.0, True)
        self._place(im)
        if now - self.keep_at > 0.6:
            b, g, r, _ = clear.split()
            self.last = Image.merge("RGB", (r, g, b))
            if self.last.size != (self.w, self.h):
                self.last = self.last.resize((self.w, self.h), Image.BILINEAR)
            self.keep, self.keep_next, self.keep_at = self.keep_next, self.last, now
        return True

    def paint(self):
        if self.spin:  # 正在转，下一张马上就来
            return None
        picture = self._picture()
        self.dirty, self.drawn_data = False, None
        if picture is None:
            return None
        self.framed = False
        whole = self._base().copy()
        if picture.size != (self.w, self.h):
            picture = picture.resize((self.w, self.h))
        r, g, b = picture.split()[:3]
        self.inside = Image.merge("RGBA", (b, g, r, self.white.getchannel("A")))
        whole.paste(self.inside, (self.side, self.top), self.mask)
        whole.paste(self.white, (self.side, self.top), self.rim)
        self.glass.show(whole, (self.x - self.side, self.y - self.top), 255 * self.fade, "RGBA")
        self.drawn_key = self.base_key
        self._shadow()
        self.painted += 1
        return None

    # 大约每 15 毫秒看一次

    def _play(self, name, long):
        self.move, self.dirty, self.drawn_at, self.gone = (name, long), True, None, 0.0

    def _show(self, mode):
        if mode == self.mode:
            return
        self._release_all()
        self.mode, self.dirty, self.black_since, self.dark_since, self.bright = mode, True, None, None, 0
        if mode == "live":
            self.mirror.start()
            self.hands.add("key", "/key", {"keyboard": "off"})  # 拔掉输密码用的键盘，打字时手机才会弹出屏幕键盘
            self._page_now()
            self.last = None
            self._play("open", 0.7)
        else:
            if self.turn:
                self._set_turn(0)
            self.page, self.pad, self.pad_at = None, 0.0, 0.0
            self._play("close", 0.6)
        log("showing " + mode)

    def _under_mouse(self):
        """鼠标在哪：none、bar（外框、工具栏）、corner:xy、phone，加上按手机左上角算的位置。"""
        try:
            x, y = win32gui.GetCursorPos()
        except win32gui.error:  # 电脑锁屏或关机时，Windows 不告诉我们鼠标在哪
            return "none", 0, 0
        if win32gui.WindowFromPoint((x, y)) != self.hwnd:
            return "none", 0, 0
        px, py = x - self.x, y - self.y
        if 0 <= px < self.w and 0 <= py < self.h and (self.sizing or self.mask.getpixel((px, py)) > 100):
            return "phone", px, py
        reach = 26 * self.u
        if self.frame > 0.4:
            top = -self.top if py < 0 else 0
            near_x = 0 if px < reach else 1 if px > self.w - reach else None
            near_y = 0 if py < top + 9 * self.u else 1 if py > self.h - reach else None
            if near_x is not None and near_y is not None:
                return f"corner:{near_x}{near_y}", px, py
        return "bar", px, py

    def _spot_at(self, px, py):
        reach = between(self.w + 2 * self.side, self.u) / 2
        for name, (cx, cy) in self._spots().items() if self.frame >= 0.6 else ():
            if abs(px - cx) < (10.4 if name in LIGHTS else reach) * self.u and abs(py - cy) < 15 * self.u:
                return name
        if 0 <= px < self.w and 0 <= py < self.h:  # 屏幕里面都是手机的，按键只在外面这一条
            return None
        more = 4 * self.u
        for name, (edge, x, y, w, h) in self._knobs().items() if self.slide > 0.4 else ():
            a, b = (0, more) if edge in ("left", "right") else (more, 0)
            if x - a <= px < x + w + a and y - b <= py < y + h + b:
                return name
        return None

    def _step(self, value, goal, seconds, dt):
        if value == goal:
            return value
        self.dirty = True
        change = dt / seconds
        return min(goal, value + change) if goal > value else max(goal, value - change)

    def tick(self):
        now, link = time.time(), self.link
        dt = min(0.05, now - getattr(self, "ticked", now))
        self.ticked = now
        # 刚开机时别的程序会一个个冒出来，先别让它们盖住
        early = "signin" in sys.argv and now - self.born < 90
        if self.floating and not early and win32gui.GetForegroundWindow() not in (0, self.over_window):
            self._float(False)
        if win32gui.IsIconic(self.hwnd):
            self._look_behind(False)
            return None if self.tucked else self._follow(now, link)
        # 出现和收起的时候画面不变，只变透明度，跟着屏幕的节奏走，见 _go_step
        if self.fade < 1 and not self.going:
            self._go(True)
        if self.going:
            return None
        if self.veiling and (self.move or self.sizing or self.mode != "live" or link.live is None):
            self._end_veil()
        # 鼠标
        where, px, py = self._under_mouse()
        if where == "none":
            self.over_since = 0.0
        else:
            self.over_since = self.over_since or now
        if where in ("bar",) or where.startswith("corner") or (where == "phone" and py < 30 * self.u and not self.grab) or self.grab in ("window", "size", "button"):
            self.top_at = now
        dirty, line = self.dirty, getattr(self, "frame_line", 0.0)
        self.frame_line = self._step(line, 1.0 if now - self.top_at < 0.45 else 0.0, 0.3, dt)
        self.dirty, self.framed = dirty, self.framed or self.frame_line != line
        self._look_behind(where != "none" or self.frame_line > 0 or bool(self.grab))
        self.frame = ease(self.frame_line) if now - self.top_at < 0.45 else soft(self.frame_line)
        # 侧边的按键：平时藏着，鼠标到了旁边滑出来，走开一会儿再收回去；拖角的时候也留着
        if self.grab in ("size", "button") or (not self.grab and self._beside(where, px, py)):
            self.side_at = now
        if not self.spin:
            dirty, line = self.dirty, self.slide_line
            self.slide_line = self._step(line, 1.0 if now - self.side_at < 0.6 else 0.0, 0.24, dt)
            self.slide = round(soft(self.slide_line), 3)
            self.dirty, self.framed = dirty, self.framed or self.slide_line != line
        # 手机屏幕上也出现鼠标，跟着一起走
        if self.mode == "live" and link.light is not None and not self._blind() and (self.grab == "phone" or (where == "phone" and not self.grab)):
            spot = self.point if self.grab == "phone" else self._to_phone(px, py)
            if spot != getattr(self, "pointed", None) and not self.move:
                self.pointed = spot
                self.hands.hover(*spot)
        else:
            self.pointed = None
        over = self._spot_at(px, py) if where != "none" and self.grab in (None, "button") else None
        if over != self.over:
            self.over, self.framed = over, True
        if self.grab == "button" and self.over == self.button and self.button.startswith("volume") and now - self.held_at > 0.45 and now - self.volume_at > 0.13:
            self._volume(self.button)  # 按住不放，一格一格接着调
        # 锁屏页：鼠标移过来就出现键盘，走开几秒后变回时间
        if self.mode == "lock":
            if where == "none" or self.typed or self.sent or self.error:
                self.hushed = False
            if (where != "none" and not self.hushed) or self.typed or self.sent or self.error:
                self.pad_at = now
            self.pad_line = self._step(getattr(self, "pad_line", 0.0), 1.0 if now - self.pad_at < 2.5 else 0.0, 0.34, dt)
            self.pad = soft(self.pad_line)
            if link.live is not None:
                self.tries = 0
                if self.error.startswith("手机正在用相机"):
                    self.error, self.dirty = "", True
            elif not link.busy and link.jobs.empty():
                came = self.over_since and self.warmed != self.over_since and now - self.over_since > 0.2 and now - self.warm_at > 25
                filming = getattr(link, "filming", 0.0)  # 连的时候手机开着相机：相机一关就能连上，所以自己接着试，最多五分钟
                if filming and now - filming < 300 and not self.typed and not self.sent and not self.error:
                    self.error, self.error_at, self.dirty = "手机正在用相机，用完自动连上", now, True
                if came or ((self.tries or (filming and now - filming < 300)) and now - self.born > 0.5 and now - self.warm_at > 10):
                    if came:
                        link.filming = 0.0  # 人来了：重新算五分钟
                    self.warm_at, self.warmed = now, self.over_since  # 每次移过来只连一次
                    self.tries = max(0, self.tries - 1)
                    link.do("warm")
        else:
            self.pad_line = 1.0 if self.move and self.move[0] == "open" else 0.0
        for k, at in list(self.lit.items()):
            self.dirty = True
            if at is not None and now - at > 0.32:
                del self.lit[k]
        # 平滑地放大缩小
        if self.zoom_goal is not None:
            self._start_sizing()
        if self.sizing and (self.move or (self.grab != "size" and self.zoom_goal is None)):  # 别的动画来了，或者松手的消息丢了
            if self.zoom_goal is not None:
                self._set_size(self.zoom_goal, (0.5, 0.5))
                self.zoom_goal = None
            self._end_sizing()
            self._save()
        if self.spin:  # 转动跟着屏幕的节奏走，不在这里画
            if self.move is None or self.move[0] != "turn":
                self._end_turn(False)
            elif not self.beat.on.is_set():
                self.beat.start_()
        elif self.move:
            self.dirty = True
            self._advance()
            if self._progress() >= 1:
                self.move = None
        self._follow(now, link)
        if self.look_at and now > self.look_at:
            self.look_at = None
            self._did_it_work(now, link)
        # 滑动的时候，每秒来了几张、画了几张：记一行，看流畅不流畅（半分钟最多一次）
        if (self.grab == "phone" or self.roll.held) and link.live and not self.pace and now - self.paced_at > 30:
            self.pace = now, link.live.count, self.painted
        elif self.pace and now - self.pace[0] > 1.5:
            began, came, drawn = self.pace
            if link.live and link.live.count - came > 20:
                log("moving: %d pictures a second came, %d drawn" % ((link.live.count - came) / (now - began), (self.painted - drawn) / (now - began)))
                self.paced_at = now
            self.pace = None
        away = self.mode == "live" and link.busy and link.live is None
        if away != self.away:
            self.away, self.dirty = away, True
        minute = time.strftime("%H:%M")
        if self.mode == "lock" and (minute != self.minute or self.sent or now - self.shake_at < 0.55):
            self.minute, self.dirty = minute, True
        if self.framed and not self.sizing and not self._reframe():
            self.dirty = True
        if self.dirty and not self.sizing and not self.spin:
            self.paint()
        return None

    def _go(self, here):
        """出现或收起。先把画面画好，后面每一步只换透明度和位置，几乎不花时间，所以很顺。"""
        if here and self.dirty:
            self.paint()
        self.going, self.gone_n = (here, time.time(), self.fade), 0
        self.beat.start_()

    def _go_step(self):
        """屏幕每刷新一次来一下。"""
        here, began, start = self.going
        t = min(1.0, (time.time() - began) / (0.26 if here else 0.24))
        self.fade = start + ((1.0 if here else 0.0) - start) * soft(t)
        self.gone_n += 1
        down = 0 if here else round(16 * self.u * (1 - self.fade))  # 收起时轻轻往任务栏那边沉一点
        for layer in (self.glass, self.ground):
            size, (x, y) = layer.shown
            layer.push((x, y + down), 255 * self.fade, size)
            layer.shown = size, (x, y)
        if t < 1:
            return
        self.going, self.dirty = None, True
        self.beat.stop_()
        if not here:
            log("closing: %d pictures a second" % (self.gone_n / max(0.01, time.time() - began)))
            self._tuck()

    def _tuck(self):
        """关掉以后：和手机断开，图标留在任务栏里等着。再点图标就回来。"""
        self.fade, self.leaving, self.tucked = 0.0, False, True
        win32gui.ShowWindow(self.hwnd, wc.SW_MINIMIZE)
        self._look_behind(False)
        self.typed, self.sent, self.error, self.typing = "", False, "", False
        self._show("lock")
        self.move, self.pad_line = None, 0.0
        self.mirror.stop()
        self.link.do("rest")
        user32.SetTimer(self.hwnd, 1, 500, None)  # 收着的时候几乎不用电脑

    def _untuck(self):
        """点了任务栏的图标：回到原来的地方，自己去连手机，和刚打开时一样。"""
        self.tucked, self.born, self.tries, self.warm_at = False, time.time(), 6, 0.0
        self.seen_done, self.link.error, self.lost_at, self.link.filming = self.link.done, "", None, 0.0
        self.black_since = self.dark_since = None
        self.link.page, self.link.locked, self.link.locked_asked, self.dirty = None, None, 0.0, True
        user32.SetTimer(self.hwnd, 1, 10, None)
        log("back from the taskbar")

    def _follow(self, now, link):
        """跟着手机的状态走：解锁好了、锁屏了、断开了、转方向了。"""
        if not link.busy and link.jobs.empty():
            if link.done != self.seen_done:
                self.seen_done, self.error, self.sent = link.done, "", False
                self._save()
                self._show("live")
                self.typed = ""
            elif link.error:
                self.error, link.error, self.typed, self.sent = link.error, "", "", False
                self.error_at = self.shake_at = now
        if self.error and now - self.error_at > 8:
            self.error, self.dirty = "", True
        if self.mode == "lock" and len(self.typed) >= self.n and not self.sent:
            self._send_code()
        live = link.live
        camera = getattr(live, "camera", None) if live and live.alive() else None
        if camera != self.camera:
            self._step_aside(camera)
        if live and self.mode == "live" and not self.mirror.job:  # 它自己停了：过一会儿再开
            self.mirror.start()
        if camera or self.mirror.frame is None:
            self.filmed = now
        elif now - self.filmed > MIRROR_REST:
            self.mirror.stop()  # 手机上的镜像跟着断开；接收程序过一会儿重新等着
            log("mirroring ended: no camera for %d s" % (now - self.filmed))
        if camera:
            self.black_since = self.dark_since = self.lost_at = None
            self.bright = 0
            shot = None if live.parked else self.mirror.frame or getattr(live, "shot", None)
            if (self.mirror.frame is not None) != self.smooth:
                self.smooth = self.mirror.frame is not None
                self.hands.add("key", "/key", {"smooth": self.smooth})
            if shot is not self.shot:
                first, before = self.shot is None and not self.move, self.resting[1] if self.resting else None
                self.shot, self.dirty, self.shots = shot, True, self.shots + (shot is not None)
                if first and before is not None and self.mode == "live":
                    self.shot_from, self.hint = before, ("想更流畅：控制中心 → 屏幕镜像 → Phone Window" if self.mirror.frame is None else "", now + 6)
                    self.hint = self.hint if self.hint[0] else None
                    self._play("shot", 0.25)
            if self.hint and now > self.hint[1]:
                self.hint, self.dirty = None, True
            refused = getattr(live, "refused", 0.0)
            if self.taking and (refused > self.taking or now - self.taking > 6):  # 手机没答应
                self.taking, self.refused, self.dirty = 0.0, now, True
            elif self.refused and now - self.refused > 6:
                self.refused, self.dirty = 0.0, True
            if live.parked and not link.busy and link.jobs.empty() and not self.typed:  # 用完就锁了屏：不去点亮它
                self.locked_at = now
                self._show("lock")
                link.do("rest")
            return
        link.wary = self.mode == "lock"
        if link.locked is not self.told_lock:
            self.told_lock, self.dirty = link.locked, True
        dark = now - self.black_since if self.black_since else 0
        if self.mode == "live" and dark > (0.7 if not self.turn else 4) and (link.locked or (link.locked is None and dark > 5)):  # 手机说锁了才算；一直问不到才靠猜
            self._show("lock")
        if link.live is None or link.light is None:
            if self.mode == "live" and not link.busy:
                self.lost_at = getattr(self, "lost_at", None) or now
                if now - self.lost_at > 1.5 and now - link.again_at > 20:  # 先自己接一次，不用重输密码
                    self.lost_at, link.again_at = None, now
                    link.do("again")
                elif now - self.lost_at > 1.5:
                    self.lost_at = None
                    self.error, self.error_at = "手机断开了，输入密码重连", now
                    link.do("rest")
                    self._show("lock")
            return
        self.lost_at = None
        if link.light < 12:
            self.bright = 0
            self.dark_since = self.dark_since or now
            if self.mode == "lock" and now - self.dark_since > REST_AFTER and not link.busy and not self.typed:
                self.dark_since = None
                link.do("rest")
        elif link.page:
            self.dark_since, self.bright = None, 0
            if not link.busy:
                self._show("lock")
        else:
            self.dark_since = None
            self.bright += 1
            if self.mode == "lock" and self.bright > 35 and link.locked in (False, "?") and not link.busy and link.jobs.empty() and not self.typed and now - self.locked_at > 3:
                self._show("live")
        turn = getattr(link.live, "rotation", 0)
        if self.mode == "live" and turn != self.turn and not self.move and not self.sizing and self.grab is None:
            self._start_turn(turn)
            log(f"turned to {turn}")

    # 输密码

    def digit(self, d):
        if self.sent or len(self.typed) >= self.n:
            return
        if not self.typed:
            self.error = ""
            self.link.do("prepare")
        self.typed += d
        self.lit[d] = time.time()
        self.dirty = True

    def _send_code(self):
        self.sent = True
        code = self.typed
        self.typed = "•" * len(code)  # 窗口里只留个数
        self.link.do("unlock", code)

    def delete(self):
        if not self.sent and self.typed:
            self.typed, self.dirty = self.typed[:-1], True

    # 鼠标和键盘

    def _to_phone(self, px, py):
        """窗口里的位置换成手机上的位置，横着的时候也对。"""
        x, y = px / self.w, py / self.h
        return {90: (y, 1 - x), -90: (1 - y, x), 180: (1 - x, 1 - y)}.get(self.turn, (x, y))

    def _release_all(self):
        if self.grab == "phone":
            self.hands.touch("up", *self.point)
            self.grab = None
        elif self.grab in ("size", "window"):  # 拖到一半鼠标被拿走了，当作松手
            self.grab = None
        if self.keys_down:
            self.hands.add("key", "/key", {"usages": []})
        self.roll.stop()
        self.keys_down = set()

    def act(self, name):
        if name == "close":
            if self.tucked:  # 收着的时候又在图标上选了「关闭窗口」：真的退出
                return win32gui.DestroyWindow(self.hwnd)
            if self.leaving:
                return None
            self._save()
            if win32gui.IsIconic(self.hwnd):
                return self._tuck()
            if self.spin:
                self._end_turn(False)
            if self.sizing:
                self.zoom_goal = None
                self._end_sizing()
            self._end_veil()
            self._release_all()
            self.leaving, self.move = True, None
            if self.dirty:
                self.paint()
            self._go(False)
        elif name == "minimize":
            win32gui.ShowWindow(self.hwnd, wc.SW_MINIMIZE)
        elif name == "zoom":  # 真实大小和大一点之间切换
            self.zoom_goal = 1.0 if self.zoom > 1.05 else min(self._limits()[1], 1.4)
        elif name in ("larger", "smaller"):
            low, high = self._limits()
            self.zoom_goal = min(high, max(low, (self.zoom_goal or self.zoom) * (1.12 if name == "larger" else 1 / 1.12)))
        elif name == "actual":
            self.zoom_goal = 1.0
        elif name == "private":  # 只挡住电脑上的画面，手机照常运行，点击和打字也照常
            self._switch()
        elif name == "pin":  # 一直浮在别的窗口上面，再按一下变回普通窗口
            self.pinned, self.framed = not self.pinned, True
            self._float(False)
            self._save()
            log("on top " + ("on" if self.pinned else "off"))
        elif name == "silent":  # 操作按钮：按住一会儿，手机就在响铃和静音之间切换
            if self.link.live and (not self.camera or self.shot is not None):
                self.hands.button("action")
        elif name == "power":
            if self.mode == "live":
                return self.act("lock")
            if not self.sent:  # 已经锁着：收起或者叫出键盘，不去碰手机
                self.typed, self.hushed, self.dirty = "", self.pad > 0.5, True
                self.pad_at = 0.0 if self.hushed else time.time()
        elif self.mode != "live":
            return
        elif self.camera and (self.shot is None or (self._blind() and name not in ("home", "lock"))):
            self._filming()
        elif name == "home":
            self.roll.stop()
            self.hands.button("home")
        elif name == "back":  # 从左边往右滑：返回上一页
            self._stroke(0.004, 0.62, 0.5)
        elif name == "lock":
            self.hands.button("lock")
            self.locked_at = time.time()
            self._show("lock")
        elif name == "apps":  # 从底部上滑，停一下
            self.roll.stop()
            for i in range(11):
                self.hands.touch("down", 0.5, 0.992 - 0.045 * i)
                self.hands.wait(0.018)
            self.hands.wait(0.55)
            self.hands.touch("up", 0.5, 0.542)
        elif name == "search":  # 回主屏幕，往下拉
            self.hands.button("home")
            self.hands.wait(0.7)
            for i in range(9):
                self.hands.touch("down", 0.5, 0.35 + 0.03 * i)
                self.hands.wait(0.018)
            self.hands.touch("up", 0.5, 0.59)

    def _volume(self, name):
        """按一下音量键。每次都按下再松开，中途断线也不会一直加上去。"""
        self.volume_at = time.time()
        if self.link.live and (not self.camera or self.shot is not None):  # 相机里音量键就是快门
            self.hands.button(name)

    def mouse_down(self):
        if self.spin:  # 正在转，半秒就好
            return
        where, px, py = self._under_mouse()
        self._press(where, px, py)

    def _press(self, where, px, py):
        spot = self._spot_at(px, py)
        self.grab_from, self.grab_at = win32gui.GetCursorPos(), (self.x, self.y, self.w, self.h, self.zoom)
        if spot:
            self.grab, self.button, self.dirty = "button", spot, True
            if spot.startswith("volume"):
                self.held_at = time.time()
                self._volume(spot)
        elif where.startswith("corner"):
            self.grab, self.held = "size", (1 - int(where[7]), 1 - int(where[8]))
        elif where == "bar":
            self.grab = "window"
        elif self.mode == "live" and self._blind():
            self._filming()
        elif self.mode == "live":
            self.grab, self.point, self.pressed_at, self.pressed_py = "phone", self._to_phone(px, py), time.time(), (px, py)
            self.roll.stop()
            self.before = self._glance()
            self.hands.touch("down", *self.point)
        else:
            hit = self._page_now().hit(px, py) if self.pad > 0.5 else ""
            if hit.isdigit():
                self.digit(hit)
            elif hit == "delete" and self.typed:
                self.delete()
            elif hit == "delete":  # Cancel：收起键盘，回到时间；鼠标移开再过来，或者再点一下，键盘又出现
                self.hushed, self.pad_at = True, 0.0
            else:
                self.hushed, self.grab = False, "window"
        if self.grab:
            win32gui.SetCapture(self.hwnd)

    def mouse_move(self, px, py):
        x, y = win32gui.GetCursorPos()
        dx, dy = x - self.grab_from[0], y - self.grab_from[1]
        x0, y0, w0, h0, zoom0 = self.grab_at
        if self.grab == "phone":
            self.point = self._to_phone(px, py)
            self.hands.touch("move", *self.point)
        elif self.grab == "window":
            self.x, self.y = x0 + dx, y0 + dy
            self._look_behind(True)
            if self._reframe():  # 玻璃后面的画面跟着走
                return
            self.dirty = True
            place = wc.SWP_NOSIZE | wc.SWP_NOZORDER | wc.SWP_NOACTIVATE
            win32gui.SetWindowPos(self.hwnd, 0, self.x - self.side, self.y - self.top, 0, 0, place)
            self._shadow()
        elif self.grab == "size":
            grow_x, grow_y = dx if self.held[0] == 0 else -dx, dy if self.held[1] == 0 else -dy
            ratio = max((w0 + grow_x) / w0, (h0 + grow_y) / h0)
            zoom = zoom0 * ratio
            self.size_goal = 1.0 if abs(zoom - 1) < 0.02 else zoom  # 靠近真实大小时吸住
            self._start_sizing()

    def mouse_up(self, px, py):
        grab, self.grab = self.grab, None
        win32gui.ReleaseCapture()
        if grab == "phone":
            self.hands.touch("up", *self.point)
            if time.time() - self.pressed_at < 0.5:
                self.look_at = time.time() + 0.9
            moved = abs(px - self.pressed_py[0]) + abs(py - self.pressed_py[1])
            if moved < 6 * self.u and time.time() - self.pressed_at < 0.5 and py > self.h * (0.972 if not self.turn else 0.95) and 0.32 < px / self.w < 0.68:
                self.act("home")  # 点最下面那条横线
            elif moved < 6 * self.u and time.time() - self.pressed_at < 0.5 and not self.camera:
                # 在电脑上点了一下：给手机插上键盘，打字和电脑上一样；用手一碰手机，phone_screen.py 就把它拔掉
                self.typing = True
                self.hands.add("key", "/key", {"keyboard": "soon"})
        elif grab == "button":
            name, self.button, self.dirty = self.button, None, True
            if self._spot_at(px, py) == name and not name.startswith("volume"):  # 音量在按下去的时候就调了
                self.act(name)
        elif grab == "window":
            monitor = win32api.MonitorFromPoint((self.x + self.w // 2, self.y + self.h // 2), wc.MONITOR_DEFAULTTONEAREST)
            if int(monitor) != int(self.monitor):  # 换了屏幕，还是和真手机一样大
                self._use_monitor(monitor)
                self._set_size(self.zoom, (0.5, 0.5))
            self._save()
        elif grab == "size":
            if self.sizing:
                self.grab = "size"
                self._size_step()
                self.grab = None
                self._end_sizing()
            self._save()

    SHORTCUTS = {0x50: "private", 0x31: "home", 0x32: "apps", 0x33: "search", 0x34: "back", 0x4C: "lock", 0x30: "actual", 0x60: "actual", 0xBB: "larger", 0x6B: "larger", 0xBD: "smaller", 0x6D: "smaller"}

    def key(self, wparam, lparam, down):
        if win32api.GetKeyState(wc.VK_CONTROL) < 0 and wparam in self.SHORTCUTS:
            if down and not lparam >> 30 & 1:
                self.act(self.SHORTCUTS[wparam])
            return
        if self.mode == "lock":
            if down:
                if 0x30 <= wparam <= 0x39 or 0x60 <= wparam <= 0x69:
                    self.digit(str(wparam - (0x30 if wparam < 0x60 else 0x60)))
                elif wparam == wc.VK_BACK:
                    self.delete()
            return
        if self.camera:
            return
        scan, extended = (lparam >> 16) & 0xFF, lparam >> 24 & 1
        usage = (EXTENDED if extended else SCAN).get(scan)
        if 0x60 <= wparam <= 0x69:  # 小键盘的数字
            usage = 0x1E + (wparam - 0x61) % 10
        elif wparam == wc.VK_DECIMAL:
            usage = 0x37
        if usage is None or (down and usage in self.keys_down):
            return
        if down and usage == 0x19 and 0xE3 in self.keys_down:
            self._paste_text()
        (self.keys_down.add if down else self.keys_down.discard)(usage)
        # 打字母时给手机插上键盘：候选字前面有 1 2 3，按数字就选；不打了会自己拔掉，屏幕键盘再出来
        typing = {"typing": True} if down and 0x04 <= usage <= 0x1D and 0xE3 not in self.keys_down else {}
        self.typing = self.typing or bool(typing)
        self.hands.add("key", "/key", {"usages": sorted(self.keys_down), **typing})

    def _paste_text(self):
        """Ctrl+V：先把电脑上复制的文字交给手机。"""
        try:
            win32clipboard.OpenClipboard(self.hwnd)
            try:
                text = win32clipboard.GetClipboardData(wc.CF_UNICODETEXT) if win32clipboard.IsClipboardFormatAvailable(wc.CF_UNICODETEXT) else ""
            finally:
                win32clipboard.CloseClipboard()
        except win32clipboard.error:
            text = ""
        if text:
            self.hands.add("clip", "/clipboard", {"text": text})
            self.hands.wait(0.3)

    def scroll(self, delta, px, py):
        if win32api.GetKeyState(wc.VK_CONTROL) < 0:
            low, high = self._limits()
            self.zoom_goal = min(high, max(low, (self.zoom_goal or self.zoom) * (1.06 if delta > 0 else 1 / 1.06)))
            return
        if self.mode != "live" or self.grab or self._blind():
            return
        if win32api.GetKeyState(wc.VK_SHIFT) < 0:
            return self.sideways(-delta, py)
        x, y = min(max(px / self.w, 0.05), 0.95), min(max(py / self.h, 0.2), 0.8)
        self.roll.turn(x, y, delta / 120 * (0.08 if not self.turn else 0.16), 0.011 if not self.turn else 0.024)

    def sideways(self, delta, py):
        """触控板左右滑、按着 Shift 滚：翻一页。一次滑动只翻一页，停一下再滑才翻下一页。"""
        if self.mode != "live" or self.grab or self._blind() or self.roll.held:
            return
        now, (total, last, turned) = time.time(), self.flicked
        if now - last > 0.15:
            total, turned = 0.0, 0.0
        if turned and (now - turned < 0.5 or abs(delta) < 120):  # 还是刚才那一下的余力
            self.flicked = 0.0, now, turned
            return
        total += delta
        if abs(total) >= 60:
            self._stroke(*((0.8, 0.22) if total > 0 else (0.22, 0.8)), min(max(py / self.h, 0.15), 0.85))
            total, turned = 0.0, now
        self.flicked = total, now, turned

    def _stroke(self, x0, x1, y):
        """手指横着快快地滑一下。"""
        self.roll.stop()
        for i in range(10):
            self.hands.touch("down", *self._to_phone((x0 + (x1 - x0) * i / 9) * self.w, y * self.h))
            self.hands.wait(0.012)
        self.hands.touch("up", *self._to_phone(x1 * self.w, y * self.h))

    def _local(self, lparam):
        x, y = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value
        return x - self.side, y - self.top

    def _message(self, hwnd, message, wparam, lparam):
        try:
            if message == wc.WM_TIMER:
                self.tick()
                return 0
            if message == WM_FRAME:
                self.pending = False  # 先放开再画：画的时候又来了一张，也不会漏掉
                if self.mode == "live" and not self.going and not self.tucked and not self.move and not self.sizing and not self.veiling and not win32gui.IsIconic(hwnd) and not self._quick():
                    self.paint()
                return 0
            if message == WM_GLASS:
                self.told = False
                if self.frame > 0 and not self.going and not self.tucked and not self._reframe():
                    self.framed = True
                return 0
            if message == WM_PRIVATE:
                if bool(wparam) != self.private:
                    self.act("private")
                return 0
            if message == WM_PIN:
                if bool(wparam) != self.pinned:
                    self.act("pin")
                return 0
            if message == WM_STEP:
                self.beat.due = False
                if self.going:
                    self._go_step()
                elif self.sizing:
                    self._size_step()
                elif self.spin:
                    self._spin_step()
                elif self.veiling:
                    self._veil_step()
                return 0
            if self.leaving and (wc.WM_KEYDOWN <= message <= wc.WM_SYSKEYUP or wc.WM_LBUTTONDOWN <= message <= 0x020E):
                return 0  # 正在收起，不再听鼠标和键盘
            if message in (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONDBLCLK):
                user32.SetForegroundWindow(hwnd)
                self.mouse_down()
                return 0
            if message == wc.WM_MOUSEMOVE:
                if self.grab:
                    self.mouse_move(*self._local(lparam))
                return 0
            if message == wc.WM_CAPTURECHANGED and self.grab:
                self._release_all()
                self.grab, self.button, self.dirty = None, None, True
                return 0
            if message == wc.WM_LBUTTONUP:
                if self.grab:
                    self.mouse_up(*self._local(lparam))
                return 0
            if message == wc.WM_RBUTTONUP:
                self.act("home")
                return 0
            if message == 0x020E:  # 左右滚
                self.sideways(ctypes.c_short((wparam >> 16) & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value - self.y)
                return 0
            if message == 0x020C:  # 鼠标侧面的键：后退
                if (wparam >> 16) & 0xFFFF == 1:
                    self.act("back")
                return 1
            if message == wc.WM_MOUSEWHEEL:
                x, y = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value  # 屏幕上的位置
                self.scroll(ctypes.c_short((wparam >> 16) & 0xFFFF).value, x - self.x, y - self.y)
                return 0
            if message == wc.WM_SETCURSOR and self.hwnd:
                where = self._under_mouse()[0]
                shape = {"corner:00": wc.IDC_SIZENWSE, "corner:11": wc.IDC_SIZENWSE, "corner:01": wc.IDC_SIZENESW, "corner:10": wc.IDC_SIZENESW}.get(where, wc.IDC_ARROW)
                win32gui.SetCursor(win32gui.LoadCursor(0, shape))
                return 1
            if message in (wc.WM_KEYDOWN, wc.WM_SYSKEYDOWN, wc.WM_KEYUP, wc.WM_SYSKEYUP) and not (message in (wc.WM_SYSKEYDOWN, wc.WM_SYSKEYUP) and wparam in (wc.VK_F4, wc.VK_TAB)):
                self.key(wparam, lparam, message in (wc.WM_KEYDOWN, wc.WM_SYSKEYDOWN))
                return 0
            if message in (wc.WM_SETFOCUS, wc.WM_KILLFOCUS) and self.hwnd:
                self.focus, self.dirty = message == wc.WM_SETFOCUS, True
                if not self.focus:
                    self._release_all()
                    if self.typing:  # 去用别的窗口了：键盘拔掉，手机上的屏幕键盘回来
                        self.typing = False
                        log("another window is used: keyboard away")
                        self.hands.add("key", "/key", {"keyboard": "off"})
            if message == wc.WM_SIZE and self.hwnd:
                win32gui.ShowWindow(self.shade, wc.SW_HIDE if wparam == wc.SIZE_MINIMIZED else wc.SW_SHOWNOACTIVATE)
                self.shade_key, self.dirty = None, True
                if self.tucked and wparam != wc.SIZE_MINIMIZED:
                    self._untuck()
            if message == 0x0047 and self.hwnd and hasattr(self, "ground"):  # 前后顺序变了：影子跟着
                self._stack()
            if message == wc.WM_DISPLAYCHANGE and self.hwnd and hasattr(self, "glass") and not self.grab:
                self._place_first()  # 开机时外接屏幕亮得晚，或者拔插了屏幕：回到原来的位置
            if message == wc.WM_CLOSE:
                self.act("close")
                return 0
            if message == 0x0016 and wparam:  # 电脑要关机了
                self.link._stop_server()
            if message == wc.WM_DESTROY:
                self.mirror.stop()
                self.link._stop_server()
                win32gui.PostQuitMessage(0)
                return 0
        except Exception as exc:
            where = traceback.extract_tb(exc.__traceback__)[-1]
            log(f"window: {type(exc).__name__} at {Path(where.filename).name}:{where.lineno}")
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)


def main():
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    ctypes.windll.kernel32.SetProcessShutdownParameters(0x3FF, 0)  # 关机时最先轮到我们，趁画面程序还在，跟手机说再见
    main.mutex = win32event.CreateMutex(None, False, CLASS + "-one")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:  # 已经开着：叫到前面来
        hwnd = win32gui.FindWindow(CLASS, None)
        if hwnd:
            win32gui.ShowWindow(hwnd, wc.SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
        return
    ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x8000)  # 电脑忙的时候，画面和点击也不卡
    Window()
    win32gui.PumpMessages()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        last = traceback.extract_tb(exc.__traceback__)[-1]
        log(f"start: {type(exc).__name__}: {exc} at {Path(last.filename).name}:{last.lineno}")
        raise
