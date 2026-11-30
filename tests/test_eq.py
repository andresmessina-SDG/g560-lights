import json
import unittest

from g560_lights import config, eq

G560 = "alsa_output.usb-Logitech_G560_Gaming_Speaker-00.analog-stereo"
OTHER = "alsa_output.pci-hdmi"


class FakeProcess:
    """Stands in for the filter process: starting it creates the sink and its output stream."""

    def __init__(self):
        self.audio = None
        self.running_on = None
        self.starts = 0
        self.text = ""

    def master(self):
        return self.running_on

    def graph(self):
        return eq.GRAPH if self.running_on else None

    def start(self, master, text):
        self.stop()
        self.running_on, self.text = master, text
        self.starts += 1
        self.audio.add_sink(eq.SINK_NAME, "G560 EQ")
        self.audio.inputs.append(["900", self.audio.idx(master), eq.OUTPUT_NAME])

    def stop(self):
        if self.running_on:
            self.running_on = None
            self.audio.drop_sink(eq.SINK_NAME)
            self.audio.inputs = [i for i in self.audio.inputs if i[2] != eq.OUTPUT_NAME]


class FakeAudio:
    """Just enough of `pactl` / `pw-cli` to follow what PipeWireEq does, including speakers vanishing."""

    def __init__(self, g560=True):
        self.sinks = {}  # name -> (index, description)
        self.next = 10
        self.volume, self.calls = {}, []
        self.process = FakeProcess()
        self.process.audio = self
        self.add_sink(OTHER, "HDMI")
        if g560:
            self.add_sink(G560, "G560 Gaming Speaker")
        self.default = G560 if g560 else OTHER
        self.inputs = [["100", self.idx(self.default), "app"], ["101", self.idx(self.default), "app"]]

    def eq(self, **kw):
        return eq.PipeWireEq(run=self, process=self.process, **kw)

    def add_sink(self, name, description=""):
        self.sinks[name] = (self.next, description)
        self.next += 1

    def drop_sink(self, name):
        index = self.sinks.pop(name)[0]
        for i in self.inputs:
            if i[1] == index:
                i[1] = self.idx(OTHER)

    def idx(self, name):
        return self.sinks[name][0]

    def vanish_speakers(self):
        self.drop_sink(G560)
        self.process.stop()
        self.default = OTHER

    def return_speakers(self):
        self.add_sink(G560, "G560 Gaming Speaker")

    def on(self, sink):
        return sorted(i[0] for i in self.inputs if i[1] == self.idx(sink) and i[2] == "app")

    def __call__(self, *command):
        self.calls.append(command)
        if command[:4] == ("pactl", "-f", "json", "list"):
            if command[4] == "sinks":
                return json.dumps([{"name": n, "index": i, "description": d} for n, (i, d) in self.sinks.items()])
            return json.dumps([{"index": int(i), "sink": s, "properties": {"node.name": n}} for i, s, n in self.inputs])
        tool, cmd, args = command[0], command[1], command[2:]
        if tool == "pw-cli" and cmd == "set-param":
            return ""
        if cmd == "get-default-sink":
            return self.default + "\n"
        if cmd == "set-default-sink":
            self.default = args[0]
        elif cmd == "move-sink-input":
            next(i for i in self.inputs if i[0] == args[0])[1] = self.idx(args[1])
        elif cmd == "get-sink-volume":
            v = self.volume.get(args[0], 100)
            return "Volume: front-left: 26000 /  %d%% / -12 dB\n" % v
        elif cmd == "get-sink-mute":
            return "Mute: no\n"
        elif cmd == "set-sink-volume":
            self.volume[args[0]] = int(args[1].rstrip("%"))
        elif cmd != "set-sink-mute":
            raise AssertionError("unexpected call %r" % (command,))
        return ""


class CurveTests(unittest.TestCase):
    def test_flat_changes_nothing(self):
        p = eq.params(eq.PRESETS["Flat"])
        self.assertEqual(p["level:Mult"], 1.0)
        self.assertEqual({v for k, v in p.items() if k != "level:Mult"}, {0.0})

    def test_no_preset_can_boost_past_0_db(self):
        for name, gains in eq.PRESETS.items():
            for bass in (0.0, 6.0, 12.0):
                peak = max(eq.response(gains, eq.PEAK_FREQS, bass))
                self.assertLessEqual(peak + eq.master_gain(gains, bass=bass), 1e-9, (name, bass))

    def test_overlapping_boosts_add_up_and_get_headroom_for_the_sum(self):
        # Measured on PipeWire: "Bass boost" (sliders 8, 7, 5, 3, 1) peaks at +9.6 dB near 63 Hz.
        bass_boost = eq.PRESETS["Bass boost"]
        self.assertAlmostEqual(eq.response(bass_boost, [63])[0], 9.6, delta=0.1)
        self.assertEqual(eq.headroom(bass_boost), -9.6)

    def test_cuts_do_not_lower_the_level(self):
        self.assertEqual(eq.master_gain(eq.PRESETS["Less bass"]), 0.0)

    def test_bass_boost_gets_its_own_headroom(self):
        self.assertEqual(eq.headroom([0] * 10, bass=8), -8)
        both = eq.headroom([6, 0, 0, 0, 0, 0, 0, 0, 0, 0], bass=4)
        self.assertLess(both, -6)  # the shelf stacks on the 31 Hz boost
        self.assertLessEqual(max(eq.response([6] + [0] * 9, eq.PEAK_FREQS, 4)) + both, 0)
        self.assertEqual(eq.params([0] * 10, bass=40)["bass:Gain"], eq.BASS_MAX_DB)

    def test_config_names_the_speakers_and_never_falls_back(self):
        text = eq.filter_config(G560, eq.params(eq.PRESETS["Rock"], bass=3))
        self.assertIn('"target.object": "%s"' % G560, text)
        self.assertIn('"node.dont-fallback": true', text)
        self.assertIn('"node.linger": true', text)  # waits for unplugged speakers instead of giving up

    def test_one_band_reaches_its_slider_at_its_centre(self):
        got = eq.response([0, 0, 6, 0, 0, 0, 0, 0, 0, 0], [125, 1000])
        self.assertAlmostEqual(got[0], 6, places=6)
        self.assertAlmostEqual(got[1], 0, delta=0.1)

    def test_bands_fade_out_beyond_the_ends(self):
        # A peaking band falls back towards 0 dB away from its centre, also past the last slider.
        got = eq.response([0] * 9 + [7], [16000, 20000])
        self.assertAlmostEqual(got[0], 7, places=6)
        self.assertLess(got[1], 5)

    def test_every_preset_is_valid(self):
        for name, gains in eq.PRESETS.items():
            self.assertEqual(len(gains), len(eq.UI_BANDS), name)
            self.assertTrue(all(-eq.MAX_DB <= g <= eq.MAX_DB for g in gains), name)
        self.assertEqual(eq.matching_preset(eq.PRESETS["Loudness"]), "Loudness")
        self.assertIsNone(eq.matching_preset([1] * 10))

    def test_loudness_boosts_both_ends(self):
        g = eq.PRESETS["Loudness"]
        self.assertGreater(g[0], g[5])
        self.assertGreater(g[-1], g[5])

    def test_out_of_range_gains_are_clamped(self):
        self.assertEqual(eq.clamp_gains([50, -50]), (12.0, -12.0))


class FlowTests(unittest.TestCase):
    def test_apply_starts_the_filter_and_moves_streams(self):
        a = FakeAudio()
        a.eq().apply(eq.PRESETS["Loudness"])
        self.assertEqual(a.default, eq.SINK_NAME)
        self.assertEqual(a.on(eq.SINK_NAME), ["100", "101"])

    def test_the_filter_volume_is_left_to_the_system(self):
        a = FakeAudio()
        e = a.eq()
        e.apply(eq.PRESETS["Flat"])
        e.apply(eq.PRESETS["Flat"], rebuild=True)
        self.assertEqual([c for c in a.calls if c[1] in ("set-sink-volume", "set-sink-mute")], [])

    def test_volume_is_the_one_the_keys_change(self):
        a = FakeAudio()
        e = a.eq()
        e.set_volume(70)  # equalizer off: the speakers
        self.assertEqual(a.volume, {G560: 70})
        self.assertIsNone(e.speaker_limit())
        e.apply(eq.PRESETS["Flat"])
        e.set_volume(30)  # equalizer on: its output, as the keys do
        self.assertEqual(a.volume, {G560: 70, eq.SINK_NAME: 30})
        self.assertEqual(e.volume(), (30, False))
        self.assertEqual(e.speaker_limit(), 70)
        a.volume[G560] = 100
        self.assertIsNone(e.speaker_limit())

    def test_a_settings_change_is_sent_live_without_restarting(self):
        a = FakeAudio()
        e = a.eq()
        e.apply(eq.PRESETS["Flat"])
        a.default = OTHER  # the user switched to their headset
        e.apply(eq.PRESETS["Rock"])
        self.assertEqual(a.process.starts, 1)
        self.assertEqual(a.default, OTHER)  # and a slider move does not steal it back
        self.assertEqual(a.calls[-1][:3], ("pw-cli", "set-param", eq.SINK_NAME))
        self.assertIn('"band0:Gain" 5.0', a.calls[-1][4])

    def test_remove_restores_speakers(self):
        a = FakeAudio()
        e = a.eq()
        e.apply(eq.PRESETS["Flat"])
        e.remove()
        self.assertFalse(e.is_active())
        self.assertEqual(a.default, G560)
        self.assertEqual(a.on(G560), ["100", "101"])

    def test_remove_leaves_another_default_alone(self):
        a = FakeAudio()
        e = a.eq()
        e.apply(eq.PRESETS["Flat"])
        a.default = OTHER
        e.remove()
        self.assertEqual(a.default, OTHER)

    def test_remove_when_inactive_does_nothing(self):
        a = FakeAudio()
        a.eq().remove()
        self.assertEqual(a.calls, [])

    def test_no_speakers(self):
        a = FakeAudio(g560=False)
        with self.assertRaises(eq.EqError):
            a.eq().apply(eq.PRESETS["Flat"])

    def test_bluetooth_speakers_are_found_by_their_description(self):
        a = FakeAudio(g560=False)
        a.add_sink("bluez_output.10_94.1", "G560 Gaming Speaker")
        self.assertEqual(a.eq().find_master(), "bluez_output.10_94.1")
        a.add_sink(G560, "G560 Gaming Speaker")
        self.assertEqual(a.eq().find_master(), G560)  # USB wins

    def test_default_sink_untouched_when_not_managed(self):
        a = FakeAudio()
        a.eq(manage_default=False).apply(eq.PRESETS["Flat"])
        self.assertEqual(a.default, G560)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.a = FakeAudio()
        self.e = self.a.eq()

    def test_healthy_only_while_connected(self):
        self.assertFalse(self.e.healthy())
        self.e.apply(eq.PRESETS["Loudness"])
        self.assertTrue(self.e.healthy())
        self.a.vanish_speakers()
        self.assertFalse(self.e.healthy())

    def test_apps_are_brought_back_after_the_speakers_return(self):
        self.e.apply(eq.PRESETS["Loudness"])
        self.e.note_routed()
        self.a.vanish_speakers()
        with self.assertRaises(eq.EqError):
            self.e.apply(eq.PRESETS["Loudness"])
        self.a.return_speakers()
        self.e.apply(eq.PRESETS["Loudness"])
        self.assertTrue(self.e.healthy())
        self.assertEqual(self.a.on(eq.SINK_NAME), ["100", "101"])

    def test_no_filter_process_is_left_when_the_speakers_are_gone(self):
        for action in (lambda e: e.apply(eq.PRESETS["Flat"]), lambda e: e.reset_audio()):
            a = FakeAudio()
            e = a.eq()
            e.apply(eq.PRESETS["Flat"])
            a.drop_sink(G560)
            with self.assertRaises(eq.EqError):
                action(e)
            self.assertFalse(e.is_active())

    def test_reset_audio_puts_everything_back_on_the_speakers(self):
        self.e.apply(eq.PRESETS["Loudness"])
        self.a(*("pactl", "move-sink-input", "101", OTHER))
        master, moved = self.e.reset_audio()
        self.assertEqual((master, moved), (G560, 2))
        self.assertFalse(self.e.is_active())
        self.assertEqual(self.a.default, G560)
        self.assertEqual(self.a.on(G560), ["100", "101"])


class VolumeCapTests(unittest.TestCase):
    """Speakers and equalizer volumes multiply: moving the loudness between them must never be louder."""

    def running(self, speakers, ours):
        a = FakeAudio()
        e = a.eq()
        e.apply([0.0] * 10)
        a.volume.update({G560: speakers, eq.SINK_NAME: ours})
        a.calls.clear()
        return a, e

    @staticmethod
    def volume_writes(a):
        return [(c[2], c[3]) for c in a.calls if c[1] == "set-sink-volume"]

    def test_removing_the_cap_lowers_the_equalizer_before_raising_the_speakers(self):
        a, e = self.running(speakers=40, ours=91)
        e.remove_cap()
        self.assertEqual(self.volume_writes(a), [(eq.SINK_NAME, "36%"), (G560, "100%")])
        self.assertIsNone(e.speaker_limit())

    def test_removing_the_cap_does_nothing_without_one(self):
        a, e = self.running(speakers=100, ours=50)
        e.remove_cap()
        e.process.stop()
        e.remove_cap()  # equalizer off
        self.assertEqual(self.volume_writes(a), [])

    def test_turning_the_equalizer_off_hands_its_loudness_to_the_speakers_first(self):
        a, e = self.running(speakers=100, ours=40)
        e.remove()
        self.assertEqual(self.volume_writes(a), [(G560, "40%"), (eq.SINK_NAME, "100%")])
        first_move = next(i for i, c in enumerate(a.calls) if c[1] in ("set-default-sink", "move-sink-input"))
        lowered = next(i for i, c in enumerate(a.calls) if c[1:3] == ("set-sink-volume", G560))
        self.assertLess(lowered, first_move)

    def test_reset_audio_keeps_the_loudness_too(self):
        a, e = self.running(speakers=100, ours=30)
        e.reset_audio()
        self.assertEqual(a.volume[G560], 30)

    def test_a_rebuild_holds_the_speakers_down_while_there_is_no_filter(self):
        a, e = self.running(speakers=100, ours=40)
        seen = []
        start = e.process.start
        e.process.start = lambda *args: (seen.append(a.volume[G560]), start(*args))
        e.apply([0.0] * 10, rebuild=True)
        self.assertEqual(seen, [40])
        self.assertEqual((a.volume[G560], a.volume[eq.SINK_NAME]), (100, 40))


class FakeEq:
    """A scripted stand-in for PipeWireEq, to test EqService decisions."""

    def __init__(self):
        self.sid = "100"
        self.is_healthy = False
        self.applied = []
        self.removed = 0
        self.active = False
        self.fail = None

    def server_id(self):
        return self.sid

    def healthy(self):
        return self.is_healthy

    def is_active(self):
        return self.active

    def note_routed(self):
        pass

    def apply(self, gains, preamp=0.0, bass=0.0, rebuild=False, loud=(0.0, 0.0), volume_db=0.0):
        if self.fail:
            raise eq.EqError(self.fail)
        self.applied.append((tuple(gains), preamp))
        self.is_healthy = self.active = True

    def remove(self):
        self.removed += 1
        self.is_healthy = self.active = False

    levels = (-20.0, 0.0)  # (equalizer, speakers) volume in dB

    def levels_db(self):
        return self.levels


class ServiceLogicTests(unittest.TestCase):
    GAINS = tuple(eq.PRESETS["Loudness"])

    def make(self):
        self.fake = FakeEq()
        self.statuses, self.gave_up = [], []
        self.t = 0.0
        svc = eq.EqService(on_status=lambda ok, m: self.statuses.append((ok, m)), eq=self.fake,
                           on_crash_loop=self.gave_up.append, now=lambda: self.t)
        svc.set(True, self.GAINS, 0.0)
        return svc

    def cycle(self, svc):
        """One pass of the worker loop, without the thread or the wait."""
        with svc._lock:
            enabled, gains, preamp, bass = svc._want
            force, svc._force = svc._force, False
        try:
            if enabled:
                if not svc._tripped:
                    svc._ensure(gains, preamp, bass, force)
            elif svc._applied is not None or svc.eq.is_active():
                svc.eq.remove()
                svc._applied = None
            svc._report(True)
        except eq.EqError as e:
            svc._applied = None
            if "connection" in str(e).lower():
                svc._down = True
            svc._report(False, svc.friendly(str(e)))

    def test_applies_once_then_leaves_a_healthy_filter_alone(self):
        svc = self.make()
        self.cycle(svc)
        self.cycle(svc)
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 1)

    def test_rebuilds_a_filter_that_went_missing(self):
        svc = self.make()
        self.cycle(svc)
        self.fake.is_healthy = False  # e.g. the speakers came back after a USB drop
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 2)

    def test_manual_reconnect_rebuilds_even_a_healthy_filter(self):
        svc = self.make()
        self.cycle(svc)
        svc.reconnect()
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 2)

    def test_changed_settings_are_applied(self):
        svc = self.make()
        self.cycle(svc)
        svc.set(True, eq.PRESETS["Rock"], 2.0)
        self.cycle(svc)
        self.assertEqual(self.fake.applied[-1], (tuple(float(g) for g in eq.PRESETS["Rock"]), 2.0))

    def test_one_audio_server_restart_is_recovered_from(self):
        svc = self.make()
        self.cycle(svc)
        self.fake.sid, self.fake.is_healthy = "200", False  # the server restarted: new pid, filter gone
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 2)
        self.assertEqual(self.gave_up, [])

    def test_repeated_restarts_switch_the_eq_off_instead_of_looping(self):
        svc = self.make()
        self.cycle(svc)
        for sid in ("200", "300"):  # the EQ keeps taking the audio server down
            self.t += 5
            self.fake.sid, self.fake.is_healthy = sid, False
            self.cycle(svc)
        self.assertEqual(len(self.gave_up), 1)
        self.assertIn("switched off", self.gave_up[0])
        applied = len(self.fake.applied)
        self.t += 5
        self.fake.sid = "400"
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), applied, "must not rebuild again after giving up")

    def test_restarts_far_apart_do_not_count_as_a_loop(self):
        svc = self.make()
        self.cycle(svc)
        for sid in ("200", "300", "400"):
            self.t += 600  # ten minutes apart
            self.fake.sid, self.fake.is_healthy = sid, False
            self.cycle(svc)
        self.assertEqual(self.gave_up, [])

    def test_turning_it_on_again_clears_the_give_up_state(self):
        svc = self.make()
        self.cycle(svc)
        for sid in ("200", "300"):
            self.t += 5
            self.fake.sid, self.fake.is_healthy = sid, False
            self.cycle(svc)
        svc.set(False, self.GAINS)
        self.cycle(svc)
        svc.set(True, self.GAINS)
        self.cycle(svc)
        self.assertTrue(self.fake.is_healthy)

    def test_a_dropped_connection_counts_as_a_restart_when_it_returns(self):
        svc = self.make()
        self.fake.sid = None  # no pid file to read: detect by the connection dropping
        self.cycle(svc)
        self.fake.fail = "Connection failure: Connection terminated"
        self.fake.is_healthy = False
        self.cycle(svc)
        self.assertEqual(self.statuses[-1][0], False)
        self.assertIn("restarted", self.statuses[-1][1])  # a friendly message, not the raw error
        self.fake.fail = None
        self.t += 5
        self.cycle(svc)
        self.assertTrue(self.statuses[-1][0])
        self.assertEqual(len(svc._restarts), 1)

    def test_speaker_loss_message_is_friendly_and_says_it_will_recover(self):
        msg = eq.EqService.friendly("G560 audio output not found. Is the USB cable plugged in?")
        self.assertIn("comes back by itself", msg)

    def test_disabling_removes_the_filter(self):
        svc = self.make()
        self.cycle(svc)
        svc.set(False, self.GAINS)
        self.cycle(svc)
        self.assertEqual(self.fake.removed, 1)


class LoudnessTests(unittest.TestCase):
    def test_nothing_added_at_full_volume(self):
        self.assertEqual(eq.loudness(0.0), (0.0, 0.0))
        self.assertEqual(eq.loudness(eq.LOUD_FROM_DB), (0.0, 0.0))

    def test_more_bass_than_treble_as_the_volume_goes_down_and_capped(self):
        bass, treble = eq.loudness(-31.0)  # 21 dB below where it starts
        self.assertEqual((bass, treble), (4.0, 1.0))
        self.assertEqual(eq.loudness(-200.0), (eq.LOUD_BASS_MAX, eq.LOUD_TREBLE_MAX))

    def test_boost_covered_by_the_lowered_volume_needs_no_headroom(self):
        loud = eq.loudness(-40.0)
        self.assertEqual(eq.master_gain([0] * 10, loud=loud, volume_db=-40.0), 0.0)

    def test_boost_the_volume_does_not_cover_is_taken_back(self):
        # the speakers turned down instead of the equalizer: the boost itself must not clip
        loud = (8.0, 0.0)
        self.assertLessEqual(eq.master_gain([0] * 10, loud=loud, volume_db=0.0), -7.9)
        peak = max(eq.response([0] * 10, eq.PEAK_FREQS, loud=loud))
        self.assertLessEqual(peak + eq.master_gain([0] * 10, loud=loud, volume_db=0.0), 1e-9)

    def test_the_filter_gets_the_loudness_controls(self):
        p = eq.params([0] * 10, loud=(4.0, 1.0), volume_db=-30.0)
        self.assertEqual((p["loud_low:Gain"], p["loud_high:Gain"]), (4.0, 1.0))
        text = eq.filter_config("x", p)
        self.assertIn('"label": "bq_highshelf"', text)

    def test_an_older_running_filter_is_rebuilt(self):
        class OldProcess:
            def master(self):
                return "spk"

            def graph(self):
                return None  # started by a version before the loudness filters

        e = eq.PipeWireEq(master="spk", process=OldProcess(), run=lambda *a: "[]")
        self.assertFalse(e.healthy())


class LoudnessServiceTests(unittest.TestCase):
    GAINS = ServiceLogicTests.GAINS
    make, cycle = ServiceLogicTests.make, ServiceLogicTests.cycle

    def test_volume_change_resends_with_loudness_on(self):
        svc = self.make()
        svc.set(True, self.GAINS, 0.0, loudness=True)
        self.fake.levels = (-20.0, 0.0)
        self.cycle(svc)
        self.fake.levels = (-40.0, 0.0)  # volume key down
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 2)

    def test_volume_change_ignored_with_loudness_off(self):
        svc = self.make()
        self.cycle(svc)
        self.fake.levels = (-40.0, 0.0)
        self.cycle(svc)
        self.assertEqual(len(self.fake.applied), 1)


class ServiceTests(unittest.TestCase):
    def test_config_roundtrip(self):
        s = config.State(eq_enabled=True, eq_gains=[1.5] * 10)
        back = config.State.from_dict(s.to_dict())
        self.assertTrue(back.eq_enabled)
        self.assertEqual(back.eq_gains, [1.5] * 10)

    def test_bad_eq_config_falls_back(self):
        for bad in ({"eq": "x"}, {"eq": {"gains": [1, 2]}}, {"eq": {"gains": "abc"}}, {"eq": {"enabled": 1, "gains": [99] * 10}}):
            s = config.State.from_dict(bad)
            self.assertEqual(len(s.eq_gains), 10)
            self.assertTrue(all(-12 <= g <= 12 for g in s.eq_gains))


class PreampTests(unittest.TestCase):
    def test_preamp_adds_to_the_automatic_headroom_both_ways(self):
        gains = eq.PRESETS["Bass boost"]
        base = eq.master_gain(gains)
        self.assertAlmostEqual(eq.master_gain(gains, 4.0), base + 4.0)
        self.assertAlmostEqual(eq.master_gain(gains, -6.5), base - 6.5)

    def test_preamp_can_cancel_the_headroom(self):
        gains = eq.PRESETS["Loudness"]
        self.assertAlmostEqual(eq.master_gain(gains, -eq.headroom(gains)), 0.0)

    def test_preamp_is_clamped(self):
        self.assertAlmostEqual(eq.master_gain(eq.PRESETS["Flat"], 99), eq.PREAMP_DB)
        self.assertAlmostEqual(eq.master_gain(eq.PRESETS["Flat"], -99), -eq.PREAMP_DB)

    def test_preamp_reaches_the_filter(self):
        a = FakeAudio()
        a.eq().apply(eq.PRESETS["Flat"], preamp=-6.0)
        self.assertIn('"Mult": %s' % round(10 ** (-6 / 20), 5), a.process.text)

    def test_preamp_roundtrips_and_bad_values_are_ignored(self):
        s = config.State(eq_preamp=-4.5)
        self.assertEqual(config.State.from_dict(s.to_dict()).eq_preamp, -4.5)
        for bad in ("loud", None, 500, -500):
            got = config.State.from_dict({"eq": {"preamp": bad}}).eq_preamp
            self.assertTrue(-12 <= got <= 12)


class PerEffectColorTests(unittest.TestCase):
    def test_each_effect_remembers_its_own_colors(self):
        s = config.State()  # static, cyan
        s.zone_colors = [(10, 20, 30)] * 4
        s.switch_effect("candle")
        self.assertEqual(s.zone_colors, [(255, 110, 20)] * 4)  # candle's own default, not static's color
        s.zone_colors = [(200, 0, 0)] * 4
        s.switch_effect("static")
        self.assertEqual(s.zone_colors, [(10, 20, 30)] * 4)  # static kept its color
        s.switch_effect("candle")
        self.assertEqual(s.zone_colors, [(200, 0, 0)] * 4)

    def test_per_light_choice_and_second_color_are_remembered_per_effect(self):
        s = config.State()
        s.sync = False
        s.zone_colors = [(1, 0, 0), (2, 0, 0), (3, 0, 0), (4, 0, 0)]
        s.switch_effect("fade")
        self.assertTrue(s.sync)  # a fresh effect starts on "All"
        s.colors[1] = (9, 9, 9)
        s.switch_effect("static")
        self.assertFalse(s.sync)
        self.assertEqual(s.zone_colors[3], (4, 0, 0))
        s.switch_effect("fade")
        self.assertEqual(s.colors[1], (9, 9, 9))

    def test_colorless_effects_do_not_disturb_the_colors(self):
        s = config.State()
        s.zone_colors = [(5, 6, 7)] * 4
        s.switch_effect("wave")
        s.switch_effect("cycle")
        s.switch_effect("static")
        self.assertEqual(s.zone_colors, [(5, 6, 7)] * 4)

    def test_survives_saving_and_loading(self):
        s = config.State()
        s.zone_colors = [(10, 20, 30)] * 4
        s.switch_effect("audio")
        s.zone_colors = [(50, 60, 70)] * 4
        s.audio_blend = True
        back = config.State.from_dict(s.to_dict())
        self.assertEqual(back.effect, "audio")
        self.assertEqual(back.zone_colors, [(50, 60, 70)] * 4)
        back.switch_effect("static")
        self.assertEqual(back.zone_colors, [(10, 20, 30)] * 4)

    def test_copy_does_not_share_palettes(self):
        s = config.State()
        s.switch_effect("candle")
        s.switch_effect("static")
        c = s.copy()
        c.palettes["candle"]["zone_colors"][0] = (0, 0, 0)
        self.assertEqual(s.palettes["candle"]["zone_colors"][0], (255, 110, 20))

    def test_old_config_without_palettes_keeps_current_colors(self):
        s = config.State.from_dict({"effect": "static", "zone_colors": ["112233"] * 4, "colors": ["112233", "445566"]})
        self.assertEqual(s.zone_colors, [(0x11, 0x22, 0x33)] * 4)
        s.switch_effect("candle")
        self.assertEqual(s.zone_colors, [(255, 110, 20)] * 4)

    def test_garbage_palettes_are_ignored(self):
        for bad in ("x", {"static": "y"}, {"nope": {}}, {"static": {"zone_colors": ["zz"] * 4, "second": "000000", "sync": True}}):
            s = config.State.from_dict({"palettes": bad})
            self.assertEqual(s.effect, "static")


class CustomProfileTests(unittest.TestCase):
    def test_roundtrip_through_the_config_file(self):
        s = config.State(eq_profiles={"Night": {"gains": [3.0] * 10, "preamp": -2.5}})
        back = config.State.from_dict(s.to_dict())
        self.assertEqual(back.eq_profiles, {"Night": {"gains": [3.0] * 10, "preamp": -2.5}})

    def test_garbage_profiles_are_dropped_and_values_clamped(self):
        data = {"eq": {"profiles": {
            "ok": {"gains": [50] * 10, "preamp": 99},
            "short": {"gains": [1, 2], "preamp": 0},
            "": {"gains": [0] * 10, "preamp": 0},
            "x" * 40: {"gains": [0] * 10, "preamp": 0},
            "nogains": {"preamp": 1},
            "str": "nope",
        }}}
        s = config.State.from_dict(data)
        self.assertEqual(list(s.eq_profiles), ["ok"])
        self.assertEqual(s.eq_profiles["ok"], {"gains": [12.0] * 10, "preamp": 12.0})
        self.assertEqual(config.State.from_dict({"eq": {"profiles": "x"}}).eq_profiles, {})

    def test_copy_does_not_share_profiles(self):
        s = config.State(eq_profiles={"A": {"gains": [1.0] * 10, "preamp": 0.0}})
        c = s.copy()
        c.eq_profiles["A"]["gains"][0] = 9.0
        self.assertEqual(s.eq_profiles["A"]["gains"][0], 1.0)

    def test_matching_includes_the_preamp(self):
        p = {"gains": [1.0] * 10, "preamp": 2.0}
        self.assertTrue(eq.profile_matches(p, [1.0] * 10, 2.0))
        self.assertFalse(eq.profile_matches(p, [1.0] * 10, 0.0))
        self.assertFalse(eq.profile_matches(p, [1.5] + [1.0] * 9, 2.0))

    def test_name_rules(self):
        self.assertFalse(eq.valid_profile_name("   ")[0])
        self.assertFalse(eq.valid_profile_name("x" * 25)[0])
        self.assertFalse(eq.valid_profile_name("rock")[0])  # built-in name, any case
        self.assertTrue(eq.valid_profile_name("  My mix ")[0])
        full = {"p%d" % i: {} for i in range(eq.MAX_PROFILES)}
        self.assertFalse(eq.valid_profile_name("one more", full)[0])
        self.assertTrue(eq.valid_profile_name("p3", full)[0])  # overwriting is fine
