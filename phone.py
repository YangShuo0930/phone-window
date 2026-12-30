"""Look at the iPhone and operate it from the command line. Made for Claude Code (see skill/), works for people too.

  phone.cmd open                     open the phone window and wait until the phone is there
  phone.cmd status                   connected? locked? camera in use? battery
  phone.cmd look                     save the phone's picture (look.png) and print where it is
  phone.cmd tap X Y                  X and Y from 0 to 1: 0 0 is the top left corner, 1 1 the bottom right
  phone.cmd hold X Y [SECONDS]       long press
  phone.cmd swipe X0 Y0 X1 Y1 [SECONDS]
  phone.cmd scroll down|up|left|right
  phone.cmd home | recents | back
  phone.cmd type "text"              letters, numbers and signs of a US keyboard; goes where the cursor is
  phone.cmd key enter|delete|tab|escape|space|up|down|left|right [TIMES]
  phone.cmd keyboard off             take the computer's keyboard away, the phone's own one comes back
  phone.cmd clipboard "text"         put any text on the phone's clipboard (the person pastes it)

After a tap, swipe or key it waits until the picture is still and saves a new look.png (--no-look: it does not).
--grid draws lines every tenth, which helps to find a position.

It works only while the phone window is open and the phone is unlocked. It cannot unlock the phone, and it stops
while the camera is in use. Close the window and nothing can touch the phone any more.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import phone_link

HERE = Path(__file__).resolve().parent
SCREEN_LOG = HERE / "phone_screen.log"
PICTURE = HERE / "look.png"
WIDTH = 645  # half the phone's own width: small letters stay readable, the file stays small

SHIFT = 0xE1
KEYS = {"enter": 0x28, "escape": 0x29, "delete": 0x2A, "tab": 0x2B, "space": 0x2C, "right": 0x4F, "left": 0x50, "down": 0x51, "up": 0x52}
SIGNS = {ch: (0x04 + i, False) for i, ch in enumerate("abcdefghijklmnopqrstuvwxyz")}
SIGNS |= {ch.upper(): (code, True) for ch, (code, _) in list(SIGNS.items())}
SIGNS |= {ch: (0x1E + i, False) for i, ch in enumerate("1234567890")} | {ch: (0x1E + i, True) for i, ch in enumerate("!@#$%^&*()")}
SIGNS |= {" ": (0x2C, False)}
for _code, _pair in ((0x2D, "-_"), (0x2E, "=+"), (0x2F, "[{"), (0x30, "]}"), (0x31, "\\|"), (0x33, ";:"), (0x34, "'\""), (0x35, "`~"), (0x36, ",<"), (0x37, ".>"), (0x38, "/?")):
    SIGNS[_pair[0]], SIGNS[_pair[1]] = (_code, False), (_code, True)


class Stop(Exception):
    """Something the person has to know or do. Printed as it is."""


# ----- talking to the screen program -----


def post(path, payload):
    try:
        with phone_link.open_page(phone_link.HOST + path, payload) as answer:
            answer.read()
    except OSError as exc:
        raise Stop("The phone window is not open or not connected (%s). Open it: phone.cmd open" % type(exc).__name__) from None


def ask(question, answer, seconds=3.0):
    """The screen program answers in its log. Returns the words after `answer`, or None."""
    try:
        size = SCREEN_LOG.stat().st_size
    except OSError:
        size = 0
    post("/key", {"ask": question})
    end = time.time() + seconds
    while time.time() < end:
        try:
            with SCREEN_LOG.open("rb") as f:
                f.seek(size)
                for line in f.read().split(b"\n")[:-1]:
                    line = line.decode("utf-8", "replace").strip()
                    if line.startswith(answer):
                        return line[len(answer):].strip()
        except OSError:
            pass
        time.sleep(0.02)
    return None


def camera():
    """Is an app on the phone using the camera? From the last word the log has about it."""
    try:
        with SCREEN_LOG.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 60_000))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return False
    return text.rfind("phone uses its camera") > max(text.rfind("video back in"), text.rfind("picture started after"))


def ready():
    """Only go on when the phone clearly says it is unlocked."""
    locked = ask("lock", "phone locked:")
    if locked == "True":
        raise Stop("The phone is locked. Ask the person to unlock it (in the phone window or on the phone). Never ask for the passcode.")
    if locked != "False":
        raise Stop("The phone does not say whether it is unlocked. Nothing was done. Try again in a moment.")
    if camera():
        raise Stop("An app on the phone is using the camera. Nothing was done. Wait until the person is finished.")


# ----- the picture -----


class Eyes:
    def __init__(self):
        from phone_video import LiveView

        self.live = LiveView()

    def newest(self, seconds=8.0):
        end = time.time() + seconds
        while time.time() < end:
            im = self.live.image()
            if im is not None:
                return im
            time.sleep(0.02)
        raise Stop("No picture from the phone. It may be locked, or the connection is just coming back. Try again in a moment.")

    def still(self, longest=4.0, calm=0.45):
        """Wait until the picture has not changed for a moment. A video or an animation never gets still: then after `longest`."""
        from PIL import ImageChops

        small = lambda: self.newest().convert("L").resize((65, 140))
        end, last, since = time.time() + longest, small(), time.time()
        while time.time() < end and time.time() - since < calm:
            time.sleep(0.06)
            now = small()
            if ImageChops.difference(now, last).getextrema()[1] > 14:
                last, since = now, time.time()

    def save(self, where, grid=False):
        im = self.newest()
        im = im.resize((WIDTH, round(im.height * WIDTH / im.width)))
        if grid:
            draw_grid(im)
        im.save(where)
        return im.size


def draw_grid(im):
    from PIL import ImageDraw

    d, (w, h) = ImageDraw.Draw(im, "RGBA"), im.size
    for i in range(1, 10):
        x, y = w * i / 10, h * i / 10
        d.line((x, 0, x, h), fill=(255, 0, 80, 130))
        d.line((0, y, w, y), fill=(255, 0, 80, 130))
        for spot in ((x + 2, 2), (2, y + 2)):
            d.rectangle((*spot, spot[0] + 20, spot[1] + 13), fill=(255, 255, 255, 220))
            d.text((spot[0] + 2, spot[1] + 1), ".%d" % i, fill=(200, 0, 60, 255))


# ----- doing something -----


def part(value):
    n = float(value)
    if not 0 <= n <= 1:
        raise argparse.ArgumentTypeError("positions go from 0 to 1, not " + value)
    return n


def finger(kind, x, y):
    post("/touch", {"type": kind, "x": round(x * 65535), "y": round(y * 65535)})


def hold(x, y, seconds):
    """A finger that rests: the phone wants to hear from it all the time."""
    end = time.time() + seconds
    finger("contact", x, y)
    while time.time() < end:
        time.sleep(0.03)
        finger("contact", x, y)
    finger("release", x, y)


def swipe(x0, y0, x1, y1, seconds=0.3, rest=0.0):
    n = max(6, round(seconds / 0.016))
    try:
        for i in range(n + 1):
            finger("contact", x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)
            time.sleep(seconds / n)
        for i in range(round(rest / 0.03)):  # resting at the end: no run-on
            finger("contact", x1, y1 + 0.0008 * (i % 2))
            time.sleep(0.03)
    finally:
        finger("release", x1, y1)


def press(code, shift=False):
    post("/key", {"usages": [SHIFT, code] if shift else [code], "typing": True})
    time.sleep(0.05)
    post("/key", {"usages": []})
    time.sleep(0.04)


def write(text):
    strange = sorted({ch for ch in text if ch not in SIGNS})
    if strange:
        raise Stop("These signs are not on the keyboard: %s. Nothing was typed. Use: phone.cmd clipboard \"...\", and let the person paste it." % " ".join(strange))
    post("/key", {"keyboard": "on"})
    time.sleep(1.1)  # the phone needs a moment to notice the keyboard
    for ch in text:
        press(*SIGNS[ch])


def act(a):
    if a.do == "tap":
        finger("tap", a.x, a.y)
    elif a.do == "hold":
        hold(a.x, a.y, a.seconds)
    elif a.do == "swipe":
        swipe(a.x0, a.y0, a.x1, a.y1, a.seconds, 0.25)
    elif a.do == "scroll":
        swipe(*{"down": (0.5, 0.72, 0.5, 0.32), "up": (0.5, 0.32, 0.5, 0.72), "left": (0.2, 0.5, 0.8, 0.5), "right": (0.8, 0.5, 0.2, 0.5)}[a.way], 0.3, 0.25)
    elif a.do == "home":
        post("/button", {"name": "home", "state": "press"})
    elif a.do == "recents":
        swipe(0.5, 0.995, 0.5, 0.55, 0.35, 0.6)
    elif a.do == "back":  # from the left edge
        swipe(0.002, 0.5, 0.7, 0.5, 0.25)
    elif a.do == "type":
        write(a.text)
    elif a.do == "key":
        for _ in range(a.times):
            press(KEYS[a.name])
    elif a.do == "keyboard":
        post("/key", {"keyboard": a.state})
        time.sleep(1.2)
    elif a.do == "clipboard":
        post("/clipboard", {"text": a.text})


def running():
    try:
        with phone_link.open_page(phone_link.HOST + "/codec", timeout=2) as answer:
            return bool(json.loads(answer.read()))
    except (OSError, ValueError):
        return False


def status():
    if not running():
        return {"connected": False}
    battery = (ask("battery", "phone battery:") or "").split()
    locked = ask("lock", "phone locked:")
    return {
        "connected": True,
        "locked": {"True": True, "False": False}.get(locked),
        "camera_in_use": camera(),
        "battery": int(battery[0]) if battery and battery[0].isdigit() else None,
        "charging": battery[1] == "True" if len(battery) > 1 else None,
    }


def open_window(seconds=40):
    if not running():
        subprocess.Popen([str(Path(sys.executable).with_name("pythonw.exe")), "-W", "ignore", str(HERE / "phone_window.py")], cwd=HERE, close_fds=True)
        end = time.time() + seconds
        while not running():
            if time.time() > end:
                raise Stop("The window is open, but the phone is not there yet. Is it unlocked, and on the cable or on the same Wi-Fi?")
            time.sleep(0.5)
    return status()


def options():
    p = argparse.ArgumentParser(prog="phone.cmd", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="do", required=True, metavar="WHAT")
    look = argparse.ArgumentParser(add_help=False)
    look.add_argument("--grid", action="store_true")
    look.add_argument("--no-look", action="store_true")
    look.add_argument("--out", default=str(PICTURE))

    def add(name, *arguments):
        q = s.add_parser(name, parents=[look])
        for flags, more in arguments:
            q.add_argument(flags, **more)

    spot = lambda name: (name, {"type": part})
    for name in ("open", "status", "look", "home", "recents", "back"):
        add(name)
    add("tap", spot("x"), spot("y"))
    add("hold", spot("x"), spot("y"), ("seconds", {"type": float, "nargs": "?", "default": 0.8}))
    add("swipe", spot("x0"), spot("y0"), spot("x1"), spot("y1"), ("seconds", {"type": float, "nargs": "?", "default": 0.3}))
    add("scroll", ("way", {"choices": ["down", "up", "left", "right"]}))
    add("type", ("text", {}))
    add("key", ("name", {"choices": list(KEYS)}), ("times", {"type": int, "nargs": "?", "default": 1}))
    add("keyboard", ("state", {"choices": ["on", "off"]}))
    add("clipboard", ("text", {}))
    return p


def main(words=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = options().parse_args(words)
    try:
        if a.do == "open":
            print(json.dumps(open_window()))
            return 0
        if a.do == "status":
            print(json.dumps(status()))
            return 0
        ready()
        eyes = None if a.no_look and a.do != "look" else Eyes()
        if a.do != "look":
            if eyes:
                eyes.newest()  # so that the first new picture is not missed
            act(a)
            print("done:", a.do)
        if eyes:
            if a.do != "look":
                time.sleep(0.25)
            eyes.still()
            print("picture: %s (%d x %d)" % (Path(a.out).resolve(), *eyes.save(a.out, a.grid)))
        return 0
    except Stop as stop:
        print("STOP:", stop)
        return 2


if __name__ == "__main__":
    sys.exit(main())
