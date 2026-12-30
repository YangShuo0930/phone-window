"""Latest picture of the phone from the screen server's live video (phone_link.HOST).

A PNG screenshot can take seconds; the video is decoded here all the time, so the newest frame is ready at once.
"""

import base64
import json
import threading
import time

import av

from phone_link import HOST, open_page


class LiveView:
    def __init__(self):
        self.frame = None
        self.at = 0.0  # when the newest frame was decoded
        self.count = 0
        self.kinds = {}
        self.error = None
        self.stopped = False
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while not self.stopped:
            try:
                self._read()
            except Exception as exc:  # server restarted, phone unplugged...: drop the picture, try again
                self.error = repr(exc)
            with self.lock:
                self.frame = None
            time.sleep(1.0)

    def _decoder(self):
        config = json.loads(open_page(HOST + "/codec", timeout=10).read())
        decoder = av.CodecContext.create("hevc", "r")
        decoder.extradata = base64.b64decode(config["description"])
        decoder.thread_count = 2
        decoder.thread_type = "SLICE"  # frame threads would hold the newest pictures back
        return decoder

    def _read(self):
        decoder = self._decoder()
        with open_page(HOST + "/stream.bin", timeout=60) as stream:
            while not self.stopped:
                head = stream.read(4)
                if len(head) < 4:
                    raise EOFError("video stream ended")
                body = stream.read(int.from_bytes(head, "big"))
                kind, data = body[0], body[1:]
                self.kinds[kind] = self.kinds.get(kind, 0) + 1
                if kind > 2:
                    continue
                if kind == 2:
                    decoder = self._decoder()
                for frame in decoder.decode(av.Packet(data)):
                    with self.lock:
                        self.frame, self.at, self.count = frame, time.time(), self.count + 1

    def image(self, newer_than=0.0):
        """The newest picture as an RGB image, or None when there is none decoded after `newer_than`."""
        with self.lock:
            frame = self.frame if self.at > newer_than else None
        # The encoder pads the picture to 1296x2816; the screen itself is the top left 1290x2796.
        return frame.to_image().crop((0, 0, 1290, 2796)) if frame is not None else None
