"""Drives the real widgets in a dry-run app (no speakers, no audio changes).

Opens real windows, so it only runs with G560_TEST_UI=1 and a display. To keep them off
your screen, run `gtk4-broadwayd :7 &` and set GDK_BACKEND=broadway BROADWAY_DISPLAY=:7.
"""

import os
import tempfile
import unittest
from unittest import mock

ENABLED = os.environ.get("G560_TEST_UI") == "1" and bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


@unittest.skipUnless(ENABLED, "set G560_TEST_UI=1 (needs a display)")
class UiSmoke(unittest.TestCase):
    def run_app(self, script):
        os.environ["G560_LIGHTS_DRY_RUN"] = "1"
        os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
        from gi.repository import GLib
        from g560_lights import app as appmod

        app = appmod.App(False)
        outcome = {}

        def go():
            try:
                script(app.win, outcome)
            except Exception as e:  # report inside the test, never hang the main loop
                outcome["error"] = repr(e)
                import traceback
                outcome["trace"] = traceback.format_exc()
            app.quit()
            return False

        app.connect("activate", lambda *_: GLib.timeout_add(700, go))
        app.run([])
        if "error" in outcome:
            self.fail(outcome["trace"])
        return outcome

    def test_per_light_colors_on_static(self):
        from g560_lights.device import ZONE_LEFT_FRONT

        def script(win, out):
            s = win.state
            win.chips["static"].set_active(True)
            win.zone_btns[ZONE_LEFT_FRONT].set_active(True)
            assert s.sync is False and win.zone == ZONE_LEFT_FRONT
            win._on_pick((1, 2, 3))
            out["one_light"] = list(s.zone_colors)
            win.zone_btns["all"].set_active(True)
            assert s.sync is True
            win._on_pick((9, 9, 9))
            out["all_lights"] = list(s.zone_colors)

        out = self.run_app(script)
        self.assertEqual(out["one_light"].count((1, 2, 3)), 1)
        from g560_lights.device import ZONE_LEFT_FRONT
        self.assertEqual(out["one_light"][ZONE_LEFT_FRONT], (1, 2, 3))  # exactly the light that was selected
        self.assertEqual(out["all_lights"], [(9, 9, 9)] * 4)

    def test_clicking_a_light_in_the_preview_selects_it(self):
        def script(win, out):
            win.chips["strobe"].set_active(True)
            win.select_zone(0)
            out["zone"], out["sync"], out["editing"] = win.zone, win.state.sync, win.editing_zone()
            win._on_pick((7, 7, 7))
            out["colors"] = list(win.state.zone_colors)

        out = self.run_app(script)
        self.assertEqual((out["zone"], out["sync"], out["editing"]), (0, False, 0))
        self.assertEqual(out["colors"][0], (7, 7, 7))
        self.assertNotEqual(out["colors"][1], (7, 7, 7))

    def test_every_one_color_effect_offers_the_light_selector(self):
        def script(win, out):
            for eid in ("static", "breathe", "strobe", "candle", "audio", "fade", "cycle", "wave"):
                win.chips[eid].set_active(True)
                out[eid] = (win.color_box.get_visible(), win.zone_box.get_visible())

        out = self.run_app(script)
        for eid in ("static", "breathe", "strobe", "candle", "audio", "fade"):
            self.assertEqual(out[eid], (True, True), eid)
        for eid in ("cycle", "wave"):
            self.assertFalse(out[eid][0], eid)  # nothing to pick

    def test_music_has_a_pickable_color_and_optional_second_color(self):
        def script(win, out):
            s = win.state
            win.chips["audio"].set_active(True)
            out["blend_default"] = s.audio_blend
            out["slots_single"] = win.slot_box.get_visible()
            win._on_pick((10, 200, 30))
            out["picked"] = list(s.zone_colors)
            win.blend_switch.set_active(True)
            out["slots_blend"] = win.slot_box.get_visible()
            win.slot_btns[1].set_active(True)
            out["zones_greyed_not_hidden_on_loud_slot"] = win.zone_box.get_visible() and not win.zone_box.get_sensitive()
            win._on_pick((250, 0, 200))
            out["loud"] = s.colors[1]

        out = self.run_app(script)
        self.assertFalse(out["blend_default"])
        self.assertFalse(out["slots_single"])
        self.assertEqual(out["picked"], [(10, 200, 30)] * 4)
        self.assertTrue(out["slots_blend"])
        self.assertTrue(out["zones_greyed_not_hidden_on_loud_slot"])
        self.assertEqual(out["loud"], (250, 0, 200))

    def test_custom_eq_profiles_can_be_saved_selected_and_deleted(self):
        def script(win, out):
            page, s = win.eq_page, win.state
            page.chips["Rock"].set_active(True)
            s.eq_gains[0] = 9.0
            page.refresh()
            out["custom_label_shown"] = page.custom_label.get_visible()
            page.save_profile("My mix")
            out["chip_added"] = "My mix" in page.profile_chips
            out["selected"] = page.current_selection()
            out["delete_shown"] = page.delete_btn.get_visible()
            page.chips["Flat"].set_active(True)
            out["flat"] = list(s.eq_gains)
            page.profile_chips["My mix"].set_active(True)
            out["restored_first_band"] = s.eq_gains[0]
            page.delete_profile("My mix")
            out["gone"] = "My mix" not in page.profile_chips and "My mix" not in s.eq_profiles
            ok, msg = eq_module.valid_profile_name("Rock", s.eq_profiles)
            out["builtin_name_rejected"] = not ok

        from g560_lights import eq as eq_module
        out = self.run_app(script)
        self.assertTrue(out["custom_label_shown"])
        self.assertTrue(out["chip_added"])
        self.assertEqual(out["selected"], ("profile", "My mix"))
        self.assertTrue(out["delete_shown"])
        self.assertEqual(out["flat"], [0.0] * 10)
        self.assertEqual(out["restored_first_band"], 9.0)
        self.assertTrue(out["gone"])
        self.assertTrue(out["builtin_name_rejected"])

    def test_eq_problem_banner_offers_reconnect_and_turn_off(self):
        def script(win, out):
            page, s = win.eq_page, win.state
            s.eq_enabled = True
            page.refresh()
            page.show_status(False, "The audio server restarted.")
            out["buttons"] = (page.reconnect_btn.get_visible(), page.off_btn.get_visible())
            out["banner"] = page.warning_rev.get_reveal_child()
            clicked = []
            page.on_reconnect = lambda: clicked.append("reconnect")
            page.reconnect_btn.emit("clicked")
            out["reconnect_called"] = clicked
            page._turn_off()
            out["eq_off"] = s.eq_enabled is False
            page.show_notice("switched off for safety")
            out["notice"] = page.notice_rev.get_reveal_child()

        out = self.run_app(script)
        self.assertEqual(out["buttons"], (True, True))
        self.assertTrue(out["banner"])
        self.assertEqual(out["reconnect_called"], ["reconnect"])
        self.assertTrue(out["eq_off"])
        self.assertTrue(out["notice"])

    def test_start_at_login_is_a_toggle_on_the_settings_tab(self):
        from g560_lights import autostart

        patched = mock.patch.object(autostart, "launcher", lambda: "/bin/true")  # as if installed
        patched.start()
        self.addCleanup(patched.stop)

        def script(win, out):
            page = win.settings_page
            win.show_tab("settings")
            out["tab"] = win.stack.get_visible_child_name()
            out["starts_off"] = (not page.login_switch.get_active(), not autostart.is_enabled())
            page.login_switch.set_active(True)
            out["on"] = (autostart.is_enabled(), "--background" in open(autostart.path()).read())
            page.login_switch.set_active(False)
            out["off"] = not autostart.is_enabled()
            # changed outside the app (e.g. deleted by hand): the switch follows when the tab is shown again
            autostart.set_enabled(True)
            page.refresh()
            out["follows_disk"] = page.login_switch.get_active()
            autostart.set_enabled(False)
            out["old_menu_item_gone"] = win.app.lookup_action("autostart") is None

        out = self.run_app(script)
        self.assertEqual(out["tab"], "settings")
        self.assertEqual(out["starts_off"], (True, True))
        self.assertEqual(out["on"], (True, True))
        self.assertTrue(out["off"])
        self.assertTrue(out["follows_disk"])
        self.assertTrue(out["old_menu_item_gone"])

    def test_clicking_the_lobe_picks_the_small_light_and_the_grille_picks_the_big_one(self):
        from g560_lights import device
        from g560_lights.app import SpeakerPreview

        def script(win, out):
            prev = win.preview
            w, h = prev.get_width(), prev.get_height()
            r = min(82.0, w * 0.11)
            cy = (h - 44) / 2.0 + 4
            spots = {"left lobe": (w * 0.3 + 1.1 * r, cy + 0.35 * r), "left grille": (w * 0.3, cy),
                     "right lobe": (w * 0.7 - 1.1 * r, cy + 0.35 * r), "right grille": (w * 0.7, cy),
                     "empty corner": (w * 0.05, cy - 0.9 * r), "gap beside the lobe": (w * 0.3 + 1.3 * r, cy - 0.5 * r)}
            for name, (x, y) in spots.items():
                win.state.sync = True
                win.zone = -1
                prev._clicked(None, 1, x, y)
                out[name] = win.zone if not win.state.sync else None
            # the lobe outline really reaches 1.37 radii out and starts/ends on the circle
            import math
            radii = [math.hypot(x, y) for x, y in SpeakerPreview.SUPPORT]
            lx, ly, lr = SpeakerPreview.LIGHT
            out["light_rests_on_curve"] = round(min(math.hypot(x - lx, y - ly) for x, y in SpeakerPreview.SUPPORT), 2)
            out["light_radius"] = lr
            out["lobe_far"] = round(max(radii), 2)
            out["lobe_ends_on_circle"] = abs(radii[0] - 1.0) < 0.05 and abs(radii[-1] - 1.0) < 0.05

        out = self.run_app(script)
        from g560_lights import device
        self.assertEqual(out["left lobe"], device.ZONE_LEFT_FRONT)
        self.assertEqual(out["left grille"], device.ZONE_LEFT_REAR)
        self.assertEqual(out["right lobe"], device.ZONE_RIGHT_FRONT)
        self.assertEqual(out["right grille"], device.ZONE_RIGHT_REAR)
        self.assertIsNone(out["empty corner"])
        self.assertIsNone(out["gap beside the lobe"])
        self.assertAlmostEqual(out["lobe_far"], 1.35, delta=0.04)
        # the round light sits ON the curve: the nearest the curve gets to its centre is its own radius
        self.assertAlmostEqual(out["light_rests_on_curve"], out["light_radius"], delta=0.02)
        self.assertTrue(out["lobe_ends_on_circle"])

    def test_from_and_to_do_not_resize_the_window(self):
        from gi.repository import Gtk

        def script(win, out):
            win.chips["fade"].set_active(True)
            measure = lambda: (win.get_height(), win.get_content().measure(Gtk.Orientation.VERTICAL, -1)[1],
                               win.color_box.get_allocated_height())
            win.slot_btns[0].set_active(True)
            out["from"] = measure()
            win.slot_btns[1].set_active(True)
            out["to_state"] = (win.zone_box.get_visible(), win.zone_box.get_sensitive(), win.zone_hint.get_label())
            out["to"] = measure()
            win.slot_btns[0].set_active(True)
            out["back"] = measure()

        out = self.run_app(script)
        self.assertEqual(out["from"], out["to"], "switching From -> To changed the layout size")
        self.assertEqual(out["from"], out["back"], "switching To -> From changed the layout size")
        self.assertEqual(out["to_state"][:2], (True, False))
        self.assertIn("same on every light", out["to_state"][2])

    def test_zone_buttons_use_the_real_names_in_order(self):
        def script(win, out):
            out["labels"] = [b.get_label() for b in win.zone_btns.values()]

        out = self.run_app(script)
        self.assertEqual(out["labels"], ["All", "Left front", "Left rear", "Right front", "Right rear"])

    def test_the_sidebar_switches_pages(self):
        def script(win, out):
            seen = []
            for i, name in enumerate(win.pages):
                win.sidebar.select_row(win.sidebar.get_row_at_index(i))
                seen.append(win.stack.get_visible_child_name())
            out["seen"] = seen

        self.assertEqual(self.run_app(script)["seen"], ["lights", "eq", "profiles", "settings"])

    def test_the_sidebar_says_what_each_page_holds(self):
        def script(win, out):
            win.chips["candle"].set_active(True)
            out["lights"] = win.nav_notes["lights"].get_label()
            win.power_btn.set_active(False)
            out["off"] = win.nav_notes["lights"].get_label()
            win.power_btn.set_active(True)
            win.eq_page.chips["Rock"].set_active(True)
            out["eq"] = win.nav_notes["eq"].get_label()
            win.profiles_page.name.set_text("Night")
            win.profiles_page.save()
            out["profiles"] = win.nav_notes["profiles"].get_label()
            out["link"] = win.link_label.get_label()  # the dry run's stand-in speakers are always there

        out = self.run_app(script)
        self.assertEqual(out["lights"], "Candle")
        self.assertEqual(out["off"], "Lights off")
        self.assertEqual(out["eq"], "Equalizer on, Rock")
        self.assertEqual(out["profiles"], "1 saved")
        self.assertEqual(out["link"], "Connected")

    def test_speakers_away_is_calm_not_an_error(self):
        from g560_lights import device, eq

        def script(win, out):
            win.show_status(False, device.AWAY)
            out["lights_calm"] = win.status_box.has_css_class("away-card")
            win.state.eq_enabled = True
            win.eq_page.show_status(False, eq.EqService.AWAY)
            out["eq_calm"] = win.eq_page.warning_box.has_css_class("away-card")
            out["eq_buttons"] = (win.eq_page.reconnect_btn.get_visible(), win.eq_page.off_btn.get_visible())
            win.eq_page.show_status(False, "The audio server did not answer")  # a real problem
            out["eq_problem"] = (win.eq_page.warning_box.has_css_class("away-card"), win.eq_page.reconnect_btn.get_visible())

        out = self.run_app(script)
        self.assertTrue(out["lights_calm"] and out["eq_calm"])
        self.assertEqual(out["eq_buttons"], (False, False))  # nothing to do but wait
        self.assertEqual(out["eq_problem"], (False, True))

    def test_every_page_fits_a_half_screen_tile(self):
        from gi.repository import Gtk

        def script(win, out):
            win.chips["audio"].set_active(True)
            win.blend_switch.set_active(True)  # the widest Lighting layout
            for name in win.pages:
                page = win.stack.get_child_by_name(name).get_child()
                out[name] = page.measure(Gtk.Orientation.HORIZONTAL, -1)[0]

        widths = self.run_app(script)
        for name, width in widths.items():
            self.assertLessEqual(width, 740, "%s needs %d px beside the sidebar" % (name, width))

    def test_the_window_opens_wide_enough_for_two_columns(self):
        from g560_lights.app import MainWindow

        def script(win, out):
            unshown = MainWindow(win.app)  # once shown, a small screen shrinks the window to fit
            out["width"] = unshown.get_default_size()[0]

        self.assertGreater(self.run_app(script)["width"], 1240)

    def test_a_slow_audio_server_does_not_block_the_volume_slider(self):
        import time

        class SlowAudio:
            sent = []

            def volume(self):
                return (50, False)

            def speaker_limit(self):
                return None

            def set_volume(self, percent):
                time.sleep(0.3)
                self.sent.append(percent)

        def script(win, out):
            page = win.eq_page
            page.audio = SlowAudio()
            started = time.monotonic()
            for percent in range(10, 31):
                page.volume.set_value(percent)
            out["blocked_for"] = time.monotonic() - started
            page._volume_jobs.shutdown(wait=True)
            out["sent"] = page.audio.sent

        out = self.run_app(script)
        self.assertLess(out["blocked_for"], 0.2)
        self.assertEqual(out["sent"][-1], 30)  # the final value arrives
        self.assertLessEqual(len(out["sent"]), 3)  # without replaying the whole drag

    def test_closing_with_the_equalizer_on_keeps_the_app_running(self):
        def script(win, out):
            win.chips["static"].set_active(True)  # a lighting effect that needs no app
            quits = []
            with mock.patch.object(win.app, "quit", lambda: quits.append(1)):
                win.state.eq_enabled = True
                win._on_close(win)
                out["eq_on"] = (len(quits), win.get_visible())
                win.present()
                win.state.eq_enabled = False
                win._on_close(win)
                out["eq_off"] = len(quits)

        out = self.run_app(script)
        self.assertEqual(out["eq_on"], (0, False))  # hidden, still there to recover the equalizer
        self.assertEqual(out["eq_off"], 1)

    def test_the_remove_cap_button_shows_only_when_the_speakers_cap_the_volume(self):
        def script(win, out):
            from gi.repository import GLib

            class Capped:
                limit = 40

                def volume(self):
                    return (100, False) if self.limit else (40, False)

                def speaker_limit(self):
                    return self.limit

                def remove_cap(self):
                    self.limit = None

            def settle():
                page._volume_jobs.submit(lambda: None).result()
                context = GLib.MainContext.default()
                while context.pending():
                    context.iteration(False)

            page = win.eq_page
            out["without_audio"] = page.cap_btn.get_visible()
            page.audio = Capped()
            page.refresh_volume()
            settle()
            out["capped"] = (page.cap_btn.get_visible(), page.volume.get_value())
            page.cap_btn.emit("clicked")
            settle()
            settle()
            out["after"] = (page.cap_btn.get_visible(), page.volume.get_value())

        out = self.run_app(script)
        self.assertFalse(out["without_audio"])
        self.assertEqual(out["capped"], (True, 100))
        self.assertEqual(out["after"], (False, 40))

    @staticmethod
    def spin_until(test, seconds=3.0):
        """Let the app's threads and idle callbacks run until test() is true."""
        import time
        from gi.repository import GLib
        context, end = GLib.MainContext.default(), time.monotonic() + seconds
        while not test() and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.01)
        return test()

    def test_speaker_brightness_follows_the_g_button_and_can_be_set(self):
        def script(win, out):
            out["hidden_without_speakers"] = not win.level_row.get_visible()
            win.show_speaker_level(50)  # the G button was pressed
            out["shown"] = (win.level_row.get_visible(), win.level_btns[50].get_active())
            sent = []
            with mock.patch.object(win.engine, "set_speaker_level", lambda level, done: sent.append(level)):
                win.level_btns[25].set_active(True)
                win.show_speaker_level(0)  # following the speakers must not send anything back
            out["sent"] = sent

        out = self.run_app(script)
        self.assertTrue(out["hidden_without_speakers"])
        self.assertEqual(out["shown"], (True, True))
        self.assertEqual(out["sent"], [25])

    def test_start_up_lighting_is_saved_to_the_speakers(self):
        spin_until = self.spin_until

        def script(win, out):
            page, s = win.settings_page, win.state
            out["default"] = page.startup_row.get_selected()
            win.chips["wave"].set_active(True)
            page.startup_row.set_selected(2)  # Current lighting, but Wave is animated by the app
            spin_until(lambda: page.startup_error.get_visible())
            out["refused"] = (s.startup, page.startup_row.get_selected(), page.startup_error.get_visible())
            win.chips["static"].set_active(True)
            page.startup_row.set_selected(2)
            spin_until(lambda: s.startup == "custom")
            out["custom"] = (s.startup, s.startup_name, page.resave_btn.get_visible(), page.startup_error.get_visible(),
                             page.startup_row.get_subtitle())
            page.startup_row.set_selected(0)
            spin_until(lambda: s.startup == "off")
            out["off"] = (s.startup, page.resave_btn.get_visible())

        out = self.run_app(script)
        self.assertEqual(out["default"], 1)  # the factory rainbow, until something else is saved
        self.assertEqual(out["refused"], ("rainbow", 1, True))
        self.assertEqual(out["custom"], ("custom", "Static", True, False, "Saved: Static"))
        self.assertEqual(out["off"], ("off", False))

    def test_a_profile_restores_the_widgets(self):
        def script(win, out):
            win.chips["static"].set_active(True)
            win.eq_page.bass.set_value(5)
            win.profiles_page.name.set_text("Movie")
            win.profiles_page.save()
            win.chips["wave"].set_active(True)
            win.eq_page.bass.set_value(0)
            win.profiles_page.apply("Movie")
            out["effect"] = win.chips["static"].get_active()
            out["bass"] = win.eq_page.bass.get_value()
            win.profiles_page.delete("Movie")
            out["left"] = list(win.state.profiles)

        out = self.run_app(script)
        self.assertEqual((out["effect"], out["bass"], out["left"]), (True, 5.0, []))


if __name__ == "__main__":
    unittest.main()
