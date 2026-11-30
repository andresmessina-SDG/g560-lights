# G560 Hub

Lights and sound for Logitech G560 speakers on Linux (Arch/CachyOS with PipeWire).
A fork of [G560 Lights](https://github.com/AakashSehrawat95/g560-lights) (MIT).

## What it does

- **Lighting:** static, breathe, spectrum, wave, gradient, flash, candle, music and screen sync,
  with per-light colors. Music puts the bass on the big rings and the treble on the small lights.
- **A window lit by your speakers:** a soft glow in their live colors fills the window, and the
  accent color follows the color you picked.
- **Speakers' own settings:** their brightness (also the G button, which the app follows), and the
  lighting they show when they power on (Settings).
- **Sound:** speaker volume, bass boost, 10-band equalizer with presets (PipeWire's built-in filters),
  a live spectrum of what is playing, and loudness that adds back bass and treble at low volume.
  The curve shown is the filter's exact response, and boosts lower the level so nothing distorts.
- **Profiles:** save lighting and sound together and switch in one click.

Lighting needs the **USB cable**. The sound page also works over Bluetooth. When the speakers
switch off or go to standby, lights and equalizer come back by themselves when they return.
Not possible: DTS:X surround and the hardware subwoofer level.

## Install

```sh
./install.sh        # launcher and menu entry, no root; prints any root commands still needed
```

Needs: python-gobject, gtk4, libadwaita, pipewire-pulse, libpulse; grim for screen sync and
python-numpy for the live spectrum (both optional).

Run it from this folder without installing: `python -m g560_lights`.
If sound ever gets stuck: `g560-lights eq-reset`.

## Tests

```sh
python -m unittest discover -s tests
G560_TEST_PIPEWIRE=1 python -m unittest tests.test_eq_integration   # silent, uses a throwaway output

gtk4-broadwayd :7 &                                                 # keeps test windows off your screen
GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 G560_TEST_UI=1 python -m unittest tests.test_ui_smoke
```

`packaging/build-deb.sh` is left over from upstream and has not been updated for this fork.
