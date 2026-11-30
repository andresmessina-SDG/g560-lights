import re
import unittest

from g560_lights import config, effects, theme


def css_color(css, name):
    return re.search(r"--%s: ([^;]+);" % name, css).group(1)


class AccentTests(unittest.TestCase):
    def test_text_on_the_accent_stays_readable(self):
        self.assertIn("rgba(0, 0, 0", css_color(theme.accent_css((255, 238, 0)), "accent-fg-color"))  # yellow
        self.assertEqual(css_color(theme.accent_css((0, 80, 255)), "accent-fg-color"), "#ffffff")  # deep blue

    def test_accent_text_on_the_dark_room_is_readable_for_every_hue(self):
        for h in range(72):
            for s in (1.0, 0.6, 0.3):
                standalone = css_color(theme.accent_css(tuple(int(c) for c in effects.hsv(h / 72, s))), "accent-color")
                rgb = tuple(int(standalone[i:i + 2], 16) for i in (1, 3, 5))
                self.assertGreaterEqual(theme.contrast(rgb, theme.ROOM), 4.5, (h, s))

    def test_lights_off_gives_a_neutral_accent(self):
        self.assertEqual(css_color(theme.accent_css(None), "accent-bg-color"), "#%02x%02x%02x" % theme.NEUTRAL)


class LightHueTests(unittest.TestCase):
    def test_a_dimmed_light_keeps_its_hue_at_full_strength(self):
        self.assertEqual(theme.light_hue([(0, 0, 0), (0, 50, 100), (0, 0, 0), (0, 0, 0)]), (0, 127, 255))

    def test_dark_lights_have_no_hue(self):  # Breathe at its darkest must not reset the accent
        self.assertIsNone(theme.light_hue([(2, 2, 2)] * 4))


class TileTests(unittest.TestCase):
    def test_every_effect_shows_something_in_its_tile(self):
        state = config.State()
        for info in effects.EFFECTS:
            colors = theme.sample_frame(state, info.id, 1.3)
            self.assertEqual(len(colors), 4)
            self.assertGreater(max(max(c) for c in colors), 40, info.id)

    def test_a_tile_does_not_change_the_settings(self):
        state = config.State(effect="static")
        before = state.to_dict()
        theme.sample_frame(state, "fade", 2.0)
        self.assertEqual(state.to_dict(), before)


class NothingIsCutOff(unittest.TestCase):
    def spill(self, w, h, colors):
        """How much of the drawing lands outside its w x h box (it would be cut off on screen)."""
        import cairo
        pad = 40
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w + 2 * pad, h + 2 * pad)
        cr = cairo.Context(surface)
        cr.translate(pad, pad)
        theme.draw_mini_speakers(cr, w, h, colors)
        surface.flush()
        stride, data = surface.get_stride(), surface.get_data()
        worst = 0
        for y in range(h + 2 * pad):
            for x in range(w + 2 * pad):
                if pad <= x < pad + w and pad <= y < pad + h:
                    continue
                worst = max(worst, data[y * stride + x * 4 + 3])  # alpha
        return worst

    def test_tile_and_profile_glows_stay_inside(self):
        pale = [(189, 230, 251)] * 4  # bright colors glow the widest
        for w, h in ((150, 58), (220, 58), (104, 52)):  # tiles (narrow and wide), profile rows
            self.assertLessEqual(self.spill(w, h, pale), 2, (w, h))


if __name__ == "__main__":
    unittest.main()
