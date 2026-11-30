"""The look: a dark room lit by the speakers.

The window's accent follows the color the lights are showing, and a soft glow behind everything
takes the live colors of the left and right speaker.
"""

import colorsys
import math

import gi

for _name, _version in (("Gtk", "4.0"), ("Gdk", "4.0"), ("Gsk", "4.0"), ("Graphene", "1.0")):
    gi.require_version(_name, _version)
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

from . import effects

CSS = """
:root {
  --window-bg-color: #121317;
  --window-fg-color: #ecedf2;
  --view-bg-color: #16171c;
  --headerbar-bg-color: transparent;
  --headerbar-backdrop-color: transparent;
  --headerbar-shade-color: transparent;
  --sidebar-bg-color: transparent;
  --sidebar-backdrop-color: transparent;
  --card-bg-color: rgba(255, 255, 255, 0.045);
  --card-shade-color: rgba(0, 0, 0, 0.35);
  --popover-bg-color: #1d1e24;
  --dialog-bg-color: #1a1b21;
  --dim-opacity: 62%;
}
window { background: transparent; }
.room { background-color: #121317; }
headerbar { background: transparent; box-shadow: none; }

.heading, .title-section {
  font-family: "Inter Display", "Adwaita Sans", sans-serif;
  font-weight: 650; font-size: 15px; letter-spacing: 0.01em;
}
.numeric, .value-label { font-feature-settings: "tnum"; }

/* sidebar: the speakers on top, then the pages; the open page's icon is lit */
.sidebar { background: rgba(0, 0, 0, 0.18); border-right: 1px solid rgba(255, 255, 255, 0.05); }
.sidebar list { background: transparent; }
.sidebar row { padding: 8px 10px; border-radius: 12px; margin: 2px 10px; transition: background 200ms; }
.sidebar row:hover { background: rgba(255, 255, 255, 0.045); }
.sidebar row:selected { background: rgba(255, 255, 255, 0.07); }
.nav-icon {
  min-width: 36px; min-height: 36px; border-radius: 11px;
  background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.05);
  transition: background 200ms, box-shadow 200ms;
}
row:selected .nav-icon {
  background: var(--accent-bg-color); color: var(--accent-fg-color); border-color: transparent;
  box-shadow: 0 0 16px -3px color-mix(in srgb, var(--accent-bg-color) 75%, transparent);
}
.nav-title { font-weight: 600; }
row:not(:selected) .nav-title { opacity: 0.82; }
.nav-note { font-size: 12px; opacity: 0.55; }

.device-card {
  margin: 12px 10px 10px; padding: 10px 12px 12px; border-radius: 16px;
  background: rgba(255, 255, 255, 0.045); border: 1px solid rgba(255, 255, 255, 0.07);
}
.device-name { font-family: "Inter Display", "Adwaita Sans", sans-serif; font-weight: 700; font-size: 17px; }
.link-dot { min-width: 7px; min-height: 7px; border-radius: 99px; background: rgba(255, 255, 255, 0.3); }
.link-dot.on { background: #4ade80; box-shadow: 0 0 6px rgba(74, 222, 128, 0.7); }
.link-dot.away { background: rgba(255, 255, 255, 0.28); }
.power { min-width: 38px; min-height: 38px; padding: 0; border-radius: 99px; background: rgba(255, 255, 255, 0.07); }
.power:checked {
  background: var(--accent-bg-color); color: var(--accent-fg-color);
  box-shadow: 0 0 16px -3px color-mix(in srgb, var(--accent-bg-color) 80%, transparent);
}

/* glass cards: the room's light shows through a little */
.card, .boxed-list, list.boxed-list {
  background: rgba(255, 255, 255, 0.045);
  border: 1px solid rgba(255, 255, 255, 0.06);
  box-shadow: 0 10px 30px -18px rgba(0, 0, 0, 0.9);
  border-radius: 14px;
}
.boxed-list > row { background: transparent; }

/* effect tiles */
.tile {
  padding: 0; border-radius: 14px; min-height: 0;
  background: rgba(255, 255, 255, 0.045);
  border: 1px solid rgba(255, 255, 255, 0.06);
  transition: background 180ms, border-color 180ms, box-shadow 180ms;
}
.tile:hover { background: rgba(255, 255, 255, 0.08); }
.tile:checked {
  background: color-mix(in srgb, var(--accent-bg-color) 14%, rgba(255, 255, 255, 0.04));
  color: var(--window-fg-color);
  border-color: color-mix(in srgb, var(--accent-bg-color) 70%, transparent);
  box-shadow: 0 0 22px -6px color-mix(in srgb, var(--accent-bg-color) 55%, transparent);
}
.tile .tile-name { font-weight: 600; }
.tile .tile-where { font-size: 11px; opacity: 0.55; }

/* small pill buttons (EQ presets) */
.chip {
  padding: 6px 14px; border-radius: 999px; min-height: 0;
  background: rgba(255, 255, 255, 0.06); border: 1px solid rgba(255, 255, 255, 0.05);
  transition: background 180ms, box-shadow 180ms;
}
.chip:hover { background: rgba(255, 255, 255, 0.1); }
.chip:checked {
  background: var(--accent-bg-color); color: var(--accent-fg-color);
  box-shadow: 0 0 18px -4px color-mix(in srgb, var(--accent-bg-color) 70%, transparent);
}

/* segmented controls */
.linked > button, .linked > togglebutton { background: rgba(255, 255, 255, 0.06); }
.linked > togglebutton:checked {
  background: color-mix(in srgb, var(--accent-bg-color) 30%, rgba(255, 255, 255, 0.06));
  color: var(--window-fg-color);
}

/* sliders: a thick track lit in the accent color */
scale trough { min-height: 6px; min-width: 6px; border-radius: 99px; background: rgba(255, 255, 255, 0.09); }
scale highlight {
  border-radius: 99px; background: var(--accent-bg-color);
  box-shadow: 0 0 12px -2px color-mix(in srgb, var(--accent-bg-color) 80%, transparent);
}
scale slider {
  min-width: 18px; min-height: 18px; margin: -7px;
  background: #f4f5f8; border: none; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
}

/* EQ faders: chunky caps like a mixing desk */
.fader trough { min-width: 6px; }
.fader slider {
  min-width: 30px; min-height: 14px; margin: -4px -12px;
  border-radius: 5px;
  background: linear-gradient(to bottom, #f6f7fa, #c9ccd6);
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.6), inset 0 -1px 0 rgba(0, 0, 0, 0.25);
}
.fader slider { transform: none; }
.fader:hover slider { background: linear-gradient(to bottom, #ffffff, #d8dbe4); }
.fader highlight { background: none; box-shadow: none; }  /* a band is a position, not a level */

switch:checked { background: var(--accent-bg-color); }
switch:checked slider { background: #ffffff; }

.preview { background: rgba(0, 0, 0, 0.3); border: 1px solid rgba(255, 255, 255, 0.06); border-radius: 14px; }
.eq-curve { color: var(--accent-bg-color); }
.status-card { background: color-mix(in srgb, var(--warning-bg-color) 22%, transparent);
               border: 1px solid color-mix(in srgb, var(--warning-bg-color) 40%, transparent);
               border-radius: 12px; padding: 10px 14px; }
/* the speakers are off or asleep: not a fault, so no warning colors */
.status-card.away-card { background: rgba(255, 255, 255, 0.05); border-color: rgba(255, 255, 255, 0.08); }
flowboxchild, flowboxchild:hover, flowboxchild:active, flowboxchild:focus { background: none; padding: 0; }
.swatch-grid flowboxchild { padding: 2px; }
"""

NEUTRAL = (170, 176, 192)  # accent while the lights are off
ROOM = (0x12, 0x13, 0x17)  # the window background


def _luminance(rgb):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def light_hue(colors):
    """The color the lights are showing, at full strength (a breathing light keeps one accent)."""
    best = max(colors, key=lambda c: max(c))
    if max(best) < 6:
        return None
    k = 255.0 / max(best)
    return tuple(min(255, int(round(c * k))) for c in best)


def accent_css(rgb):
    """CSS that makes `rgb` the accent: readable text on it, and a lighter form for text on the dark room."""
    rgb = rgb or NEUTRAL
    h, l, s = colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))
    l, s = max(l, 0.6), min(s, 0.95)
    while True:  # lighten until text in it reads on the room (WCAG AA, 4.5:1)
        standalone = tuple(int(round(c * 255)) for c in colorsys.hls_to_rgb(h, l, s))
        if contrast(standalone, ROOM) >= 4.5 or l >= 1.0:
            break
        l = min(1.0, l + 0.02)
    fg = "rgba(0, 0, 0, 0.85)" if _luminance(rgb) > 0.18 else "#ffffff"  # whichever reads better
    return ":root { --accent-bg-color: #%02x%02x%02x; --accent-color: #%02x%02x%02x; --accent-fg-color: %s; }" % (
        *rgb, *standalone, fg)


def _load(provider, text):
    try:
        provider.load_from_string(text)
    except AttributeError:
        provider.load_from_data(text, -1)


class Theme:
    """Installs the static look, and moves the accent with the lights.

    Each accent change restyles the whole window, so changes are gathered: `follow` applies the
    newest color once `delay` has passed (a drag on the color wheel ends in a single change).
    """

    def __init__(self, display=None):
        display = display or Gdk.Display.get_default()
        self.base = Gtk.CssProvider()
        _load(self.base, CSS)
        self.accent = Gtk.CssProvider()
        for provider, bump in ((self.base, 0), (self.accent, 1)):
            Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + bump)
        self.listeners = []  # called after the accent changes (hand-drawn widgets that use it)
        self.current = self._wanted = None
        self._timer = 0
        _load(self.accent, accent_css(None))

    def _same(self, rgb):
        if rgb is None or self.current is None:
            return rgb == self.current
        return max(abs(a - b) for a, b in zip(rgb, self.current)) < 10  # no visible change

    def follow(self, rgb, delay=0.4):
        self._wanted = rgb
        if not self._timer and not self._same(rgb):
            self._timer = GLib.timeout_add(int(delay * 1000), self._apply)

    def _apply(self):
        self._timer = 0
        if not self._same(self._wanted):
            self.current = self._wanted
            _load(self.accent, accent_css(self.current))
            for listener in self.listeners:
                listener()
        return False


class Glow(Gtk.Widget):
    """The light the speakers throw into the room: soft pools from the top left and top right."""

    # Each change repaints the whole window, so the soft light moves at a calmer pace than the lights.
    MIN_INTERVAL = 0.1  # s
    STEP = 10  # color change (0-255) too small to see in a glow this soft

    def __init__(self):
        super().__init__()
        self.set_can_target(False)
        self.colors = [(0, 0, 0)] * 2
        self.strength = 1.0
        self._last = 0.0

    def show(self, left, right, strength=1.0):
        now = GLib.get_monotonic_time() / 1e6
        if now - self._last < self.MIN_INTERVAL:
            return
        new = [tuple(int(c) for c in left), tuple(int(c) for c in right)]
        moved = max(abs(a - b) for old, cur in zip(self.colors, new) for a, b in zip(old, cur))
        if moved >= self.STEP or (moved and max(max(c) for c in new) < self.STEP) or strength != self.strength:
            self.colors, self.strength, self._last = new, strength, now
            self.queue_draw()

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        bounds = Graphene.Rect().init(0, 0, w, h)
        for (x, y), color, alpha in (((0.36, -0.05), self.colors[0], 0.34), ((0.72, -0.05), self.colors[1], 0.34),
                                     ((0.54, 0.02), _mix(*self.colors), 0.12)):
            if max(color) < 4:
                continue
            a = alpha * self.strength * min(1.0, max(color) / 255.0 * 1.4)
            r, g, b = (c / max(color) for c in color)  # its hue at full strength; brightness goes in alpha

            def rgba(alpha):
                c = Gdk.RGBA()
                c.red, c.green, c.blue, c.alpha = r, g, b, alpha
                return c

            stops = []
            for offset, k in ((0.0, 1.0), (0.35, 0.55), (0.7, 0.16), (1.0, 0.0)):
                stop = Gsk.ColorStop()
                stop.offset, stop.color = offset, rgba(a * k)
                stops.append(stop)
            center = Graphene.Point().init(w * x, h * y)
            snapshot.append_radial_gradient(bounds, center, w * 0.42, h * 0.75, 0.0, 1.0, stops)


def _mix(a, b):
    return tuple((x + y) / 2 for x, y in zip(a, b))


# ----------------------------------------------------------------------------- the little speakers
def draw_mini_speakers(cr, w, h, colors, dim=False):
    """Two tiny satellites (big ring + small light each) in `colors` (zone order), for tiles and profiles."""
    r = min(h * 0.27, w * 0.15)
    cy = h / 2.0
    halo = min(r * 1.9, h / 2.0, w * 0.2)  # fades out before the edge, so it is never cut off
    for side, cx in ((0, w * 0.3), (1, w * 0.7)):
        ring = colors[2 + side]
        pod = colors[side]
        sx = 1 if side == 0 else -1
        lit = max(ring) > 8
        if lit:  # its glow
            glow = _radial(cx, cy, r * 0.6, halo, ring, 0.45)
            cr.set_source(glow)
            cr.arc(cx, cy, halo, 0, 2 * math.pi)
            cr.fill()
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.set_source_rgb(0.09, 0.095, 0.11)
        cr.fill_preserve()
        if lit:
            cr.set_source_rgb(*(c / 255.0 for c in ring))
            cr.set_line_width(max(1.6, r * 0.16))
        else:
            cr.set_source_rgba(1, 1, 1, 0.12)
            cr.set_line_width(1.2)
        cr.stroke()
        px, py, pr = cx + sx * r * 0.86, cy + r * 0.66, max(2.2, r * 0.3)
        if max(pod) > 8:
            cr.set_source(_radial(px, py, pr * 0.5, pr * 2.6, pod, 0.5))
            cr.arc(px, py, pr * 2.6, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgb(*(c / 255.0 for c in pod))
        else:
            cr.set_source_rgb(0.17, 0.18, 0.21)
        cr.arc(px, py, pr, 0, 2 * math.pi)
        cr.fill()


def _radial(x, y, r0, r1, color, alpha):
    import cairo
    g = cairo.RadialGradient(x, y, r0, x, y, r1)
    g.add_color_stop_rgba(0, *(c / 255.0 for c in color), alpha)
    g.add_color_stop_rgba(1, *(c / 255.0 for c in color), 0.0)
    return g


def best_moment(state, effect_id):
    """When `effect_id` looks most like itself with this user's colors and speed: the brightest moment
    of one cycle (the big lights count more), so a still tile never shows a dark or half-lit phase."""
    period = min(30.0, effects.period_seconds(state.speed))
    times = [period * k / 24.0 for k in range(24)] + [effects.flash_period(state.speed) * 0.25, 1.3]

    def score(t):
        colors = sample_frame(state, effect_id, t)
        return sum(sum(colors[z]) * (1.5 if z >= 2 else 1.0) for z in range(4))
    return max(times, key=score)


def sample_frame(state, effect_id, t):
    """What `effect_id` looks like at time t with this user's colors for it (for its tile)."""
    s = state.copy()
    s.power, s.brightness = True, 100
    if effect_id != s.effect:
        s.switch_effect(effect_id)
    if effect_id == "audio":  # a made-up beat, so the tile shows what Music does
        beat = max(0.0, math.cos((t - 1.3) * 2 * math.pi * 1.1)) ** 3  # kick: the rings, on the still frame
        hat = max(0.0, math.cos((t - 1.3) * 2 * math.pi * 2.2 + 1.2)) ** 4  # hi-hat: the small lights, off-beat
        return effects.render(s, t, audio=(beat, beat * 0.8, 0.3 + 0.7 * hat, 0.3 + 0.6 * hat))
    if effect_id == "screen":
        hue = t * 0.05
        screen = [effects.hsv(hue + d, 0.8) for d in (0.0, 0.08, 0.16, 0.24)]
        return effects.render(s, t, screen=[screen[1], screen[2], screen[0], screen[3]])
    return effects.render(s, t)
