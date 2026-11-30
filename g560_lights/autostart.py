"""Start at login: a systemd user service that opens the app hidden.

A service rather than an XDG autostart entry, because compositors such as Hyprland
do not run ~/.config/autostart by themselves.
"""

import os

UNIT = "g560-hub.service"
TARGET = "graphical-session.target"
ENTRY = """[Unit]
Description=G560 Hub (speaker lights and equalizer)
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart=%h/.local/bin/g560-lights --background
# leave the equalizer's own process running when the app quits
KillMode=process

[Install]
WantedBy=graphical-session.target
"""


def _units():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "systemd", "user")


def path():
    return os.path.join(_units(), UNIT)


def _link():
    return os.path.join(_units(), TARGET + ".wants", UNIT)


def launcher():
    """The command the service runs (written by install.sh)."""
    return os.path.expanduser("~/.local/bin/g560-lights")


def is_enabled():
    return os.path.islink(_link())


def set_enabled(enabled):
    """Enable or disable the service. Raises OSError if the folder cannot be written."""
    if enabled:
        if not os.access(launcher(), os.X_OK):
            raise OSError("%s is missing. Run ./install.sh in the app's folder first." % launcher())
        os.makedirs(os.path.dirname(_link()), exist_ok=True)
        with open(path(), "w") as f:
            f.write(ENTRY)
        if not os.path.islink(_link()):
            os.symlink(path(), _link())  # what `systemctl --user enable` does
    else:
        for name in (_link(), path()):
            if os.path.lexists(name):
                os.unlink(name)
