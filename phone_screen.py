# The usual screen program (pymobiledevice3 ... display serve-web) plus one thing it cannot do itself:
# a virtual mouse, so the phone shows a pointer where the computer's mouse is.
#
# iOS shows a pointer only while AssistiveTouch is on (Settings > Accessibility > Touch), and AssistiveTouch brings a
# grey floating button that stays on the phone when the connection breaks before it can be switched off. So POINTER is
# False: no pointer on the phone, AssistiveTouch goes on only while an app films (touches need it then), and every new
# connection first switches it off. If you use AssistiveTouch yourself, set KEEP_ASSISTIVE_TOUCH to True.
#
# POST /key {"pointer": [x, y]}   x and y from 0 to 1, on the upright screen. Everything else is unchanged.
# POST /key {"pointer": "off"}    the window is done: ends the video on the phone too; answers with "pointer put away".
# POST /key {"ask": "lock"}       is the phone locked? Answers in the log with "phone locked: True" (or False, None).
# POST /key {"ask": "battery"}    "phone battery: 48 False" (percent, charging).
# POST /key {"keyboard": "on"}    plug a hardware keyboard into the phone, "off" unplugs it.
#
# POST /key {"camera": "take"}    try to get the picture back now (iOS refuses while an app really films).
#
# While a computer watches the screen, iOS gives no app the camera or the microphone, and nothing switches that off.
# So the video steps aside while an app uses one of them, and comes back a second after it stops.
# The phone says so itself: two of its notifications follow the power of the cameras and arrive 0.2 s after a change.
# (Its log says the same and names the microphone too, but in tests the log often stopped arriving.
# So an app that uses only the microphone, like a voice message, is not noticed.)
#
# While a hardware keyboard is plugged in, the phone does not show its on-screen keyboard. So pressed
# keys go through the phone's own "CoreDevice keyboard" (512), which the phone does not count as a hardware keyboard,
# and the on-screen keyboard stays. The plugged one is for the passcode page and
# for typing with numbered suggestions. Forgotten ones are unplugged after a minute without a key.
#
# python phone_screen.py serve        finds the phone (cable, then its last Wi-Fi address, then a search) and starts
# python phone_screen.py serve wait   loads everything first and starts at a line on stdin, which saves about 2 s
#
# ONLY report 0x13 may be sent to the mouse. The phone goes by the report number, not by the description
# we register: 0x13 = AbsolutePointerReport, a position without any button. Number 2 means hardware keys
# (it pressed the lock key and the home key in a test), number 1 is the keyboard.
import asyncio
import json
import re
import socket
import struct
import sys
import time

import phone_link


class Quiet:
    """When a key press fails, the screen program prints which key it was. That may be a passcode digit: hide it."""

    def __init__(self, stream):
        self.stream, self.line = stream, ""

    def write(self, text):
        self.line += text
        *lines, self.line = self.line.split("\n")
        for line in lines:
            self.stream.write(re.sub(r"(body=|usages).*", "(hidden)", line) + "\n")
        self.stream.flush()
        return len(text)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


if __name__ == "__main__" and sys.argv[1:2] == ["serve"]:  # before anything else can keep the real ones
    for name in ("stdout", "stderr"):
        getattr(sys, name).reconfigure(encoding="utf-8", errors="replace")
        setattr(sys, name, Quiet(getattr(sys, name)))

from pymobiledevice3.__main__ import main
from pymobiledevice3.remote.core_device import screen_stream
from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.hid_service import UniversalHIDServiceService
from pymobiledevice3.remote.core_device.screen_stream import ScreenStreamServer
from pymobiledevice3.remote.xpc_message import XpcInt64Type, XpcUInt64Type
from pymobiledevice3.services.notification_proxy import RemoteNotificationProxyService
from pymobiledevice3.services.os_trace import OsActivityStreamFlag, OsTraceService

MOUSE = 0x100003001
POSITION_REPORT = 0x13
DESCRIPTION = bytes.fromhex(
    "05010902A1018501" "0901A10005091901290315002501950375018102950175058103"
    "05010930093116018026FF7F751095028106" "09381581257F750895018106C0" "C0"
)


async def attach_mouse(uhs):
    number, big = XpcInt64Type, XpcUInt64Type
    pairs = [{"DeviceUsage": number(u), "DeviceUsagePage": number(1)} for u in (2, 1)]
    details = {
        "Manufacturer": {"string": "pymobiledevice3"},
        "Product": {"string": "PC mouse"},
        "ProductID": {"int": number(0x0269)},
        "VendorID": {"int": number(0x05AC)},
        "PrimaryUsage": {"int": number(2)},
        "PrimaryUsagePage": {"int": number(1)},
        "DeviceUsagePairs": {"array": [{"dictionary": {k: {"int": v} for k, v in p.items()}} for p in pairs]},
        "Transport": {"string": "USB"},
        "ReportDescriptor": {"data": DESCRIPTION},
        "UniversalControlVirtualService": {"bool": True},
        "_ServiceID": {"uint": big(MOUSE)},
    }
    service = {
        "DeviceUsagePairs": pairs,
        "PrimaryUsage": big(2),
        "PrimaryUsagePage": big(1),
        "Product": "PC mouse",
        "ProductID": number(0x0269),
        "VendorID": number(0x05AC),
        "_CoreDevice_codablePropertyStorage": details,
        "_ServiceID": big(MOUSE),
    }
    answer = await uhs.service.send_receive_request({
        "featureIdentifier": "com.apple.coredevice.feature.remote.universalhidservice",
        "messageType": "Request",
        "payload": {"createService": {"_0": service}},
    })
    await asyncio.sleep(0.3)
    return int(answer.get("serviceID", MOUSE))


def position(x, y):
    x, y = (int(min(max(v, 0.0), 1.0) * 65536) for v in (x, y))
    stamp = (time.monotonic_ns() & ((1 << 48) - 1)).to_bytes(6, "little")
    return bytes([POSITION_REPORT]) + struct.pack("<ii", x, y) + b"\0\0" + stamp + b"\0\0"


def pointer_in(body):
    if b'"pointer"' not in body:
        return None
    spot = json.loads(body)["pointer"]
    return "off" if spot == "off" else (float(spot[0]), float(spot[1]))


OWN_KEYBOARD = 512  # always on the phone: "CoreDevice keyboard"
FORGOTTEN = 40  # seconds without a key
HAND_FORGOTTEN = 600  # the same while the phone tells when a hand touches it: that unplugs at once
ScreenStreamServer._plugged = ScreenStreamServer._own_for = ScreenStreamServer._watcher = None
ScreenStreamServer._key_at = ScreenStreamServer._poke_at = 0.0
ScreenStreamServer._plugging = ScreenStreamServer._hand = ScreenStreamServer._soon = None
own_touch = ScreenStreamServer._handle_touch


async def handle_touch(self, body):
    self._poke_at = time.monotonic()  # a touch from the computer, not from a hand
    return await own_touch(self, body)


ScreenStreamServer._handle_touch = handle_touch


async def watch_hand(self):
    """The phone's own log says when something touches the screen (not where). If it was not the computer, it was a hand:
    then the keyboard leaves, and the phone shows its on-screen keyboard again. Only runs while the keyboard is plugged in."""
    # with DEBUG there is always something to send: without it the phone keeps the lines back, up to 14 seconds
    flags = OsActivityStreamFlag.PAYLOAD | OsActivityStreamFlag.CALLSTACK | OsActivityStreamFlag.DEBUG
    lines = 0
    try:
        async with OsTraceService(self._rsd) as trace:
            found = (await asyncio.wait_for(trace.get_pid_list(), 5))["Payload"].items()
        pid = next(int(number) for number, about in found if about.get("ProcessName") == "backboardd")
        async with OsTraceService(self._rsd) as trace:
            async for entry in trace.syslog(pid=pid, stream_flags=flags):
                lines += 1
                if lines == 1:
                    print("the phone tells about touches", flush=True)
                if "presence: touching" in entry.message and time.monotonic() - max(self._poke_at, self._watching_since) > OWN_TOUCH:
                    print("a hand is on the phone", flush=True)
                    self._hid_queue.put_nowait(("/key", b'{"keyboard": "off"}'))
                    self._poke_at = time.monotonic()
    except Exception as exc:
        print("cannot see hands:", type(exc).__name__, flush=True)


OWN_TOUCH = 1.0  # seconds after a touch from the computer in which the phone may still talk about it


async def unplug(self):
    """The keyboard leaves the phone together with the connection that brought it."""
    self._plugging = self._plugging or asyncio.Lock()
    async with self._plugging:
        link, self._plugged = self._plugged, None
        hand, self._hand = self._hand, None
    if hand is not None:
        hand.cancel()
    if link is not None:
        try:
            await asyncio.wait_for(link[0].close(), 3)
        except Exception as exc:
            print("keyboard:", type(exc).__name__, flush=True)
        print("keyboard unplugged", flush=True)


async def plug(self):
    self._plugging = self._plugging or asyncio.Lock()
    async with self._plugging:  # a click may be plugging it in already
        if self._plugged is None:
            link = UniversalHIDServiceService(self._rsd)
            await asyncio.wait_for(link.connect(), 5)
            self._plugged = link, await asyncio.wait_for(link.create_keyboard_service(), 5)
            print("keyboard plugged in", flush=True)
            self._watching_since = time.monotonic()
            self._hand = asyncio.create_task(watch_hand(self))
    self._key_at = time.monotonic()


async def watch_keyboard(self):
    """Asks for "tidy" through the same queue as the keys, so nothing is unplugged in the middle of a key."""
    while self._plugged is not None:
        await asyncio.sleep(5)
        self._hid_queue.put_nowait(("/key", b'{"keyboard": "tidy"}'))


async def handle_keyboard(self, wanted):
    await self._ensure_hid()
    if wanted == "on":
        await plug(self)
        if self._watcher is None or self._watcher.done():
            self._watcher = asyncio.create_task(watch_keyboard(self))
    elif wanted == "soon":  # a click on the computer: plug it in on the side, the next touches do not wait for it
        if self._plugged is not None:
            self._key_at = time.monotonic()
        elif self._soon is None or self._soon.done():
            self._soon = asyncio.create_task(plug_soon(self))
    elif wanted == "off" or time.monotonic() - self._key_at > (HAND_FORGOTTEN if self._hand and not self._hand.done() else FORGOTTEN):
        if self._soon is not None and not self._soon.done():
            await self._soon
        await unplug(self)
    return 200, b"ok"


async def plug_soon(self):
    try:
        await handle_keyboard(self, "on")
    except Exception as exc:
        print("keyboard:", type(exc).__name__, flush=True)


async def handle_usages(self, body):
    body = json.loads(body)
    usages = [int(u) for u in body.get("usages", [])]
    await self._ensure_hid()
    if body.get("typing") and self._plugged is None:  # with a plugged keyboard the phone numbers its suggestions: 1, 2, 3 pick one
        try:
            await handle_keyboard(self, "on")
        except Exception as exc:
            print("keyboard:", type(exc).__name__, flush=True)
    if self._plugged is None and self._own_for is not self._uhs:
        there = (await asyncio.wait_for(self._uhs.list_connected_services(), 5)).get("connectedServices", [])
        self._own_for = self._uhs
        self._own = any(int(s.get("_ServiceID", 0)) == OWN_KEYBOARD for s in there)
    if self._plugged is None and not self._own:  # another iOS version: better a hidden keyboard than no keys
        await plug(self)
    if self._plugged is not None:
        self._key_at = time.monotonic()
        await self._plugged[0].send_keyboard(self._plugged[1], usages)
    else:
        await self._uhs.send_keyboard(OWN_KEYBOARD, usages)
    return 200, b"ok"


LOCK_STATE = "com.apple.springboard.lockstate"  # 1 while the phone is locked (iOS refuses the direct "getlockstate")


RINGER = "com.apple.springboard.ringerstate"  # 1 rings, 0 silent


async def ask_state(self, state=LOCK_STATE):
    """Is the phone locked (or does it ring)? None if it does not say. The connection stays open, so asking again is quick."""
    locked = None
    try:
        if getattr(self, "_asker_for", None) is not self._rsd:
            self._asker, self._asker_for = RemoteNotificationProxyService(self._rsd), self._rsd
            await asyncio.wait_for(self._asker.__aenter__(), 1.5)
        locked = bool(await asyncio.wait_for(self._asker.notify_get_state(state), 1.5))
    except Exception as exc:
        self._asker_for = None
        print("lock state:", type(exc).__name__, flush=True)
    return locked


async def tell_lock(self, state=LOCK_STATE, word="phone locked:"):
    print(word, await ask_state(self, state), flush=True)
    return 200, b"ok"


# The iPhone 15 Pro's Action button. A hold switches between ring and silent (unless the user gave it another job).
screen_stream._NAMED_BUTTONS["action"] = (0x0B, 0x2D, 0.8)


async def tell_battery(self):
    """Print the battery level and whether it is charging, for the window's lock page."""
    level = charging = None
    try:
        got = await asyncio.wait_for(self._rsd.lockdown.get_value("com.apple.mobile.battery"), 1.2)
        level, charging = got["BatteryCurrentCapacity"], bool(got.get("BatteryIsCharging"))
    except Exception as exc:
        print("battery:", type(exc).__name__, flush=True)
    print("phone battery:", level, charging, flush=True)
    return 200, b"ok"


ScreenStreamServer._touch_on, ScreenStreamServer._touch_lock = False, None
POINTER = False  # True: the computer's mouse is also seen on the phone, at the price of the grey button now and then
KEEP_ASSISTIVE_TOUCH = False  # True: you use AssistiveTouch yourself, so it is never switched on or off here


async def assistive_touch(self):
    """While the phone films, the window touches it as a Bluetooth mouse (phone_finger.exe); iOS wants AssistiveTouch on for that."""
    if KEEP_ASSISTIVE_TOUCH:
        return
    self._touch_lock = self._touch_lock or asyncio.Lock()
    async with self._touch_lock:  # one after the other, and what counts is what is wanted now
        try:
            await asyncio.wait_for(self._rsd.set_assistive_touch(self._touch_on), 3)
        except Exception as exc:
            print("AssistiveTouch not changed:", type(exc).__name__, flush=True)


ScreenStreamServer._smooth = False  # the window has the picture from Screen Mirroring, screenshots are not needed


async def handle_key(self, body):
    if b'"smooth"' in body:
        self._smooth = bool(json.loads(body)["smooth"])
        return 200, b"ok"
    if b'"finger"' in body:
        self._touch_on = bool(json.loads(body)["finger"])
        await assistive_touch(self)
        return 200, b"ok"
    if b'"ask"' in body and b"ringer" in body:
        return await tell_lock(self, RINGER, "phone rings:")
    if b'"ask"' in body:
        return await (tell_battery if b"battery" in body else tell_lock)(self)
    if b'"camera"' in body:
        self._taken = True
        self._sensors.set()
        return 200, b"ok"
    if b'"keyboard"' in body:
        return await handle_keyboard(self, json.loads(body)["keyboard"])
    spot = pointer_in(body)
    if spot is None:
        return await handle_usages(self, body)
    if spot == "off":
        self._touch_on = False
        await assistive_touch(self)  # always: it may still be on from a connection that broke
        self._mouse_for, self._no_mouse_for = None, self._uhs
        try:  # say goodbye: the phone accepts touches only while it knows our video, an old one must not linger there
            await asyncio.wait_for(DisplayService.stop_all_streams(self._rsd), 3)
            print("video ended", flush=True)
        except Exception as exc:
            print("video not ended:", type(exc).__name__, flush=True)
        print("pointer put away", flush=True)
        return 200, b"ok"
    if not POINTER:
        return 200, b"ok"
    waiting = self._hid_queue._queue
    if waiting and waiting[0][0] == "/key" and b'"pointer"' in waiting[0][1]:
        return 200, b"ok"  # a newer position is already waiting: skip this one, so nothing piles up
    await self._ensure_hid()
    if getattr(self, "_no_mouse_for", None) is self._uhs:
        return 200, b"ok"
    try:
        if getattr(self, "_mouse_for", None) is not self._uhs:  # new connection: attach the mouse again
            self._mouse_id, self._mouse_for = await asyncio.wait_for(attach_mouse(self._uhs), 5), self._uhs
            if not KEEP_ASSISTIVE_TOUCH:
                await asyncio.wait_for(self._rsd.set_assistive_touch(True), 5)
            print("mouse attached", flush=True)
        await self._uhs.send_report(self._mouse_id, position(*spot))
        if not waiting:  # the phone shows a position only once the next one arrives: say the last one twice
            await asyncio.sleep(0.012)
            await self._uhs.send_report(self._mouse_id, position(*spot))
    except Exception as exc:  # the pointer is an extra: touches must go on without it
        self._no_mouse_for = self._uhs
        print("no pointer on the phone:", type(exc).__name__, flush=True)
    return 200, b"ok"


ScreenStreamServer._handle_key = handle_key

began = time.time()
starts = ScreenStreamServer._eager_stream_start


async def eager_stream_start(self):
    print("tunnel ready after %.1f s" % (time.time() - began), flush=True)
    await starts(self)
    self._video_at = time.monotonic()
    print("picture started after %.1f s" % (time.time() - began), flush=True)
    self._sensors = asyncio.Event()
    self._minders = [asyncio.create_task(job(self, self._rsd)) for job in (watch_sensors, mind_sensors)]
    self._tidy = asyncio.create_task(assistive_touch(self))  # a broken connection may have left the grey button there


ScreenStreamServer._eager_stream_start = eager_stream_start
opens = ScreenStreamServer._ensure_hid


async def ensure_hid(self):
    """The phone needs a moment (up to 0.4 s) after the video starts before it accepts our touches, and never says when."""
    if self._uhs is None:
        now = time.monotonic()
        await asyncio.sleep(max(0.0, getattr(self, "_video_at", now) + 0.6 - now))
    await opens(self)


ScreenStreamServer._ensure_hid = ensure_hid
stops = ScreenStreamServer._stop_hid


async def stop_hid(self):
    """The video starts again: the plugged keyboard belongs to the old one."""
    await unplug(self)
    await stops(self)


ScreenStreamServer._stop_hid = stop_hid


# ----- the camera and the microphone -----

BACK, FRONT = "com.apple.isp.backcamerapower", "com.apple.isp.frontcamerapower"  # 1 while the camera has power
FACE = 1.0  # seconds: Face ID may use the front camera for a moment, that is no reason to step aside
SHOTS = 3  # taken in turn. In the camera two give 3.6 pictures a second (0.57 s old), three 4.6 (0.77 s), four 5.3 (0.93 s)
CALM = 1.0  # seconds without them before the video comes back (switching between the two cameras takes less)
ScreenStreamServer._aside = ScreenStreamServer._taken = False
ScreenStreamServer._using = None  # "camera" or None


async def watch_sensors(self, rsd):
    """Follows the two switches, and asks every other second in case a message got lost."""
    on, since = {BACK: False, FRONT: False}, 0.0

    def judge():
        front = on[FRONT] and (self._aside or time.monotonic() - since >= FACE)
        using = "camera" if on[BACK] or front else None
        if using != self._using:
            self._using = using
            self._sensors.set()

    def heard(name, state):
        nonlocal since
        if name in on and state is not None and on[name] != bool(state):
            on[name] = bool(state)
            print("camera power, back %d, front %d" % (on[BACK], on[FRONT]), flush=True)
            if name == FRONT and state:
                since = time.monotonic()
                asyncio.get_running_loop().call_later(FACE + 0.02, judge)
        judge()

    async def follow():
        async with RemoteNotificationProxyService(rsd) as phone:
            for name in on:
                await phone.notify_register_dispatch(name)
            async for event in phone.receive_notification():
                heard(event.name, event.state)

    async def check():
        async with RemoteNotificationProxyService(rsd) as phone:
            while True:
                for name in on:
                    heard(name, await asyncio.wait_for(phone.notify_get_state(name), 5))
                await asyncio.sleep(2)

    while not self._device_disconnected.is_set():
        jobs = [asyncio.create_task(job()) for job in (follow, check)]
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in jobs:
                if job.done() and job.exception():
                    print("camera power:", type(job.exception()).__name__, flush=True)
        finally:
            for job in jobs:
                job.cancel()
        await asyncio.sleep(2)


def tell_viewers(self, locked=False, refused=False):
    """The library's own message about the phone being there, with one thing more."""
    state = {"online": True, "camera": self._using or "camera" if self._aside else None, "locked": locked, "refused": refused}
    body = json.dumps(state).encode()
    for viewer in self._subscribers:
        viewer.put_nowait((len(body) + 1).to_bytes(4, "big") + b"\x05" + body)


async def take_shots(self):
    """While an app films iOS sends no video, but Apple's own developer screenshots still come: a few a second."""
    from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
    from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot

    newest, count, began = 0.0, 0, time.monotonic()

    async def one():
        nonlocal newest, count
        async with DvtProvider(self._rsd) as phone, Screenshot(phone) as service:
            while self._aside:
                if not self._subscribers or self._smooth:
                    await asyncio.sleep(0.2)
                    continue
                asked = time.monotonic()
                picture = await asyncio.wait_for(service.get_screenshot(), 5)
                if asked < newest or not self._aside:  # an older one that came late
                    continue
                newest, count = asked, count + 1
                message = (len(picture) + 1).to_bytes(4, "big") + b"\x06" + picture
                for viewer in self._subscribers:
                    if viewer.qsize() < 4:  # a viewer that does not keep up gets fewer
                        viewer.put_nowait(message)

    async def keep(turn):
        await asyncio.sleep(turn * 0.24)
        for _ in range(3):
            try:
                return await one()
            except Exception as exc:
                print("screenshots:", type(exc).__name__, flush=True)
                await asyncio.sleep(1)

    try:
        await asyncio.gather(*(keep(turn) for turn in range(SHOTS)))
    finally:
        print("%d screenshots in %.1f s" % (count, time.monotonic() - began), flush=True)


async def shots(self, on):
    """Starts them, or ends them and waits until they are gone."""
    job, self._shots = getattr(self, "_shots", None), None
    if job is not None:
        job.cancel()
        await asyncio.wait([job], timeout=2)
    if on:
        self._shots = asyncio.create_task(take_shots(self))


async def step_aside(self):
    began = time.monotonic()
    self._aside = True
    tell_viewers(self)
    async with self._stream_lock:
        try:
            await asyncio.wait_for(DisplayService.stop_all_streams(self._rsd), 4)
        except Exception as exc:
            print("video not ended:", type(exc).__name__, flush=True)
        took = time.monotonic() - began
        await self._stop_active_stream()
    async with self._audio_lock:
        await self._stop_audio_stream()
    await self._stop_hid()  # touches belong to the video
    if getattr(self, "_mouse_for", None) is not None:
        self._mouse_for = None
        await assistive_touch(self)
    print("phone uses its camera, video ended in %.2f s" % took, flush=True)
    await shots(self, True)
    try:  # the volume key is the shutter: be ready for it
        await asyncio.wait_for(self._ensure_hid(), 3)
    except Exception as exc:
        print("buttons not ready:", type(exc).__name__, flush=True)


async def come_back(self):
    began = time.monotonic()
    self._aside = False
    await shots(self, False)
    kept = {k: getattr(self, k) for k in ("_init_sequence", "_codec_string", "_vps_nal", "_sps_nal", "_pps_nal", "_saw_first_key")}
    try:
        await asyncio.wait_for(refresh(self, True), 10)
    except Exception as exc:
        print("video does not come back:", type(exc).__name__, flush=True)
        if self._using:  # iOS does not let us watch while an app films: stay aside, as if nobody had asked
            self._aside, self._taken = True, False
            for k, v in kept.items():
                setattr(self, k, v)
            self._stream_ready.set()
            await shots(self, True)
            return tell_viewers(self, refused=True)
        # otherwise the library's own watchdog tries again
    self._video_at = time.monotonic()
    await self._stop_hid()
    if self._touch_on:  # the usual way of touching works again; the pointer switches it on for itself
        self._touch_on = False
        await assistive_touch(self)
    tell_viewers(self)
    print("video back in %.2f s" % (time.monotonic() - began), flush=True)


async def mind_sensors(self, rsd):
    told = False
    while True:
        waits = self._aside and (self._taken or not self._using)
        try:
            await asyncio.wait_for(self._sensors.wait(), CALM if waits else None)
            self._sensors.clear()
            calm = False
        except asyncio.TimeoutError:
            calm = True
        if not self._using:
            self._taken = False
        try:
            if self._using and not self._aside and not self._taken:
                told = False
                await step_aside(self)
            elif self._aside and self._taken:
                await come_back(self)
            elif self._using:
                pass
            elif self._aside and calm:
                if not await ask_state(self):
                    await come_back(self)
                elif not told:  # do not light up a phone that was put away
                    told = True
                    await shots(self, False)
                    tell_viewers(self, locked=True)
                    print("phone locked, video stays off", flush=True)
        except Exception as exc:
            print("stepping aside:", type(exc).__name__, flush=True)


refresh = ScreenStreamServer._ensure_fresh_stream
sounds = ScreenStreamServer._ensure_audio_stream
stalls = ScreenStreamServer._stall_restart_due


async def ensure_fresh_stream(self, force=False):
    if not self._aside:
        await refresh(self, force)


async def ensure_audio_stream(self):
    if not self._aside:
        await sounds(self)


def stall_restart_due(self, now):
    """Nothing arrives while we stand aside, and that is as it should be."""
    return False if self._aside else stalls(self, now)


ScreenStreamServer._ensure_fresh_stream = ensure_fresh_stream
ScreenStreamServer._ensure_audio_stream = ensure_audio_stream
ScreenStreamServer._stall_restart_due = stall_restart_due


def find_phone():
    """[] on the cable, else the arguments with the phone's Wi-Fi address, or None."""
    if asyncio.run(phone_link.on_cable()):
        return []
    try:  # nearly always still at its last address; another device there cannot pass for it, the keys are checked
        ip, port = json.loads(phone_link.LAST_WIFI.read_text(encoding="utf-8"))
        socket.create_connection((ip, port), 0.8).close()
    except (OSError, ValueError):
        address = asyncio.run(phone_link.wifi_address(timeout=4))
        if address is None:
            return None
        ip, port = address
    print("phone found on Wi-Fi", flush=True)
    return ["--remotepairing-host", "%s:%d" % (ip, port)]


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.c_void_p(-1), 0x8000)  # a busy computer must not hold up the picture or the touches
        import pymobiledevice3.bonjour  # noqa: F401  (loaded now, so it costs nothing later)
        import pymobiledevice3.cli.developer.core_device  # noqa: F401
        import pymobiledevice3.remote.tunnel_service  # noqa: F401

        if "wait" in sys.argv and not sys.stdin.readline():
            sys.exit(0)  # the window is gone
        began = time.time()
        where = find_phone()
        if where is None:
            sys.exit("STOP: no cable, and the phone was not found on this Wi-Fi (same Wi-Fi? unlocked?)")
        sys.argv[1:] = ["--reconnect", "developer", "core-device", "display", "serve-web", *where]
        sys.argv += ["--http-port", str(phone_link.PORT), "--password", phone_link.access_key()]  # set here, so no process list shows the key
    sys.argv[0] = "pymobiledevice3"
    sys.exit(main())
