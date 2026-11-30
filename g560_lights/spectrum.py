"""The live spectrum of what the speakers are playing (after the equalizer), for the Sound page.

Needs numpy; without it there is simply no spectrum.
"""

import math
import subprocess
import threading

try:
    import numpy as np
except ImportError:  # optional
    np = None

RATE = 48000
SIZE = 8192  # FFT length: 5.9 Hz bins, so the low bands are not all the same few bins
HOP = 1600  # new samples per update: about 30 updates a second
TILT_DB_PER_OCTAVE = 3.0  # music falls about this much per octave: tilted, it reads level
FALL_DB = 1.5  # how fast a band sinks back per update; rises are immediate
FLOOR_DB = -90.0

# third-octave bands from 20 Hz to 20 kHz (as on a real-time analyser)
CENTERS = [1000.0 * 2 ** (i / 3.0) for i in range(-17, 14)]


def available():
    return np is not None


class Spectrum:
    """Reads a monitor source in a thread; `bands()` gives [(Hz, dB)] for drawing."""

    def __init__(self):
        self._proc = None
        self._levels = None
        self._lock = threading.Lock()
        if np is not None:
            freqs = np.fft.rfftfreq(SIZE, 1.0 / RATE)
            edges = [(c * 2 ** (-1 / 6.0), c * 2 ** (1 / 6.0)) for c in CENTERS]
            # each band: its bins (at least the nearest one, for the narrow low bands)
            self._bins = [np.nonzero((freqs >= lo) & (freqs < hi))[0] for lo, hi in edges]
            self._bins = [b if len(b) else np.array([int(round(c * SIZE / RATE))]) for b, c in zip(self._bins, CENTERS)]
            self._tilt = np.array([TILT_DB_PER_OCTAVE * math.log2(c / 1000.0) for c in CENTERS])
            self._window = np.hanning(SIZE)
            sine = np.sin(2 * np.pi * 1000.0 * np.arange(SIZE) / RATE)
            self._norm = float((np.abs(np.fft.rfft(sine * self._window)) ** 2).sum())  # full-scale sine: 0 dB

    def running(self):
        return self._proc is not None

    def start(self, source):
        if np is None or self._proc is not None:
            return
        try:
            self._proc = subprocess.Popen(
                ["parec", "-d", source, "--raw", "--format=float32le", "--rate=%d" % RATE, "--channels=1",
                 "--latency-msec=30", "--client-name=G560 Hub spectrum"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            self._proc = None
            return
        threading.Thread(target=self._run, args=(self._proc,), daemon=True).start()

    def stop(self):
        proc, self._proc = self._proc, None
        if proc:
            proc.terminate()
        with self._lock:
            self._levels = None

    def bands(self):
        """[(center Hz, dB)] tilted and smoothed, or None when nothing is coming in."""
        with self._lock:
            if self._levels is None:
                return None
            return list(zip(CENTERS, self._levels.tolist()))

    def levels_of(self, samples):
        """dB in each band (tilted) for the last SIZE samples."""
        power = np.abs(np.fft.rfft(samples * self._window)) ** 2 / self._norm  # each band: the energy in it
        return np.array([10 * np.log10(max(power[b].sum(), 1e-12)) for b in self._bins]) + self._tilt

    def _run(self, proc):
        buf = np.zeros(SIZE, dtype=np.float32)
        shown = np.full(len(CENTERS), FLOOR_DB)
        need = HOP * 4
        while True:
            data = proc.stdout.read(need)
            if not data or len(data) < need:
                break
            new = np.frombuffer(data, dtype="<f4")
            buf = np.concatenate([buf[len(new):], new])
            shown = np.maximum(np.maximum(self.levels_of(buf), shown - FALL_DB), FLOOR_DB)
            with self._lock:
                if self._proc is proc:
                    self._levels = shown.copy()
        proc.stdout.close()
