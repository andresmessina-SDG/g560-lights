"""The Profiles page: save the current lighting and sound, and switch with one click."""

from gi.repository import Adw, GLib, Gtk

from . import config, effects, theme


class ProfilesPage(Gtk.Box):
    def __init__(self, state, on_apply, on_change):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.state = state
        self.on_apply = on_apply
        self.on_change = on_change
        self.set_margin_top(12)
        self.set_margin_bottom(24)

        save = Adw.PreferencesGroup(
            title="New profile",
            description="Saves the current lighting, equalizer and bass boost. Using an existing name replaces it.")
        self.name = Adw.EntryRow(title="Profile name", max_length=config.MAX_PROFILE_NAME)
        self.name.connect("entry-activated", lambda *_: self.save())
        button = Gtk.Button(label="Save", valign=Gtk.Align.CENTER)
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda *_: self.save())
        self.name.add_suffix(button)
        save.add(self.name)
        self.append(save)

        self.message = Gtk.Label(xalign=0, wrap=True)
        self.message.add_css_class("dim-label")
        self.append(self.message)

        self.group = Adw.PreferencesGroup(title="Your profiles")
        self.append(self.group)
        self.rows = {}
        self.refresh()

    def refresh(self):
        for row in self.rows.values():
            self.group.remove(row)
        self.rows = {}
        self.group.set_description("" if self.state.profiles else "None yet.")
        for name, profile in self.state.profiles.items():
            sound = "equalizer on" if profile["eq"]["enabled"] else "equalizer off"
            light = effects.BY_ID[profile["effect"]].label if profile["power"] else "Lights off"
            row = Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle="%s, %s" % (light, sound))
            row.add_prefix(self._lights_of(profile))
            apply = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
            apply.connect("clicked", lambda *_, n=name: self.apply(n))
            delete = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Delete")
            delete.add_css_class("flat")
            delete.connect("clicked", lambda *_, n=name: self.delete(n))
            row.add_suffix(apply)
            row.add_suffix(delete)
            self.group.add(row)
            self.rows[name] = row

    @staticmethod
    def _lights_of(profile):
        """The profile's lights, as a tiny pair of speakers."""
        look = config.State.from_dict(profile)
        colors = theme.sample_frame(look, look.effect, 1.3) if look.power else [(0, 0, 0)] * 4
        art = Gtk.DrawingArea(content_width=104, content_height=52, valign=Gtk.Align.CENTER)
        art.set_draw_func(lambda _a, cr, w, h: theme.draw_mini_speakers(cr, w, h, colors))
        return art

    def save(self):
        name = self.name.get_text().strip()
        if not name:
            self.message.set_label("Give the profile a name.")
            return
        if name not in self.state.profiles and len(self.state.profiles) >= config.MAX_PROFILES:
            self.message.set_label("You can keep up to %d profiles." % config.MAX_PROFILES)
            return
        self.state.save_profile(name)
        self.name.set_text("")
        self.message.set_label("Saved “%s”." % name)
        self.refresh()
        self.on_change()

    def apply(self, name):
        self.state.apply_profile(name)
        self.message.set_label("Applied “%s”." % name)
        self.on_apply()

    def delete(self, name):
        self.state.profiles.pop(name, None)
        self.message.set_label("Deleted “%s”." % name)
        self.refresh()
        self.on_change()
