"""The Settings tab."""

from gi.repository import Adw, GLib, Gtk

from . import __version__, autostart, config, effects

STARTUP_LABELS = ("Lights off", "Factory rainbow", "Current lighting")  # in config.STARTUP_LOOKS order
ONLY_ON_SPEAKERS = ("Only effects that run on the speakers can be kept by them: Static, Breathe or Spectrum. "
                    "%s is animated by this app.")


class SettingsPage(Gtk.Box):
    def __init__(self, on_about, state=None, on_save_startup=None, on_change=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._building = True
        self.state = state or config.State()
        self.on_save_startup = on_save_startup or (lambda look, done: done(True, ""))
        self.on_change = on_change or (lambda: None)
        self.set_margin_top(12)
        self.set_margin_bottom(24)

        startup = Adw.PreferencesGroup(title="Startup")
        self.login_row = Adw.ActionRow(
            title="Start at login",
            subtitle="Opens hidden in the background when you log in, and restores your lights and "
                     "equalizer. It stays running so the equalizer can recover by itself.")
        self.login_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.login_switch.connect("notify::active", self._on_login)
        self.login_row.add_suffix(self.login_switch)
        self.login_row.set_activatable_widget(self.login_switch)
        startup.add(self.login_row)
        self.append(startup)

        self.error = Gtk.Label(wrap=True, xalign=0)
        self.error.add_css_class("error")
        self.error.set_visible(False)
        self.append(self.error)

        speakers = Adw.PreferencesGroup(
            title="Speakers",
            description="What the lights do when the speakers switch on: before this app starts, or with the PC off. "
                        "Saved in the speakers themselves.")
        self.startup_row = Adw.ComboRow(title="Start-up lighting", model=Gtk.StringList.new(STARTUP_LABELS))
        self.startup_row.connect("notify::selected", self._on_startup)
        self.resave_btn = Gtk.Button(label="Save again", valign=Gtk.Align.CENTER,
                                     tooltip_text="Keep the lighting you have now instead")
        self.resave_btn.add_css_class("flat")
        self.resave_btn.connect("clicked", lambda *_: self._save("custom"))
        self.startup_row.add_suffix(self.resave_btn)
        speakers.add(self.startup_row)
        self.append(speakers)
        self.startup_error = Gtk.Label(wrap=True, xalign=0, visible=False)
        self.startup_error.add_css_class("error")
        self.append(self.startup_error)

        about = Adw.PreferencesGroup(title="About")
        row = Adw.ActionRow(title="G560 Hub", subtitle="Version %s" % __version__, activatable=True)
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.connect("activated", lambda *_: on_about())
        about.add(row)
        self.append(about)

        self._building = False
        self.refresh()
        self.connect("map", lambda *_: self.refresh())  # the file may have changed outside the app

    def refresh(self):
        was, self._building = self._building, True
        self.login_switch.set_active(autostart.is_enabled())
        self.startup_row.set_selected(config.STARTUP_LOOKS.index(self.state.startup))
        custom = self.state.startup == "custom"
        self.startup_row.set_subtitle("Saved: %s" % self.state.startup_name if custom and self.state.startup_name else "")
        self.resave_btn.set_visible(custom)
        self._building = was

    def _on_startup(self, row, _pspec):
        if self._building:
            return
        self._save(config.STARTUP_LOOKS[row.get_selected()])

    def _save(self, look):
        info = effects.BY_ID[self.state.effect]
        if look == "custom" and self.state.power and not info.hardware:
            self._saved(look, "", False, ONLY_ON_SPEAKERS % info.label)
            return
        name = info.label if self.state.power else "Lights off"
        self.startup_row.set_sensitive(False)
        self.on_save_startup("current" if look == "custom" else look,
                             lambda ok, message: GLib.idle_add(self._saved, look, name, ok, message))

    def _saved(self, look, name, ok, message):
        self.startup_row.set_sensitive(True)
        self.startup_error.set_label(message)
        self.startup_error.set_visible(not ok)
        if ok:
            self.state.startup, self.state.startup_name = look, name if look == "custom" else ""
            self.on_change()
        self.refresh()  # on failure: back to what the speakers really have
        return False

    def _on_login(self, switch, _pspec):
        if self._building:
            return
        wanted = switch.get_active()
        try:
            autostart.set_enabled(wanted)
            self.error.set_visible(False)
        except OSError as e:
            self.error.set_label("Could not change the startup setting: %s" % e)
            self.error.set_visible(True)
            self.refresh()  # put the switch back to what is really on disk
