"""接收 iPhone 的「屏幕镜像」，把画面数据原样交给手机窗口。

手机的相机开着的时候，平常的那路画面苹果会关掉，屏幕镜像不会。真正收画面的是开源的 AirPlayServer
（github.com/xenos1337/AirPlayServer）里的 airplay2dll.dll；它自己的界面没有用。

单独一个程序：万一它出错，手机窗口不受影响。只放行 allowed.json 里记着的那台手机；还没有记过时，记下第一台来连的 iPhone。
输出：4 字节长度 + 1 字节种类 + 内容。V 一帧画面 (H.264)，S 一行字。输入关掉就结束。
镜像的时候，手机的声音会送到电脑来，由 Speaker 放出来。
"""
import ctypes as c
import json
import os
import queue
import struct
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = Path(os.environ.get("AIRPLAY_APP", HERE / "airplay" / "app"))
KNOWN = Path(os.environ.get("AIRPLAY_KNOWN", APP.parent / "allowed.json"))
NAME = "Phone Window"
SIZE = "1920x1080"  # 竖着是 498x1080。再大 (1080x1920、1440x1440、2560x1440、4K 都试过) 手机改用 H.265，这里收不了，没有画面
PHONE = "iPhone"  # 型号要以它开头；只想认一种就写全，例如 "iPhone16,2"。换了手机就删掉 allowed.json
P, S, D, F, I = c.c_void_p, c.c_char_p, c.c_double, c.c_float, c.c_int

out, waiting = queue.Queue(), [0]


def write():
    pipe = sys.stdout.buffer
    while True:
        kind, data = out.get()
        try:
            pipe.write(struct.pack(">I", len(data) + 1) + kind + data)
            pipe.flush()
        except OSError:
            os._exit(0)  # 窗口没了
        waiting[0] -= len(data)


def send(kind, data):
    if kind == b"V" and waiting[0] > 60_000_000:
        os._exit(3)  # 窗口很久没有来取，不要把内存占满
    waiting[0] += len(data)
    out.put((kind, data))


def say(*words):
    send(b"S", " ".join(str(w) for w in words).encode("utf-8", "replace"))


class Head(c.Structure):
    _fields_ = [("data", P), ("size", c.c_uint), ("used", c.c_uint), ("user", c.c_size_t), ("flags", c.c_uint), ("loops", c.c_uint), ("next", P), ("own", c.c_size_t)]


class Speaker(threading.Thread):
    """用 Windows 自带的 waveOut 放手机的声音。先攒一点点再开始，免得断断续续；攒得太多就丢掉，免得越来越慢。"""

    START, MOST = 0.10, 0.40  # 秒

    def __init__(self):
        super().__init__(daemon=True)
        self.jobs, self.gain, self.kind = queue.Queue(), 1.0, None
        self.came = self.lost = self.gaps = 0  # 这次收到多少块声音，丢掉多少，断过几次
        self.out, self.heads, self.playing = P(), [], False
        self.lib = c.WinDLL("winmm") if sys.platform == "win32" else None
        self.lib.waveOutWrite.argtypes = self.lib.waveOutPrepareHeader.argtypes = self.lib.waveOutUnprepareHeader.argtypes = [P, P, c.c_uint]
        for name in ("Pause", "Restart", "Reset", "Close"):
            getattr(self.lib, "waveOut" + name).argtypes = [P]
        self.lib.waveOutSetVolume.argtypes = [P, c.c_uint]

    def volume(self, db):
        """手机的音量键：0 最大，-30 最小，-144 静音。最大也只放到六成，不会突然很响。"""
        self.gain = 0.0 if db <= -30 else 0.6 * 10 ** (db / 40)
        self.jobs.put(("volume", None))

    def _open(self, kind):
        self._close()
        rate, channels, bits = self.kind = kind
        step = channels * bits // 8
        form = struct.pack("<HHIIHHH", 1, channels, rate, rate * step, step, bits, 0)
        out = P()
        if self.lib.waveOutOpen(c.byref(out), c.c_uint(0xFFFFFFFF), form, None, None, 0):
            return say("trouble sound")
        self.out, self.second, self.playing = out, rate * step, False
        self.lib.waveOutPause(out)
        self._loud()

    def _loud(self):
        v = round(self.gain * 65535)
        if self.out:
            self.lib.waveOutSetVolume(self.out, v << 16 | v)

    def _tidy(self):
        while self.heads and self.heads[0][0].flags & 1:  # 放完了
            head, _ = self.heads.pop(0)
            self.lib.waveOutUnprepareHeader(self.out, c.byref(head), c.sizeof(head))
        return sum(h.size for h, _ in self.heads) / self.second

    def _quiet(self):
        if self.out:
            self.lib.waveOutReset(self.out)
            self._tidy()
            self.lib.waveOutPause(self.out)
            self.playing = False

    def _close(self):
        if self.out:
            self._quiet()
            self.lib.waveOutClose(self.out)
            self.out, self.heads = P(), []
            say("sound %d pieces at %d Hz, %d left out, %d gaps" % (self.came, self.kind[0], self.lost, self.gaps))
            self.came = self.lost = self.gaps = 0

    def run(self):
        while True:
            what, data = self.jobs.get()
            try:
                if what == "volume":
                    self._loud()
                elif what == "quiet":
                    self._quiet()
                elif what == "close":
                    self._close()
                else:
                    self._play(what, data)
            except Exception as exc:  # 没有声音也不能影响画面
                say("trouble sound", type(exc).__name__)

    def _play(self, kind, data):
        if kind != self.kind or not self.out:
            self._open(kind)
        if not self.out:
            return
        left = self._tidy()
        self.came += 1
        if left > self.MOST:
            self.lost += 1
            return
        if self.playing and not left:  # 断了：重新攒
            self.lib.waveOutPause(self.out)
            self.playing = False
            self.gaps += 1
        words = c.create_string_buffer(data, len(data))
        head = Head(c.addressof(words), len(data))
        self.lib.waveOutPrepareHeader(self.out, c.byref(head), c.sizeof(head))
        self.lib.waveOutWrite(self.out, c.byref(head), c.sizeof(head))
        self.heads.append((head, words))
        if not self.playing and left + len(data) / self.second >= self.START:
            self.lib.waveOutRestart(self.out)
            self.playing = True


speaker = Speaker()


class Unit(c.Structure):
    _fields_ = [("pts", c.c_ulonglong), ("dts", c.c_ulonglong), ("duration", c.c_uint), ("key", I), ("size", c.c_uint), ("data", P)]


class Sound(c.Structure):
    _fields_ = [("pts", c.c_ulonglong), ("rate", c.c_uint), ("channels", c.c_ushort), ("bits", c.c_ushort), ("size", c.c_uint), ("data", P)]


def text(s):
    return (s or b"").decode("utf-8", "replace")


def allow(this, name, device, model, system, version, build, source, mark):
    """有设备要连上来。只有记着的那台手机可以。"""
    try:
        known = json.loads(KNOWN.read_text(encoding="utf-8")) if KNOWN.exists() else {}
        device, model = text(device), text(model)
        if not known and model.startswith(PHONE) and device:
            known = {"device": device, "model": model}
            KNOWN.write_text(json.dumps(known), encoding="utf-8")
            say("learned", model)
        good = bool(known) and known["device"] == device and known["model"] == model
        say("asked", model, "allowed" if good else "refused")
        return good
    except Exception as exc:
        say("trouble", type(exc).__name__)
        return False


def unit(this, data, *_):
    u = data.contents
    send(b"V", bytes([u.key]) + c.string_at(u.data, u.size))


def sound(this, data, *_):
    a = data.contents
    if a.size:
        speaker.jobs.put(((a.rate, a.channels, a.bits), c.string_at(a.data, a.size)))


def over(this, *_):
    speaker.jobs.put(("close", None))
    say("disconnected")


def volume(this, db, *_):
    speaker.volume(db)


NOTES = APP.parent / "debug.txt"  # 有这个文件，就把细节记在里面；查问题时才用


def log(this, level, words):
    if level <= 4:
        say("log", level, text(words)[:300])
    if NOTES.exists():
        with NOTES.open("a", encoding="utf-8") as f:
            f.write("%s.%03d %d %s\n" % (time.strftime("%H:%M:%S"), time.time() % 1 * 1000, level, text(words).rstrip()[:1500]))


# 和 Airplay2Head.h 里 IAirServerCallback 的顺序完全一样
CALLS = [
    (None, (S, S), lambda this, *a: say("connected")),
    (None, (S, S), over),
    (None, (c.POINTER(Sound), S, S), sound),
    (None, (c.POINTER(Unit), S, S), unit),
    (None, (P, S, S), lambda this, *a: None),
    (None, (F, F, F, F, S, S), lambda this, a, b, w, h, *_: say("size %g %g %g %g" % (a, b, w, h))),
    (None, (c.c_bool, S, S), lambda this, on, *_: say("paused", int(on))),
    (None, (F, S, S), volume),
    (c.c_bool, (S,) * 8, allow),
    (c.c_bool, (S, S), lambda this, *a: False),
    (None, (I, S), log),
    (None, (S, S, S), lambda this, *a: None),
    (None, (P, I), lambda this, *a: None),
    (None, (c.c_bool,), lambda this, *a: None),
    (None, (S, S), lambda this, *a: speaker.jobs.put(("quiet", None))),
    (None, (I,), lambda this, e: say("event", e)),
    (c.c_bool, (S, D), lambda this, *a: False),
    (None, (), lambda this: None),
    (None, (D,), lambda this, *a: None),
    (None, (D,), lambda this, *a: None),
    (None, (D,), lambda this, *a: None),
    (None, (P,), lambda this, *a: None),
]


def main():
    threading.Thread(target=write, daemon=True).start()
    speaker.start()
    os.add_dll_directory(str(APP))
    dll = c.CDLL(str(APP / "airplay2dll.dll"))
    calls = [c.CFUNCTYPE(back, P, *takes)(do) for back, takes, do in CALLS]
    table = (P * len(calls))(*[c.cast(f, P) for f in calls])
    this = (P * 1)(c.addressof(table))
    dll.fgServerStartWithDisplay.restype = P
    dll.fgServerStartWithDisplay.argtypes = [S, c.c_uint, c.c_uint, P, S, c.c_uint, c.c_uint, I]
    dll.fgServerStop.argtypes = dll.fgServerDisconnect.argtypes = dll.fgServerGetHealth.argtypes = [P]
    trial = APP.parent / "size.txt"  # 试别的大小时用
    size = trial.read_text().strip() if trial.exists() else SIZE
    wide, high = (int(v) for v in size.split("x"))
    began = time.time()
    server = dll.fgServerStartWithDisplay(NAME.encode(), 0, 0, c.addressof(this), None, wide, high, 0)
    if not server:
        say("trouble start", dll.fgServerLastStartError())
        time.sleep(0.3)
        return 1
    say("listening %.1f" % (time.time() - began))
    for line in sys.stdin:
        if line.strip() == "hang up":
            dll.fgServerDisconnect(server)
        elif line.strip() == "health":
            say("health", dll.fgServerGetHealth(server))
    threading.Timer(4, os._exit, (0,)).start()  # 不管停得顺不顺利，都要结束
    dll.fgServerStop(server)
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
