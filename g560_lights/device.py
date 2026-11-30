"""Low-level access to the Logitech G560 speakers over hidraw.

The speakers take 20-byte HID output reports (report id 0x11), one per light
zone. The protocol is the one used by g560-led and G HUB; we write it to the
hidraw node, so no USB driver detaching or root is needed once the udev rule
is installed.

It is Logitech's HID++ 2.0: every request is answered, and the speakers also send
messages of their own (the G button changing their brightness).
"""

import errno
import glob
import os
import select
import threading
import time

VENDOR_ID = 0x046D
PRODUCT_ID = 0x0A78

# Zone ids as the speakers number them.
# Each speaker has a small round light (the FRONT light, on the lower inner side) and a big
# light that rings the grille (the REAR light).
ZONE_LEFT_FRONT, ZONE_RIGHT_FRONT, ZONE_LEFT_REAR, ZONE_RIGHT_REAR = 0, 1, 2, 3
ZONES = (ZONE_LEFT_FRONT, ZONE_RIGHT_FRONT, ZONE_LEFT_REAR, ZONE_RIGHT_REAR)
ZONE_NAMES = {
    ZONE_LEFT_FRONT: "Left front",
    ZONE_RIGHT_FRONT: "Right front",
    ZONE_LEFT_REAR: "Left rear",
    ZONE_RIGHT_REAR: "Right rear",
}

# Positions in each light's list of effects, as the speakers report it. ONBOARD is their effect 0x07, a color
# cycle that can pulse with what the speakers play (bytes: 0 mode, 5-6 period ms, 7 treble, 8 bass, 9 mids). It
# only reacts at loud playback (measured with a camera), so the app uses it just for the factory start-up look.
MODE_DISABLED, MODE_STATIC, MODE_CYCLE, MODE_ONBOARD, MODE_BREATHE = 0x00, 0x01, 0x02, 0x03, 0x04
REPORT_LEN = 20
LIGHTS = 0x04  # where the speakers list their light effects feature (0x8070)
SWID = 0x0A  # tags our requests, so their answers can be told apart from anyone else's
BRIGHTNESS_FEATURE = 0x8040
SPEAKER_LEVELS = (0, 25, 50, 100)  # the only brightness levels the speakers accept (the G button's steps)
# The speakers answer each light change after ~10 ms; waiting for that answer is what spaces the writes.
ACK_TIMEOUT = 0.5
WRITE_RETRIES = 2
BUSY_WAIT = 0.02  # after EPROTO (still busy)
MIN_RATE_MS, MAX_RATE_MS = 100, 60000
# The speakers' own start-up look: the onboard cycle at 5 s, not following the music.
FACTORY_LOOK = bytes.fromhex("01000000001388000000")

RGB = tuple


class DeviceError(Exception):
    """The speakers could not be reached."""


# Speakers that switch off or go to standby vanish from USB (and Bluetooth) at once, exactly like an
# unplugged cable; there is no telling these apart, and all of them come back the same way.
AWAY = "The speakers are off, asleep or unplugged. Your lighting comes back by itself when they return."


class NoDevice(DeviceError):
    """No G560 is plugged in."""


class NoPermission(DeviceError):
    """A G560 is present but we may not open it (udev rule missing)."""


def find_hidraw():
    """Return the /dev/hidraw path of the G560 control interface, or None."""
    wanted = "HID_ID=0003:%08X:%08X" % (VENDOR_ID, PRODUCT_ID)
    for uevent in sorted(glob.glob("/sys/class/hidraw/hidraw*/device/uevent")):
        try:
            with open(uevent) as f:
                if wanted in f.read().upper():
                    return "/dev/" + uevent.split("/")[4]
        except OSError:
            continue
    return None


def _identity(path):
    """Which physical connection `path` is: a new HID device every time the speakers re-enumerate."""
    return os.path.realpath("/sys/class/hidraw/%s/device" % os.path.basename(path))


def _clamp(value, low, high):
    return max(low, min(high, int(value)))


def _rgb(color):
    return bytes(_clamp(c, 0, 255) for c in color)


def build_report(zone, mode, payload, persist=False):
    """A light-effect request. `persist` also stores it in the speakers' flash as their start-up look."""
    head = bytes([0x11, 0xFF, LIGHTS, 0x30 | SWID, zone, mode])
    return (head + payload).ljust(16, b"\0") + bytes([1 if persist else 0]) + bytes(REPORT_LEN - 17)


def static_payload(color):
    return _rgb(color)


def cycle_payload(rate_ms, brightness):
    rate = _clamp(rate_ms, MIN_RATE_MS, MAX_RATE_MS)
    return bytes(5) + rate.to_bytes(2, "big") + bytes([_clamp(brightness, 1, 100)])


def breathe_payload(color, rate_ms, brightness):
    rate = _clamp(rate_ms, MIN_RATE_MS, MAX_RATE_MS)
    return _rgb(color) + rate.to_bytes(2, "big") + b"\0" + bytes([_clamp(brightness, 1, 100)]) + b"\0"


class G560:
    """A connection to the speakers. Safe to call from several threads."""

    def __init__(self):
        self._fd = None
        self._identity = None
        self._lock = threading.Lock()
        self._last = {}
        self._brightness_index = None  # where the speakers list their brightness feature, if they have it
        self._level = None  # their own brightness (the G button), 0-100

    @property
    def is_open(self):
        return self._fd is not None

    def open(self):
        with self._lock:
            self._open_locked()

    def _open_locked(self):
        if self._fd is not None:
            return
        path = find_hidraw()
        if path is None:
            raise NoDevice(AWAY)
        try:
            self._fd = os.open(path, os.O_RDWR)
        except PermissionError:
            raise NoPermission(
                "No permission to use the speakers. Install the udev rule "
                "(the .deb does this) and replug the USB cable."
            )
        except OSError as e:
            raise DeviceError("Could not open %s: %s" % (path, e))
        self._identity = _identity(path)
        self._last = {}
        feature = self._request_locked(0x00, 0, BRIGHTNESS_FEATURE.to_bytes(2, "big"))
        self._brightness_index = feature[0] or None
        self._level = None
        if self._brightness_index:
            self._level = int.from_bytes(self._request_locked(self._brightness_index, 1)[:2], "big")

    def was_replugged(self):
        """True if the speakers we have open are gone or came back as a new device.

        The speakers re-enumerate when they reconnect or wake from standby; our file
        descriptor then points at the dead old device, and (for effects that run on the
        speakers) nothing is written that would reveal it.
        """
        with self._lock:
            if self._fd is None:
                return False
            path = find_hidraw()
            return path is None or _identity(path) != self._identity

    def close(self):
        with self._lock:
            self._close_locked()

    def _close_locked(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
        self._fd = None

    def invalidate(self):
        """Forget what was sent, so the next frame is written even if equal."""
        with self._lock:
            self._last = {}

    # -- talking to the speakers
    def _request_locked(self, index, function, params=b""):
        report = (bytes([0x11, 0xFF, index, (function << 4) | SWID]) + params).ljust(REPORT_LEN, b"\0")
        return self._transact_locked(report)

    def _transact_locked(self, report):
        """Send a request and return the data of its answer."""
        for attempt in range(WRITE_RETRIES + 1):
            try:
                os.write(self._fd, report)
                break
            except OSError as e:
                if e.errno == errno.EPROTO and attempt < WRITE_RETRIES:
                    time.sleep(BUSY_WAIT)  # still busy: give it a moment, then retry
                    continue
                self._fail_locked(e)
        return self._answer_locked(report[2], report[3])

    def _fail_locked(self, error):
        self._close_locked()
        if error.errno in (errno.ENODEV, errno.EIO, errno.EPIPE, errno.EBADF):
            raise NoDevice(AWAY)
        raise DeviceError("Write failed: %s" % error)

    def _answer_locked(self, index, function):
        deadline = time.monotonic() + ACK_TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                self._close_locked()  # reopened (and everything resent) on the next try
                raise DeviceError("The speakers stopped answering.")
            try:
                if not select.select([self._fd], [], [], left)[0]:
                    continue
                reply = os.read(self._fd, 64)
            except OSError as e:
                self._fail_locked(e)
            if len(reply) >= 6 and reply[2] == 0xFF and reply[3] == index and reply[4] == function:
                raise DeviceError("The speakers refused a request (error %d)." % reply[5])
            if len(reply) >= 4 and reply[2] == index and reply[3] == function:
                return reply[4:]
            self._notice(reply)

    def _notice(self, message):
        """A message the speakers sent by themselves: so far, the G button changing their brightness."""
        if self._brightness_index and len(message) >= 6 and message[2] == self._brightness_index and message[3] == 0:
            self._level = int.from_bytes(message[4:6], "big")

    def drain(self):
        """Read what the speakers sent by themselves, without waiting."""
        with self._lock:
            while self._fd is not None:
                try:
                    if not select.select([self._fd], [], [], 0)[0]:
                        return
                    self._notice(os.read(self._fd, 64))
                except OSError as e:
                    self._fail_locked(e)

    def speaker_brightness(self):
        """The speakers' own brightness (0, 25, 50 or 100; the G button changes it), or None."""
        return self._level

    def set_speaker_brightness(self, level):
        with self._lock:
            self._open_locked()
            if not self._brightness_index:
                raise DeviceError("These speakers have no brightness setting.")
            level = min(SPEAKER_LEVELS, key=lambda v: abs(v - level))
            self._request_locked(self._brightness_index, 2, bytes([0, level]))
            self._level = level

    def verify(self):
        """False if the lights are no longer what we last sent (the speakers reset them by themselves).

        Also refreshes the speakers' brightness, in case a G button message was missed.
        """
        with self._lock:
            if self._fd is None:
                return True
            for zone, report in list(self._last.items()):
                if self._request_locked(LIGHTS, 0x0E, bytes([zone]))[:12] != report[4:16]:
                    return False
            if self._brightness_index:
                self._level = int.from_bytes(self._request_locked(self._brightness_index, 1)[:2], "big")
            return True

    def _send(self, reports, persist=False):
        """Write {zone: report}, skipping zones whose report is unchanged (never when saving)."""
        with self._lock:
            self._open_locked()
            for zone, report in reports.items():
                if self._last.get(zone) == report and not persist:
                    continue
                self._transact_locked(report)
                self._last[zone] = report

    def set_static(self, colors, persist=False):
        """colors: four RGB tuples, indexed by zone id."""
        self._send({z: build_report(z, MODE_STATIC, static_payload(colors[z]), persist) for z in ZONES}, persist)

    def set_breathe(self, colors, rate_ms, brightness=100, persist=False):
        """colors: one RGB tuple for every light, or four (one per zone)."""
        if len(colors) == 3 and not hasattr(colors[0], "__len__"):
            colors = [colors] * 4
        self._send({z: build_report(z, MODE_BREATHE, breathe_payload(colors[z], rate_ms, brightness), persist)
                    for z in ZONES}, persist)

    def set_cycle(self, rate_ms, brightness=100, persist=False):
        payload = cycle_payload(rate_ms, brightness)
        self._send({z: build_report(z, MODE_CYCLE, payload, persist) for z in ZONES}, persist)

    def set_factory_look(self, persist=False):
        self._send({z: build_report(z, MODE_ONBOARD, FACTORY_LOOK, persist) for z in ZONES}, persist)

    def set_disabled(self, persist=False):
        """Every light off, as the speakers' own Off effect."""
        self._send({z: build_report(z, MODE_DISABLED, b"", persist) for z in ZONES}, persist)

    def set_off(self):
        self.set_static([(0, 0, 0)] * 4)
