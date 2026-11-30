"""Colors sampled from the monitor, for the Screen effect. Captures with `grim` (wlroots/Hyprland)."""

import subprocess
import threading
import time

from .device import ZONE_LEFT_FRONT, ZONE_LEFT_REAR, ZONE_RIGHT_FRONT, ZONE_RIGHT_REAR

# Zones from the left edge of the screen to the right: each gets a quarter.
ZONES_LEFT_TO_RIGHT = (ZONE_LEFT_REAR, ZONE_LEFT_FRONT, ZONE_RIGHT_FRONT, ZONE_RIGHT_REAR)
CAPTURE = ("grim", "-s", "0.05", "-t", "ppm", "-")
SMOOTHING = 0.5  # how far each capture moves the lights towards the new color
BLACK = ((0, 0, 0),) * 4


def parse_ppm(data):
    """(width, height, rgb bytes) from a binary PPM."""
    magic, size, maximum, pixels = data.split(b"\n", 3)
    width, height = (int(v) for v in size.split())
    if magic != b"P6" or maximum != b"255" or len(pixels) < width * height * 3:
        raise ValueError("not an 8-bit PPM")
    return width, height, pixels[: width * height * 3]


def zone_colors(width, height, pixels):
    """One color per zone. Vivid pixels count for more, so grey window chrome doesn't wash it out."""
    totals = [[0.0, 0.0, 0.0, 0.0] for _ in range(4)]  # r, g, b, weight
    for y in range(height):
        for x in range(width):
            i = (y * width + x) * 3
            r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
            weight = 8 + max(r, g, b) - min(r, g, b)
            t = totals[x * 4 // width]
            t[0] += r * weight
            t[1] += g * weight
            t[2] += b * weight
            t[3] += weight
    out = [(0, 0, 0)] * 4
    for zone, (r, g, b, weight) in zip(ZONES_LEFT_TO_RIGHT, totals):
        if weight:
            out[zone] = (r / weight, g / weight, b / weight)
    return out


def capture():
    return subprocess.run(CAPTURE, capture_output=True, check=True, timeout=3).stdout


class ScreenMonitor:
    """Reference-counted: start() / stop() can be called by several users."""

    def __init__(self, grab=capture):
        self.grab = grab
        self._lock = threading.Lock()
        self._users = 0
        self._stop = None
        self._colors = BLACK
        self.error = ""

    def start(self):
        with self._lock:
            self._users += 1
            if self._stop is None:
                self._stop = threading.Event()
                self.error = ""  # a warning from an earlier run no longer applies
                threading.Thread(target=self._run, args=(self._stop,), daemon=True).start()

    def stop(self):
        with self._lock:
            self._users = max(0, self._users - 1)
            if self._users or self._stop is None:
                return
            self._stop.set()
            self._stop = None
            self._colors = BLACK

    def colors(self):
        """Four (r, g, b), indexed by zone id."""
        return self._colors

    def _run(self, stop):
        while not stop.is_set():
            started = time.monotonic()
            try:
                target = zone_colors(*parse_ppm(self.grab()))
            except FileNotFoundError:
                self.error = "Screen sync needs grim. Install it with: sudo pacman -S grim"
                stop.wait(2.0)
                continue
            except (OSError, ValueError, subprocess.SubprocessError):
                self.error = "Could not capture the screen"
                stop.wait(1.0)
                continue
            with self._lock:
                if stop.is_set():
                    break
                self.error = ""
                self._colors = tuple(
                    tuple(a + (b - a) * SMOOTHING for a, b in zip(old, new)) for old, new in zip(self._colors, target))
            stop.wait(max(0.0, 0.07 - (time.monotonic() - started)))
