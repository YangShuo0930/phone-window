"""解锁：你在窗口里输的密码，由这里按到手机上。只给 phone_window.py 用。

- 密码只在解锁的那几秒里用到，不保存，不写进任何文件或日志。
- 密码只发给这台电脑上的画面程序（127.0.0.1），再经过加密的连接到手机。
- 每次只试一次。每按一位都先看小圆圈有没有多填一个，不对就马上停，不会连着乱试。

先试"键盘输入"。手机不认的话，改用"点数字的位置"。数字键盘在画面里看不到，所以第一次要先找位置：
一次只点一个数字，看圆圈有没有填上，然后马上删掉，所以不会算作输错密码。
"""

import json
import socket
import time
from pathlib import Path

from phone_link import HOST, open_page

HERE = Path(__file__).resolve().parent
SPOTS = HERE / "unlock_spots.json"  # 只有数字键的位置，没有密码

# 量自 iPhone 15 Pro Max 的输密码画面，都是占屏幕宽、高的比例
DOT_Y, DOT_STEP, DOT_RADIUS = 0.2433, 0.0863, 0.0145
DELETE = (0.7598, 0.9203)  # 输了数字以后，右下角的 Cancel 会变成 Delete
KEY_USAGE = {str(d): 0x1D + d for d in range(1, 10)} | {"0": 0x27}
BACKSPACE = 0x2A


class Stop(Exception):
    pass


class WrongCode(Stop):
    pass


class RealPhone:
    def __init__(self):
        from phone_video import LiveView

        self.live = LiveView()

    def image(self):
        """比现在更新的一张画面；连接断了就停。"""
        start = time.time()
        while time.time() - start < 6:
            im = self.live.image(newer_than=start)
            if im is not None:
                return im.convert("L")
            time.sleep(0.02)
        raise Stop("看不到手机画面，连接可能断了")

    def post(self, path, payload):
        try:
            open_page(HOST + path, payload).read()
        except OSError:
            raise Stop("按键没有发出去，连接可能断了") from None  # from None：错误信息里不带按了什么

    def sleep(self, seconds):
        time.sleep(seconds)


# ----- 看画面 -----


def dots(im, n):
    """填上的圆圈个数；画面上没有 n 个圆圈（不在输密码的画面）时返回 None。"""
    if n == 4 and dots(im, 6) is not None:  # 6 个圆圈中间的 4 个和 4 位密码的位置一样
        return None
    w, h = im.size
    r = DOT_RADIUS * w
    filled = []
    for i in range(n):
        cx, cy = (0.5 + (i - (n - 1) / 2) * DOT_STEP) * w, DOT_Y * h

        def light(radius, angles=((1, 0), (0, 1), (-1, 0), (0, -1), (0.7, 0.7), (-0.7, 0.7), (0.7, -0.7), (-0.7, -0.7))):
            # 每个方向取附近最亮的点，圆圈的线很细，差一两个像素也能看到
            total = 0
            for ax, ay in angles:
                total += max(im.getpixel((int(cx + ax * (radius + k)), int(cy + ay * (radius + k)))) for k in (-4, -2, 0, 2, 4))
            return total / len(angles)

        if light(r) < 150 or light(r * 2.2) > light(r) - 50:  # 没有圆圈，或者周围一样亮（不是圆圈）
            return None
        filled.append(im.getpixel((int(cx), int(cy))) > 170)
    count = sum(filled)
    return count if filled == [True] * count + [False] * (n - count) else None


def wait_dots(phone, n, wanted, seconds):
    """等圆圈变成 wanted 个；返回最后看到的个数。"""
    seen = None
    for _ in range(max(1, int(seconds / 0.05))):
        seen = dots(phone.image(), n)
        if seen == wanted:
            return seen
        phone.sleep(0.05)
    return seen


# ----- 按 -----


def tap(phone, point):
    if point[1] > 0.89 and point[0] < 0.5:
        raise Stop("这个位置靠近紧急呼叫，不点")
    phone.post("/touch", {"type": "tap", "x": int(point[0] * 65535), "y": int(point[1] * 65535)})


def press(phone, usage):
    phone.post("/key", {"usages": [usage]})
    phone.sleep(0.06)
    phone.post("/key", {"usages": []})


def clear(phone, n):
    """删掉已经输的几位，免得留在手机上。"""
    for _ in range(n):
        count = dots(phone.image(), n)
        if not count:
            return
        tap(phone, DELETE)
        if wait_dots(phone, n, count - 1, 1.5) != count - 1:
            return


def swipe_up(phone):
    for i in range(9):  # 从最下面往上滑
        phone.post("/touch", {"type": "contact", "x": 32767, "y": int((0.985 - 0.06 * i) * 65535)})
        phone.sleep(0.025)
    phone.post("/touch", {"type": "release", "x": 32767, "y": int(0.505 * 65535)})


def open_passcode(phone, n):
    """点亮屏幕（黑屏时），再打开输密码的画面。"""
    trouble = None
    for step, wait in (("look", 0.3), ("home", 1.2), ("swipe", 1.5), ("home", 1.2), ("swipe", 2.5)):
        if step == "home":
            phone.post("/button", {"name": "home", "state": "press"})
        elif step == "swipe":
            swipe_up(phone)
        try:
            trouble = None
            if wait_dots(phone, n, 0, wait) is not None:
                return True
        except Stop as stop:  # 黑屏时可能没有画面：先点亮再看
            trouble = stop
    if trouble:
        raise trouble
    return False


# ----- 找数字键的位置（只在键盘输入不行时用，做一次） -----


def scan(phone, n, points):
    """依次点这些位置，返回每个位置有没有点到数字。点到了马上删掉，手机上最多只有 1 位。"""
    hits = []
    for point in points:
        if dots(phone.image(), n) != 0:
            raise Stop("找位置时画面变了，已停下")
        tap(phone, point)
        hit = wait_dots(phone, n, 1, 0.7) == 1
        if hit:
            clear(phone, n)
        hits.append(hit)
    return hits


def middles(values, hits):
    """连续点到的一段算一个键，返回每个键的中点。"""
    keys, run = [], []
    for value, hit in list(zip(values, hits)) + [(None, False)]:
        if hit:
            run.append(value)
        elif run:
            keys.append((run[0] + run[-1]) / 2)
            run = []
    return keys


def even(values):
    gaps = [b - a for a, b in zip(values, values[1:])]
    return max(gaps) - min(gaps) < 0.25 * max(gaps)


def find_spots(phone, n):
    print("手机不认键盘输入，改用点位置。第一次要先找数字键，大约 1 分钟，别碰手机……")
    ys = [0.30 + 0.0125 * i for i in range(47)]
    rows = middles(ys, scan(phone, n, [(0.5, y) for y in ys]))  # 中间一列：2 5 8 0
    if len(rows) != 4 or not even(rows):
        raise Stop(f"数字键的位置没找准（找到 {len(rows)} 行，应该是 4 行），没有输入密码")
    xs = [0.08 + 0.025 * i for i in range(34)]
    cols = middles(xs, scan(phone, n, [(x, rows[1]) for x in xs]))  # 第二行：4 5 6
    if len(cols) != 3 or not even(cols):
        raise Stop(f"数字键的位置没找准（找到 {len(cols)} 列，应该是 3 列），没有输入密码")
    spots = {str(d): (cols[(d - 1) % 3], rows[(d - 1) // 3]) for d in range(1, 10)} | {"0": (cols[1], rows[3])}
    SPOTS.write_text(json.dumps(spots), encoding="utf-8")
    print("位置找好了，以后不用再找。")
    return spots


def load_spots():
    try:
        spots = json.loads(SPOTS.read_text(encoding="utf-8"))
        return {d: tuple(spots[d]) for d in "0123456789"}
    except (OSError, ValueError, KeyError):
        return None


# ----- 解锁 -----


def unlock(phone, code):
    n = len(code)
    if not open_passcode(phone, n):
        return "没看到输密码的画面。手机可能已经解锁了，看一眼右边的画面"
    if dots(phone.image(), n):
        clear(phone, n)
    if dots(phone.image(), n) != 0:
        raise Stop("输密码的画面不是空的，已停下")

    spots = None
    press(phone, KEY_USAGE[code[0]])  # 第一位先用键盘试
    if wait_dots(phone, n, 1, 2) != 1:
        if dots(phone.image(), n) != 0:
            raise Stop("画面变了，已停下。手机可能已经用面容解锁了")
        spots = load_spots() or find_spots(phone, n)
        if dots(phone.image(), n) != 0:
            raise Stop("画面变了，已停下")
        tap(phone, spots[code[0]])
        if wait_dots(phone, n, 1, 2) != 1:
            SPOTS.unlink(missing_ok=True)
            raise Stop("第 1 位没输进去，已停下。再运行一次会重新找位置")

    done = 1
    if not spots and n > 2:  # 键盘能用：中间几位连着按，最后一位之前再数一次，多了少了都不会按下去
        for digit in code[1:-1]:
            press(phone, KEY_USAGE[digit])
            phone.sleep(0.04)
        done = n - 1
        if wait_dots(phone, n, done, 1.5) != done:
            clear(phone, n)
            raise Stop("中间有一位没输进去，已停下，没有输完")
    for i in range(done, n):
        if dots(phone.image(), n) != i:  # 每一位之前都确认一次
            clear(phone, n)
            raise Stop(f"第 {i + 1} 位之前画面不对，已停下，没有输完")
        if spots:
            tap(phone, spots[code[i]])
        else:
            press(phone, KEY_USAGE[code[i]])
        if i < n - 1 and wait_dots(phone, n, i + 1, 2) != i + 1:
            clear(phone, n)
            raise Stop(f"第 {i + 1} 位没输进去，已停下，没有输完")

    gone = empty = 0
    unlocked = getattr(phone, "unlocked", None)  # 能直接问手机时，不用等画面
    for _ in range(80):
        if unlocked and unlocked():
            return "解锁好了"
        seen = dots(phone.image(), n)
        gone, empty = gone + 1 if seen is None else 0, empty + 1 if seen == 0 else 0
        if gone >= 14:  # 圆圈不见了 = 已经离开输密码的画面。密码不对时圆圈只晃一下，很快又回来
            return "解锁好了"
        if empty >= 24:
            break
        phone.sleep(0.05)
    raise WrongCode("手机还停在输密码的画面，密码可能不对。只试这一次，请检查后再运行")


def screen_running():
    try:
        address = HOST.rsplit("/", 1)[1].split(":")  # Windows 要 2 秒才说"这个门没开"，先短短地敲一下
        socket.create_connection((address[0], int(address[1])), 0.15).close()
        open_page(HOST + "/", timeout=2).read(1)
        return True
    except OSError:
        return False
