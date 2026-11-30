import threading
import time
import unittest

from g560_lights import config, engine


class FakeSpeakers:
    def __init__(self):
        self.is_open = False
        self.replugged = False
        self.frames, self.breathes, self.cycles, self.offs = [], [], [], 0
        self.saved, self.levels_set = [], []
        self.level = 100  # the speakers' own brightness
        self.lights_reset = False  # the speakers changed their lights by themselves
        self.fail = None
        self.lock = threading.Lock()

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def invalidate(self):
        pass

    def was_replugged(self):
        return self.replugged

    def drain(self):
        pass

    def verify(self):
        reset, self.lights_reset = self.lights_reset, False
        return not reset

    def speaker_brightness(self):
        return self.level

    def set_speaker_brightness(self, level):
        if self.fail:
            raise engine.DeviceError(self.fail)
        self.levels_set.append(level)
        self.level = level

    def set_static(self, colors, persist=False):
        with self.lock:
            self.frames.append((time.monotonic(), list(colors)))
            if persist:
                self.saved.append(("static", list(colors)))

    def set_breathe(self, colors, rate, brightness=100, persist=False):
        with self.lock:
            self.breathes.append((time.monotonic(), list(colors), rate, brightness))
            if persist:
                self.saved.append(("breathe", rate))

    def set_cycle(self, rate, brightness=100, persist=False):
        with self.lock:
            self.cycles.append((time.monotonic(), rate, brightness))
            if persist:
                self.saved.append(("cycle", rate))

    def set_factory_look(self, persist=False):
        if persist:
            self.saved.append(("rainbow",))

    def set_disabled(self, persist=False):
        if persist:
            self.saved.append(("off",))

    def set_off(self):
        self.offs += 1


def run_engine(state, drive, seconds):
    dev = FakeSpeakers()
    eng = engine.Engine(device=dev)
    eng.start(state)
    start = time.monotonic()
    drive(eng, state)
    time.sleep(max(0, seconds - (time.monotonic() - start)))
    eng.stop()
    return dev


class AwayTests(unittest.TestCase):
    def test_speakers_that_wake_up_get_their_lighting_back(self):
        from g560_lights import device

        class Sleepy(FakeSpeakers):
            asleep = True

            def open(self):
                if self.asleep:
                    raise device.NoDevice(device.AWAY)
                super().open()

        dev, statuses = Sleepy(), []
        eng = engine.Engine(device=dev, on_status=lambda ok, m: statuses.append((ok, m)))
        state = config.State(effect="static", zone_colors=[(1, 2, 3)] * 4)
        eng.start(state)
        time.sleep(0.5)
        self.assertIn((False, device.AWAY), statuses)  # says so, calmly
        self.assertEqual(dev.frames, [])
        dev.asleep = False  # they wake up
        time.sleep(engine.RETRY_SECONDS + 1.0)
        eng.stop()
        self.assertEqual(dev.frames[-1][1], [(1, 2, 3)] * 4)
        self.assertEqual(statuses[-1], (True, ""))


class EngineTests(unittest.TestCase):
    def test_software_frames_are_paced_even_when_the_ui_hammers_updates(self):
        state = config.State(effect="wave")

        def hammer(eng, st):
            end = time.monotonic() + 1.0
            while time.monotonic() < end:  # a slider dragged fast: ~500 updates a second
                st.brightness = 50 + int(time.monotonic() * 1000) % 50
                eng.update(st)
                time.sleep(0.002)

        dev = run_engine(state, hammer, 1.2)
        sent = len(dev.frames)
        self.assertLessEqual(sent, engine.FPS * 1.2 + 4, "frames sent: %d" % sent)
        self.assertGreaterEqual(sent, engine.FPS * 1.2 * 0.7)

    def test_preview_shows_the_frame_that_was_sent_to_the_speakers(self):
        state = config.State(effect="wave", speed=70)
        mismatches, checks = [], []

        def watch(eng, st):
            time.sleep(0.5)
            for _ in range(30):
                preview = eng.preview(st)
                recent = [f[1] for f in eng.device.frames[-3:]]  # the newest frames (another may land meanwhile)
                checks.append(preview in recent)
                time.sleep(0.037)

        dev = FakeSpeakers()
        eng = engine.Engine(device=dev)
        eng.start(state)
        watch(eng, state)
        eng.stop()
        self.assertTrue(all(checks), "the preview drifted from what the speakers were sent: %d/%d matched" % (sum(checks), len(checks)))

    def test_preview_of_a_stopped_or_unconnected_engine_still_animates(self):
        eng = engine.Engine(device=FakeSpeakers())  # never started: nothing has been sent
        st = config.State(effect="wave", speed=70)
        first = eng.preview(st)
        time.sleep(0.2)
        self.assertNotEqual(first, eng.preview(st))

    def test_replugged_speakers_get_everything_resent(self):
        # Speakers that re-enumerate (reconnect, wake from standby) lose their lights; a static
        # colour or hardware effect writes nothing more, so only a replug check can notice.
        for effect in ("static", "breathe"):
            state = config.State(effect=effect, zone_colors=[(1, 0, 0), (0, 2, 0), (0, 0, 3), (4, 4, 4)])
            seen = {}

            def replug(eng, st):
                time.sleep(0.3)
                seen["before"] = len(eng.device.frames) + len(eng.device.breathes)
                eng.device.replugged = True
                time.sleep(1.8)

            with self.subTest(effect=effect):
                dev = run_engine(state, replug, 2.2)
                self.assertGreater(len(dev.frames) + len(dev.breathes), seen["before"])

    def test_breathe_is_not_restarted_on_every_slider_step(self):
        state = config.State(effect="breathe", zone_colors=[(1, 0, 0), (0, 2, 0), (0, 0, 3), (4, 4, 4)])

        def drag(eng, st):
            time.sleep(0.1)
            for v in range(1, 61):  # 60 brightness steps over ~0.9 s
                st.brightness = v
                eng.update(st)
                time.sleep(0.015)
            time.sleep(0.8)

        dev = run_engine(state, drag, 2.0)
        self.assertLessEqual(len(dev.breathes), 6, "re-sent %d times" % len(dev.breathes))
        self.assertEqual(dev.breathes[-1][3], 60, "the last value must always arrive")
        self.assertEqual(dev.breathes[-1][1], state.zone_colors, "per-light colors are sent")

    def test_spectrum_final_speed_arrives_after_a_drag(self):
        state = config.State(effect="cycle")

        def drag(eng, st):
            time.sleep(0.1)
            for v in range(10, 91, 4):
                st.speed = v
                eng.update(st)
                time.sleep(0.01)
            time.sleep(0.8)

        dev = run_engine(state, drag, 1.6)
        from g560_lights import effects
        self.assertLessEqual(len(dev.cycles), 4)
        self.assertEqual(dev.cycles[-1][1], effects.rate_ms(90))

    def test_static_applies_immediately(self):
        state = config.State(effect="static")

        def change(eng, st):
            time.sleep(0.15)
            st.zone_colors = [(9, 9, 9)] * 4
            eng.update(st)
            time.sleep(0.15)

        dev = run_engine(state, change, 0.5)
        self.assertEqual(dev.frames[-1][1], [(9, 9, 9)] * 4)

    def test_power_off_turns_lights_off(self):
        state = config.State(effect="wave")

        def off(eng, st):
            time.sleep(0.2)
            st.power = False
            eng.update(st)
            time.sleep(0.2)

        dev = run_engine(state, off, 0.6)
        self.assertGreaterEqual(dev.offs, 1)


class SpeakerFeatureTests(unittest.TestCase):
    def run_until(self, state, drive, seconds=0.6):
        dev = FakeSpeakers()
        levels = []
        eng = engine.Engine(device=dev, on_speaker_level=levels.append)
        eng.start(state)
        try:
            time.sleep(0.15)
            out = drive(eng, dev)
            time.sleep(seconds)
        finally:
            eng.stop()
        return dev, levels, out

    def test_lights_the_speakers_reset_are_put_back(self):
        def reset(eng, dev):
            before = len(dev.breathes)
            dev.lights_reset = True
            return before

        dev, _, before = self.run_until(config.State(effect="breathe"), reset, engine.VERIFY_SECONDS + 1.2)
        self.assertGreater(len(dev.breathes), before)

    def test_unchanged_lights_are_left_alone(self):
        dev, _, before = self.run_until(config.State(effect="breathe"), lambda eng, dev: len(dev.breathes),
                                        engine.VERIFY_SECONDS + 1.2)
        self.assertEqual(len(dev.breathes), before)  # resending would restart the breathing

    def test_the_g_button_level_is_reported_and_dims_the_preview(self):
        st = config.State(effect="static", zone_colors=[(200, 100, 40)] * 4)

        def press(eng, dev):
            dev.level = 50
            eng.update(st)

        dev, levels, _ = self.run_until(st, press)
        self.assertEqual(levels, [100, 50])

    def test_preview_follows_the_speakers_level(self):
        eng = engine.Engine(device=FakeSpeakers())
        st = config.State(effect="static", zone_colors=[(200, 100, 40)] * 4)
        eng._speaker_level = 50
        self.assertEqual(eng.preview(st)[0], (100, 50, 20))

    def test_setting_the_speakers_level(self):
        results = []
        dev, levels, _ = self.run_until(config.State(), lambda eng, dev: eng.set_speaker_level(25, lambda *r: results.append(r)))
        self.assertEqual((dev.levels_set, results, levels[-1]), ([25], [(True, "")], 25))

    def test_saving_each_start_up_look(self):
        for look, state, want in (
                ("off", config.State(effect="wave"), ("off",)),
                ("rainbow", config.State(effect="wave"), ("rainbow",)),
                ("current", config.State(effect="cycle", speed=50), ("cycle", None)),
                ("current", config.State(effect="static", zone_colors=[(5, 6, 7)] * 4), ("static", [(5, 6, 7)] * 4)),
                ("current", config.State(effect="breathe", power=False), ("off",))):
            with self.subTest(look=look, effect=state.effect):
                results = []
                dev, _, _ = self.run_until(state, lambda eng, dev: eng.save_startup(look, state, lambda *r: results.append(r)))
                self.assertEqual(results, [(True, "")])
                self.assertEqual(len(dev.saved), 1)
                self.assertEqual([v for v, w in zip(dev.saved[0], want) if w is not None],
                                 [w for w in want if w is not None])

    def test_saving_brings_the_live_lighting_back(self):
        state = config.State(effect="cycle")
        dev, _, before = self.run_until(state, lambda eng, dev: (len(dev.cycles), eng.save_startup("off", state))[0])
        self.assertGreater(len(dev.cycles), before)

    def test_an_app_animated_effect_cannot_be_saved(self):
        results = []
        state = config.State(effect="wave")
        dev, _, _ = self.run_until(state, lambda eng, dev: eng.save_startup("current", state, lambda *r: results.append(r)))
        self.assertEqual(dev.saved, [])
        self.assertFalse(results[0][0])

    def test_requests_fail_cleanly_without_speakers(self):
        results = []
        dev = FakeSpeakers()

        def no_device():
            raise engine.DeviceError("No G560 speakers found.")

        dev.open = no_device
        eng = engine.Engine(device=dev)
        eng.start(config.State())
        eng.set_speaker_level(50, lambda *r: results.append(r))
        time.sleep(0.4)
        eng.stop()
        self.assertEqual(results, [(False, "No G560 speakers found.")])


if __name__ == "__main__":
    unittest.main()
