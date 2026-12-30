"""Checks phone.py against a pretend screen program. Touches no real phone.   python tests/test_phone.py"""

import base64
import contextlib
import http.server
import io
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import phone
import phone_link

room = Path(tempfile.mkdtemp())
phone_link.KEY_FILE = room / "access-key.txt"
phone.SCREEN_LOG = room / "screen.log"
phone.SCREEN_LOG.write_text("picture started after 1.0 s\n", encoding="utf-8")
got, state = [], {"locked": "False"}


class Pretend(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, code=200, body=b"ok"):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        word = base64.b64decode(self.headers.get("Authorization", "Basic ").split(" ")[1]).decode()
        return word.partition(":")[2] == phone_link.access_key()

    def do_GET(self):
        self.answer(200, b'{"codec": "x"}') if self.allowed() else self.answer(401)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.allowed():
            return self.answer(401)
        if "ask" in body:
            words = {"lock": "phone locked: " + state["locked"], "battery": "phone battery: 80 True"}[body["ask"]]
            with phone.SCREEN_LOG.open("a", encoding="utf-8") as f:
                f.write(words + "\n")
        else:
            got.append((self.path, body))
        self.answer()


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pretend)
threading.Thread(target=server.serve_forever, daemon=True).start()
phone_link.HOST = "http://127.0.0.1:%d" % server.server_port
phone.time.sleep = lambda s, real=phone.time.sleep: real(min(s, 0.002))
bad = 0


def run(*words):
    got.clear()
    said = io.StringIO()
    with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
        try:
            code = phone.main([*words])
        except SystemExit as exc:
            code = exc.code
    return code, said.getvalue()


def check(name, ok, more=""):
    global bad
    bad += not ok
    print("pass" if ok else "FAIL", "|", name, "" if ok else more)


key = phone_link.access_key()
check("the key is long, random and kept", len(key) > 30 and phone_link.access_key() == key)
code, said = run("status")
check("status", json.loads(said) == {"connected": True, "locked": False, "camera_in_use": False, "battery": 80, "charging": True}, said)
code, said = run("tap", "0.5", "0.25", "--no-look")
check("tap", code == 0 and got == [("/touch", {"type": "tap", "x": 32768, "y": 16384})], str(got))
code, said = run("tap", "1.5", "0.2", "--no-look")
check("a position outside the screen is refused", code == 2 and not got, said)
run("swipe", "0.5", "0.8", "0.5", "0.2", "--no-look")
check("swipe ends with the finger lifted", got[0][1]["type"] == "contact" and got[-1][1]["type"] == "release" and got[-1][1]["y"] == 13107, str(got[-1]))
run("type", "aB1!", "--no-look")
check("typing", [b["usages"] for _, b in got if b.get("usages")] == [[4], [0xE1, 5], [0x1E], [0xE1, 0x1E]], str(got))
check("every key is let go", got[-1][1] == {"usages": []})
code, said = run("type", "a你", "--no-look")
check("signs that are not on the keyboard: nothing is typed", code == 2 and not got and "你" in said, said)
code, said = run("key", "delete", "3", "--no-look")
check("a key three times", [b["usages"] for _, b in got if b.get("usages")] == [[0x2A]] * 3, str(got))
for locked in ("True", "None"):
    state["locked"] = locked
    for words in (("tap", ".5", ".5"), ("type", "1234"), ("home",), ("look",), ("clipboard", "x")):
        code, said = run(*words, "--no-look")
        check(f"locked: {locked}, {words[0]} does nothing", code == 2 and not got and "STOP" in said, said)
state["locked"] = "False"
with phone.SCREEN_LOG.open("a", encoding="utf-8") as f:
    f.write("phone uses its camera, video ended in 0.10 s\n")
code, said = run("tap", ".5", ".5", "--no-look")
check("camera in use: does nothing", code == 2 and not got and "camera" in said, said)
with phone.SCREEN_LOG.open("a", encoding="utf-8") as f:
    f.write("video back in 0.50 s\n")
check("camera free again", run("home", "--no-look")[0] == 0 and got == [("/button", {"name": "home", "state": "press"})])
print("all fine" if not bad else f"{bad} failed")
sys.exit(bool(bad))
