"""Runs the EQ filter on the real PipeWire server, into a throwaway silent output.

Skipped unless G560_TEST_PIPEWIRE=1. Your default output is not touched and nothing is audible.
"""

import array
import math
import os
import random
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from g560_lights import eq

RATE = 48000
SINK = "g560test_speakers"
# Their own names, so the tests never touch (or are blocked by) an equalizer that is in use. The
# description too: the session manager saves volumes under it.
eq_names = {"SINK_NAME": "g560test_eq_%d" % os.getpid(), "OUTPUT_NAME": "g560test_eq_%d.output" % os.getpid(),
            "DESCRIPTION": "G560 EQ selftest"}
ENABLED = os.environ.get("G560_TEST_PIPEWIRE") == "1"


def tone(freq, seconds=2.0, amp=0.1):
    out = array.array("h")
    for i in range(int(RATE * seconds)):
        v = int(32767 * amp * math.sin(2 * math.pi * freq * i / RATE))
        out.extend((v, v))
    return out.tobytes()


def level(freq):
    """Play a tone into the EQ, return what reaches the speakers, in dB."""
    raw = ["--raw", "--format=s16le", "--rate=%d" % RATE, "--channels=2", "--latency-msec=50"]
    with tempfile.TemporaryFile() as out:
        rec = subprocess.Popen(["parec", "-d", SINK + ".monitor", *raw], stdout=out)
        time.sleep(0.3)
        subprocess.run(["pacat", "-d", eq.SINK_NAME, *raw], input=tone(freq), check=True, timeout=15)
        time.sleep(0.3)
        rec.terminate()
        rec.wait()
        out.seek(0)
        data = out.read()
    samples = array.array("h", data[: len(data) // 4 * 4])
    mid = samples[len(samples) // 2 - RATE // 2: len(samples) // 2 + RATE // 2]
    return 20 * math.log10(max(math.sqrt(sum(x * x for x in mid) / len(mid)) / 32768.0, 1e-9))


@unittest.skipUnless(ENABLED, "set G560_TEST_PIPEWIRE=1 (needs PipeWire)")
class PipeWireIntegration(unittest.TestCase):
    def setUp(self):
        patched = mock.patch.multiple(eq, **eq_names)
        patched.start()
        self.addCleanup(patched.stop)
        self.eq = eq.PipeWireEq(master=SINK, manage_default=False,
                                process=eq.FilterProcess(tempfile.mkdtemp()))
        self.module = subprocess.run(["pactl", "load-module", "module-null-sink", "sink_name=" + SINK],
                                     capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["pactl", "set-sink-volume", SINK, "100%"], check=True)

    def tearDown(self):
        self.eq.process.stop()
        subprocess.run(["pactl", "unload-module", self.module], check=True)

    def test_flat_then_boost_bass_and_preamp_change_the_running_filter(self):
        flat_gains = [0.0] * 10
        self.eq.apply(flat_gains)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "100%"], check=True)
        pid = self.eq.process._pid()
        flat = {f: level(f) for f in (60, 1000, 8000)}
        for f in flat:
            self.assertAlmostEqual(flat[f], flat[1000], delta=0.7)

        def change(**kw):
            self.eq.apply(kw.get("gains", flat_gains), kw.get("preamp", 0.0), kw.get("bass", 0.0))
            return {f: round(level(f) - flat[f], 1) for f in flat}

        d = change(gains=[0, 0, 0, 0, 0, 12.0, 0, 0, 0, 0])  # +12 at 1 kHz, with -12 headroom
        print("\n1 kHz boost:", d)
        self.assertAlmostEqual(d[1000], 0, delta=1)
        self.assertLess(d[60], -10)
        d = change(bass=9.0)
        print("bass +9:", d)
        self.assertGreater(d[60] - d[8000], 6)
        d = change(preamp=-6.0)
        print("preamp -6:", d)
        for f in flat:
            self.assertAlmostEqual(d[f], -6, delta=0.7)
        self.assertEqual(self.eq.process._pid(), pid, "changes must not restart the filter")

    def test_what_the_app_computes_is_what_the_filter_does(self):
        """The drawn curve and the headroom come from eq.response: check it against the real filter."""
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "100%"], check=True)
        flat = {f: level(f) for f in (40, 63, 150, 1000, 12000)}
        for gains, bass in ((eq.PRESETS["Bass boost"], 0.0), ([0.0] * 10, 9.0), (eq.PRESETS["Rock"], 6.0)):
            self.eq.apply(gains, bass=bass)
            want = eq.response(gains, flat, bass)
            for (f, before), w in zip(flat.items(), want):
                got = level(f) - before - eq.master_gain(gains, bass=bass)
                self.assertAlmostEqual(got, w, delta=0.2, msg="%s Hz, bass %s" % (f, bass))

    def test_loudness_filters_do_what_the_maths_says(self):
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "100%"], check=True)
        flat = {f: level(f) for f in (40, 1000, 14000)}
        loud = (8.0, 3.0)
        self.eq.apply([0.0] * 10, loud=loud, volume_db=-40.0)  # turned well down: no headroom needed
        want = eq.response([0.0] * 10, flat, loud=loud)
        self.assertEqual(eq.master_gain([0.0] * 10, loud=loud, volume_db=-40.0), 0.0)
        for (f, before), w in zip(flat.items(), want):
            self.assertAlmostEqual(level(f) - before, w, delta=0.2, msg="%s Hz" % f)

    def test_the_volume_is_read_in_db(self):
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "50%"], check=True)
        subprocess.run(["pactl", "set-sink-volume", SINK, "100%"], check=True)
        ours, theirs = self.eq.levels_db()
        self.assertAlmostEqual(ours, -18.06, delta=0.1)  # 50% is (0.5)^3 in amplitude
        self.assertAlmostEqual(theirs, 0.0, delta=0.1)

    def test_no_preset_goes_over_full_scale(self):
        """At each preset's loudest frequency, a full-scale tone must not come out louder than it went in."""
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "100%"], check=True)
        for name, gains in eq.PRESETS.items():
            curve = eq.response(gains, eq.PEAK_FREQS)
            f = round(eq.PEAK_FREQS[curve.index(max(curve))])
            self.eq.apply([0.0] * 10)
            before = level(f)
            self.eq.apply(gains)
            self.assertLessEqual(level(f) - before, 0.05, "%s at %d Hz" % (name, f))

    def test_many_random_changes_keep_one_healthy_filter(self):
        rnd = random.Random(3)
        self.eq.apply([0.0] * 10)
        pid = self.eq.process._pid()
        for _ in range(40):
            self.eq.apply([rnd.uniform(-12, 12) for _ in range(10)], rnd.uniform(-12, 12), rnd.uniform(0, 12))
        self.assertEqual(self.eq.process._pid(), pid)
        self.assertTrue(self.eq.healthy())

    def test_speakers_vanish_and_return(self):
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "unload-module", self.module], check=True)
        time.sleep(1.0)
        self.assertFalse(self.eq.healthy())
        self.module = subprocess.run(["pactl", "load-module", "module-null-sink", "sink_name=" + SINK],
                                     capture_output=True, text=True, check=True).stdout.strip()
        time.sleep(3.0)
        self.assertTrue(self.eq.healthy(), "the filter must reconnect by itself: the app may be closed")

    def test_a_rebuilt_filter_keeps_the_volume_the_user_set(self):
        self.eq.apply([0.0] * 10)
        subprocess.run(["pactl", "set-sink-volume", eq.SINK_NAME, "23%"], check=True)
        time.sleep(3)  # the session manager saves volumes with a short delay
        self.eq.process.stop()
        time.sleep(1)
        again = eq.PipeWireEq(master=SINK, manage_default=False, process=self.eq.process)  # a new app instance
        again.apply([0.0] * 10)
        self.assertEqual(again.volume(), (23, False))

    def test_moving_the_volume_cap_survives_a_rebuild_and_turning_off(self):
        def set_volume(sink, percent):
            subprocess.run(["pactl", "set-sink-volume", sink, "%d%%" % percent], check=True)

        self.eq.apply([0.0] * 10)
        set_volume(SINK, 40)
        set_volume(eq.SINK_NAME, 91)
        self.eq.remove_cap()
        self.assertEqual((self.eq.volume(SINK)[0], self.eq.volume(eq.SINK_NAME)[0]), (100, 36))
        self.eq.apply([0.0] * 10, rebuild=True)
        time.sleep(1)
        self.assertEqual((self.eq.volume(SINK)[0], self.eq.volume(eq.SINK_NAME)[0]), (100, 36))
        self.eq.remove()
        self.assertEqual(self.eq.volume(SINK)[0], 36)
        time.sleep(1)
        self.eq.apply([0.0] * 10)  # on again: the loudness must not be applied twice
        time.sleep(1)
        self.assertEqual((self.eq.volume(SINK)[0], self.eq.volume(eq.SINK_NAME)[0]), (36, 100))

    def test_stop_removes_it(self):
        self.eq.apply([0.0] * 10)
        self.eq.process.stop()
        time.sleep(0.5)
        self.assertNotIn(eq.SINK_NAME, self.eq._sinks())


if __name__ == "__main__":
    unittest.main()
