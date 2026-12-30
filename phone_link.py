"""Where the screen program listens, the key it asks for, and how the phone is found.

The screen program (phone_screen.py) shows and controls the phone, so it only listens on this computer (127.0.0.1)
and every request must carry the key in access-key.txt. The key is made at random on the first start and never
leaves the computer. Delete the file and restart the window to get a new one.
"""

import asyncio
import base64
import json
import os
import secrets
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("PHONE_WINDOW_PORT", "8137"))
HOST = "http://127.0.0.1:%d" % PORT
KEY_FILE = HERE / "access-key.txt"
LAST_WIFI = HERE / "last_wifi.json"


def access_key():
    """The key, made on the first call."""
    try:
        with KEY_FILE.open("x", encoding="ascii") as f:  # "x": of two programs starting together only one makes it
            f.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    key = KEY_FILE.read_text(encoding="ascii").strip()
    if len(key) < 20:
        raise RuntimeError("access-key.txt is empty or too short: delete it and start again")
    return key


def headers():
    return {"Authorization": "Basic " + base64.b64encode(b"window:" + access_key().encode()).decode()}


def open_page(url, payload=None, timeout=5):
    """GET, or POST when there is a payload. Returns the open answer."""
    data, more = None, {}
    if payload is not None:
        data, more = json.dumps(payload).encode(), {"Content-Type": "application/json"}
    return urllib.request.urlopen(urllib.request.Request(url, data, headers() | more), timeout=timeout)


# ----- finding the phone -----


async def wifi_address(timeout=8):
    """(ip, port) of the paired phone on this Wi-Fi, or None. Needs `pymobiledevice3 lockdown remotepairing --pair` once.

    The library's own --remotepairing search can crash on Windows (it tries the fe80 address with the long
    network card name first), so the plain IPv4 address is picked here. Only a phone with our pairing record matches."""
    from pymobiledevice3 import bonjour
    from pymobiledevice3.remote import tunnel_service

    keys = {
        name: record[tunnel_service.PEER_ALT_IRK_KEY]
        for name, _, record in tunnel_service.iter_remote_pair_records_by_identifier()
        if record.get(tunnel_service.PEER_ALT_IRK_KEY)
    }
    if not keys:
        return None
    answers = bonjour.iter_browse_remotepairing(timeout=timeout)
    try:
        async for answer in answers:
            if tunnel_service._match_remote_pair_record(answer, keys):
                for address in answer.addresses:
                    if "." in address.ip:
                        LAST_WIFI.write_text(json.dumps([address.ip, answer.port]), encoding="utf-8")
                        return address.ip, answer.port
    finally:
        await answers.aclose()
    # The search sometimes misses a phone that is there: use its last address if that still answers.
    # Another device there cannot pass for the phone, the connection checks the pairing keys.
    try:
        ip, port = json.loads(LAST_WIFI.read_text(encoding="utf-8"))
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), 3)
        writer.close()
        return ip, port
    except (OSError, ValueError, asyncio.TimeoutError):
        return None


async def on_cable():
    from pymobiledevice3 import usbmux

    return any(d.connection_type == "USB" for d in await usbmux.list_devices())
