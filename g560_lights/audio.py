"""Bass and treble of whatever is playing, per side, read from the PulseAudio monitor source.

The Music effect puts the bass on the big rings and the treble on the small lights, left and right
following their own channel, so a kick drum and a cymbal look different.
"""

import math
import subprocess
import threading
from array import array

RATE = 16000
CHUNK_FRAMES = 160  # 10 ms: the lights see a sound within about 20 ms
BASS_HZ = 150.0  # below: the big rings (two one-pole low-passes in a row, 12 dB/octave)
TREBLE_HZ = 2000.0  # above: the small lights (what a one-pole low-pass leaves out)
RELEASE_PER_SECOND = 0.0004  # how fast a level falls back after a hit (fraction left after 1 s)


def _pole(hz):
    return 1.0 - math.exp(-2 * math.pi * hz / RATE)


def band_levels(samples, state):
    """RMS of the bass and of the treble in `samples` (one channel, -32768..32767).

    `state` holds the filters' memory between chunks: [low1, low2, low_t]."""
    a_bass, a_treble = _pole(BASS_HZ), _pole(TREBLE_HZ)
    low1, low2, low_t = state
    bass_sum = treble_sum = 0.0
    for x in samples:
        low1 += a_bass * (x - low1)
        low2 += a_bass * (low1 - low2)
        low_t += a_treble * (x - low_t)
        high = x - low_t
        bass_sum += low2 * low2
        treble_sum += high * high
    state[:] = (low1, low2, low_t)
    n = len(samples) or 1
    return math.sqrt(bass_sum / n) / 32768.0, math.sqrt(treble_sum / n) / 32768.0


def default_monitor():
    """Name of the monitor source of the default output, or None."""
    for cmd, parse in (
        (["pactl", "get-default-sink"], lambda out: out.strip()),
        (["pactl", "info"], lambda out: next(
            (l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("Default Sink:")), "")),
    ):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        sink = parse(out)
        if sink:
            return sink + ".monitor"
    return None


class AudioMonitor:
    """Reference-counted: start() / stop() can be called by several users."""

    def __init__(self):
        self._lock = threading.Lock()
        self._users = 0
        self._proc = None
        self._thread = None
        self._levels = (0.0, 0.0, 0.0, 0.0)
        self.error = ""

    def start(self):
        with self._lock:
            self._users += 1
            if self._proc is not None:
                return
            source = default_monitor()
            if source is None:
                self.error = "No audio output found (is PulseAudio running?)"
                return
            try:
                self._proc = subprocess.Popen(
                    ["parec", "-d", source, "--format=s16le", "--rate=%d" % RATE,
                     "--channels=2", "--latency-msec=15"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
            except OSError:
                self.error = "parec not found (install pulseaudio-utils)"
                return
            self.error = ""
            self._thread = threading.Thread(target=self._run, args=(self._proc,), daemon=True)
            self._thread.start()

    def stop(self):
        with self._lock:
            self._users = max(0, self._users - 1)
            if self._users or self._proc is None:
                return
            proc, self._proc = self._proc, None
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        self._levels = (0.0, 0.0, 0.0, 0.0)

    def levels(self):
        """(left bass, right bass, left treble, right treble), each 0..1."""
        return self._levels

    def _run(self, proc):
        size = CHUNK_FRAMES * 4
        dt = CHUNK_FRAMES / float(RATE)
        forget = 0.9993 ** (dt / 0.025)  # the auto-gain forgets a loud passage over about a minute
        release = RELEASE_PER_SECOND ** dt
        filters = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]  # per channel
        peak = [0.02, 0.02, 0.02, 0.02]  # per output: left bass, right bass, left treble, right treble
        shown = [0.0, 0.0, 0.0, 0.0]
        while True:
            data = proc.stdout.read(size)
            if len(data) < size:
                break
            samples = array("h")
            samples.frombytes(data)
            bands = [band_levels(samples[ch::2], filters[ch]) for ch in (0, 1)]
            for i, rms in enumerate((bands[0][0], bands[1][0], bands[0][1], bands[1][1])):
                # Auto-gain per band: follow the loudest recent level, forget it slowly, so quiet
                # music and loud music both move the lights, and bass-light music still lights the rings.
                peak[i] = max(peak[i] * forget, rms, 0.004)
                level = min(1.0, (rms / peak[i]) ** 1.6)
                shown[i] = level if level > shown[i] else shown[i] * release + level * (1 - release)
            self._levels = tuple(shown)
        self._levels = (0.0, 0.0, 0.0, 0.0)
        proc.stdout.close()
