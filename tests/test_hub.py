import io
import sys
import unittest
from unittest import mock

from g560_lights import cli, config, effects, screen
from g560_lights.device import ZONE_LEFT_FRONT, ZONE_LEFT_REAR, ZONE_RIGHT_FRONT, ZONE_RIGHT_REAR


def ppm(columns, height=2):
    """A PPM whose columns have the given colors."""
    row = b"".join(bytes(c) for c in columns)
    return b"P6\n%d %d\n255\n" % (len(columns), height) + row * height


class ScreenTests(unittest.TestCase):
    def test_each_quarter_of_the_screen_drives_one_light_left_to_right(self):
        data = ppm([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)])
        got = screen.zone_colors(*screen.parse_ppm(data))
        self.assertEqual(got[ZONE_LEFT_REAR], (255, 0, 0))
        self.assertEqual(got[ZONE_LEFT_FRONT], (0, 255, 0))
        self.assertEqual(got[ZONE_RIGHT_FRONT], (0, 0, 255))
        self.assertEqual(got[ZONE_RIGHT_REAR], (255, 255, 0))

    def test_vivid_pixels_outweigh_grey_ones(self):
        data = ppm([(100, 100, 100), (255, 0, 0)] * 4)  # each zone: one grey, one red column
        r, g, _b = screen.zone_colors(*screen.parse_ppm(data))[0]
        self.assertGreater(r, 240)
        self.assertLess(g, 10)

    def test_bad_data_is_refused(self):
        with self.assertRaises(ValueError):
            screen.parse_ppm(b"P6\n4 4\n255\nshort")

    def test_render_uses_screen_colors_and_brightness(self):
        s = config.State(effect="screen", brightness=50)
        out = effects.render(s, 0.0, screen=((200, 0, 0),) * 4)
        self.assertEqual(out, [(100, 0, 0)] * 4)

    def test_missing_grim_is_explained(self):
        def grab():
            monitor._users, _ = 0, monitor._stop.set()  # one pass only
            raise FileNotFoundError

        monitor = screen.ScreenMonitor(grab=grab)
        import threading
        monitor._stop = threading.Event()
        monitor._run(monitor._stop)
        self.assertIn("pacman -S grim", monitor.error)


    def test_an_old_warning_is_cleared_when_capture_starts_again(self):
        monitor = screen.ScreenMonitor(grab=lambda: ppm([(0, 0, 0)] * 4))
        monitor.error = "Could not capture the screen"
        monitor.start()
        self.assertEqual(monitor.error, "")
        monitor.stop()


class CliTests(unittest.TestCase):
    def test_help_names_the_app_and_every_tab(self):
        self.assertIn("G560 Hub", cli.HELP)
        self.assertIn("lights|eq|profiles|settings", cli.HELP)


class UnknownArgumentTests(unittest.TestCase):
    def test_a_typo_is_an_error_and_does_not_open_the_app(self):
        app = mock.Mock()
        for args in (["bogus"], ["--backgroud"], ["--tab"], ["--tab", "nope"]):
            with mock.patch.dict(sys.modules, {"g560_lights.app": app}), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(cli.main(args), 2, args)
        app.run.assert_not_called()

    def test_the_documented_ways_to_open_the_app_still_work(self):
        app = mock.Mock()
        app.run.return_value = 0
        with mock.patch.dict(sys.modules, {"g560_lights.app": app}):
            for args in ([], ["--background"], ["--tab", "eq"], ["--background", "--tab", "profiles"]):
                self.assertEqual(cli.main(args), 0, args)
        self.assertEqual(app.run.call_count, 4)


class ProfileTests(unittest.TestCase):
    def test_save_change_apply_restores_lights_and_sound(self):
        s = config.State(zone_colors=[(1, 2, 3)] * 4, brightness=70, eq_enabled=True, bass=4.0,
                         eq_gains=[1.0] * 10)
        s.save_profile("Gaming")
        s.switch_effect("wave")
        s.brightness, s.eq_enabled, s.bass, s.eq_gains = 10, False, 0.0, [0.0] * 10
        s.apply_profile("Gaming")
        self.assertEqual((s.effect, s.brightness, s.eq_enabled, s.bass), ("static", 70, True, 4.0))
        self.assertEqual(s.zone_colors, [(1, 2, 3)] * 4)
        self.assertEqual(s.eq_gains, [1.0] * 10)

    def test_profiles_and_bass_survive_a_restart(self):
        s = config.State(bass=6.0)
        s.save_profile("Movie")
        again = config.State.from_dict(s.to_dict())
        self.assertEqual(again.bass, 6.0)
        self.assertEqual(again.profiles, s.profiles)

    def test_a_hand_edited_profile_cannot_carry_bad_values(self):
        s = config.State.from_dict({"profiles": {"x": {"effect": "nope", "brightness": 999, "eq": {"bass": 99}}, "y": 3}})
        self.assertEqual(list(s.profiles), ["x"])
        p = s.profiles["x"]
        self.assertEqual((p["effect"], p["brightness"], p["eq"]["bass"]), ("static", 100, 12.0))


if __name__ == "__main__":
    unittest.main()
