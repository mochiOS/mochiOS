import json
import socket
import time


class Qmp:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(5)
        self.socket.connect(str(path))
        self.stream = self.socket.makefile("rwb", buffering=0)
        greeting = self.stream.readline(65537)
        if len(greeting) > 65536 or "QMP" not in json.loads(greeting):
            raise ValueError("invalid QMP greeting")
        self.sequence = 0
        self.command("qmp_capabilities")

    def command(self, name, arguments=None):
        self.sequence += 1
        request = {"execute": name, "id": self.sequence}
        if arguments is not None:
            request["arguments"] = arguments
        self.stream.write((json.dumps(request) + "\n").encode())
        while True:
            raw = self.stream.readline(65537)
            if not raw or len(raw) > 65536:
                raise ValueError("QMP disconnected or oversized response")
            reply = json.loads(raw)
            if reply.get("id") != self.sequence:
                continue
            if "error" in reply:
                raise RuntimeError(str(reply["error"]))
            return reply["return"]

    def key(self, key, down):
        self.command("input-send-event", {"events": [{"type": "key", "data": {
            "down": down, "key": {"type": "qcode", "data": key}}}]})

    def tap(self, key):
        self.key(key, True)
        time.sleep(.06)
        self.key(key, False)
        time.sleep(.16)

    def text(self, value):
        mapping = {" ": "spc", "-": "minus", ".": "dot", "/": "slash"}
        for character in value:
            if character not in mapping and not (character.isascii() and (character.islower() or character.isdigit())):
                raise ValueError("unsupported test keyboard character")
            self.tap(mapping.get(character, character))

    def capture(self, path):
        self.command("screendump", {"filename": str(path), "format": "png"})

    def frame(self, path):
        self.command("screendump", {"filename": str(path)})
        return Frame(path.read_bytes())

    def close(self):
        self.stream.close()
        self.socket.close()


class Frame:
    def __init__(self, data):
        fields = data.split(b"\n", 3)
        if len(fields) != 4 or fields[0] != b"P6" or fields[2] != b"255":
            raise ValueError("unexpected QEMU PPM frame")
        self.width, self.height = map(int, fields[1].split())
        self.data = fields[3]
        if not (0 < self.width <= 8192 and 0 < self.height <= 8192) or len(self.data) != self.width * self.height * 3:
            raise ValueError("invalid QEMU frame extent")

    def pixel(self, x, y):
        offset = (int(y * self.height) * self.width + int(x * self.width)) * 3
        return self.data[offset:offset + 3]

    def desktop(self):
        # The standard desktop paints the wallpaper before populating the
        # Dock. Wait for distinct icon edges along its central strip.
        line = [self.pixel(x / 200, .965) for x in range(80, 121)]
        edges = sum(max(abs(a - b) for a, b in zip(left, right)) > 55
                    for left, right in zip(line, line[1:]))
        return edges >= 4 and not self.launcher()

    def launcher(self, desktop=None):
        # Spotlight dims the desktop and draws a centered panel. A single
        # bright pixel can be a glyph, and the dark search field is not white.
        if desktop is not None:
            if (self.width, self.height) != (desktop.width, desktop.height):
                return False
            dimmed = sum(sum(desktop.pixel(x, .83)) - sum(self.pixel(x, .83)) > 45
                         for x in (.1, .2, .8, .9))
            if dimmed < 3:
                return False

        # Require both vertical edges at the same inset across several rows.
        # Sampling just inside the panel avoids the result icons and labels.
        def edge(x, step, y):
            outside = self.pixel(x, y)
            inside = self.pixel(x + step, y)
            light = min(inside) > 230 and min(inside) - max(outside) > 20
            dark = max(inside) < 75 and min(outside) - max(inside) > 15
            return int(light) - int(dark)

        for i in range(8, 80):
            x = i / 200
            sides = [(edge(x, .01, y), edge(1 - x, -.01, y))
                     for y in (.13, .17, .21, .25, .29)]
            if sides.count((1, 1)) >= 3 or sides.count((-1, -1)) >= 3:
                # The search box spans the panel above the selected row.
                # Look for its two horizontal strokes on both sides of center.
                # A flat dialog or a dimmed desktop alone cannot satisfy this.
                def stroke(y):
                    for column in (.46, .54):
                        sample = sum(self.pixel(column, y / self.height))
                        above = sum(self.pixel(column, (y - 2) / self.height))
                        below = sum(self.pixel(column, (y + 2) / self.height))
                        if min(above, below) - sample < 90 and sample - max(above, below) < 90:
                            return False
                    return True

                lines = [y for y in range(max(2, self.height // 20), self.height // 4)
                         if stroke(y)]
                return bool(lines) and lines[-1] - lines[0] >= self.height // 40
        return False

    def terminal(self):
        canvas = [self.pixel(x, y) for x, y in ((.3, .25), (.4, .4), (.7, .75))]
        # Terminal follows the selected appearance. Check a full canvas rather
        # than treating its default light appearance as a launch failure.
        return all(max(pixel) < 80 for pixel in canvas) or all(min(pixel) > 230 for pixel in canvas)
