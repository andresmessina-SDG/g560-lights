<div align="center">

<img src="data/g560-lights.svg" width="96" alt="G560 Lights icon">

# G560 Lights

**The missing Linux app for Logitech G560 gaming speakers.**
Lights, effects and a 10-band equalizer in a small GTK 4 / libadwaita window.

![Linux](https://img.shields.io/badge/Linux-Ubuntu%20%2F%20Debian-E95420?logo=ubuntu&logoColor=white)
![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![GTK](https://img.shields.io/badge/GTK%204-libadwaita-4A86CF?logo=gnome&logoColor=white)
![Audio](https://img.shields.io/badge/audio-PulseAudio-8A2BE2)
![License](https://img.shields.io/badge/license-MIT-green)

`colour wheel` · `8 effects` · `per-light colours` · `equalizer` · `CLI` · `no sudo`

</div>

---

## ✨ Why

Logitech ships G HUB for Windows and macOS only. On Linux the G560 stays stuck on whatever it was last set to, and
forgets even that when powered off. **G560 Lights** fills the gap:

| | |
|---|---|
| 🌈 **8 lighting effects** | From a calm static colour to lights that pulse with your music. |
| 🎯 **Per-light colours** | Colour all four lights at once, or each one on its own. |
| 🎚️ **10-band equalizer** | Presets, your own profiles, and a preamp, for speakers that have no EQ. |
| 🔁 **Remembers everything** | Restores your lights and EQ at login, and again after the speakers reconnect. |
| ⌨️ **Command line** | Drop-in compatible with `g560-led`, no `sudo` needed. |

---

## 🌈 Effects

| Effect | Runs on | What it does |
|---|---|---|
| 🟦 **Static** | speakers | One colour, or a different colour for each of the four lights |
| 🫁 **Breathe** | speakers | Fades your colours in and out |
| 🌈 **Spectrum** | speakers | Cycles through every colour |
| 🌊 **Wave** | app | A rainbow travelling across the speakers |
| 🎨 **Gradient** | app | Blends from a colour (per light) to a second colour |
| ⚡ **Flash** | app | The big and small lights flash in turn (limited to 6 flashes a second) |
| 🕯️ **Candle** | app | Warm, uneven flicker |
| 🎵 **Music** | app | Pulses with what you are playing, in the colour you pick; optionally shifts to a second colour when loud (PulseAudio / PipeWire-Pulse) |

> 💾 **Each effect remembers its own colours**, so Static can stay cyan while Candle stays orange.

### 🎯 Per-light colours

Every effect that has a colour (Static, Breathe, Gradient, Flash, Candle, Music) can colour the four lights separately.
In the **Color** section pick **All** to set everything at once, or pick one light:

```text
      LEFT SPEAKER                RIGHT SPEAKER
   ┌──────────────┐            ┌──────────────┐
   │   ◯  front   │            │   front  ◯   │   ← small round light
   │  (( rear ))  │            │  (( rear ))  │   ← big glow around the grille
   └──────────────┘            └──────────────┘
```

Clicking a light in the speaker preview selects it too.

### 🌙 What happens when you close the window

- **"Runs on speakers"** effects keep going on their own.
- **"Runs on app"** effects are animated by the app, which keeps running in the background. Open it again from the app
  menu. **Quit** is in the ☰ menu.
- **Start at login** (Settings tab): the app opens hidden at login and restores your lights and equalizer, because the
  speakers forget their lights when powered off.

Settings are saved in `~/.config/g560-lights/config.json`.

---

## 🎚️ Equalizer

The **Equalizer** tab is a **10-band graphic EQ** (31 Hz to 16 kHz, ±12 dB) with a **Pre** (preamp) slider that raises
or lowers the overall level.

- **13 presets:** Flat, Loudness, Bass boost, Less bass, Treble boost, Vocal, Movie, Gaming, Rock, Pop, Jazz,
  Classical, Electronic.
- **Your own profiles:** shape a curve, press *Save as profile…*, and it appears next to the presets. Select it to
  load it, and press *Delete profile* to remove it.

### 🔧 How it works

The speakers have no EQ of their own, so the app places an audio filter between your apps and the G560:

```mermaid
flowchart LR
    A[🎧 Your apps] --> B["EQ filter<br/>module-ladspa-sink<br/>caps Eq10X2"]
    B --> C[🔊 G560 speakers]
```

- The filter becomes the default output. **Running apps are moved across**, so nothing needs restarting.
- Changes are swapped in **without a dropout**.
- The filter lives in the audio server and **keeps working after you close the app**.
- **Boosts lower the overall level** by the largest boost, so peaks cannot clip. Use **Pre** to bring it back up (too
  far and loud music can distort).
- Like most graphic EQs, the bands are broad and overlap. Presets track their curve closely, while one slider moved
  alone sounds softer than its number.

### 🛟 If the sound drops out

While the app is open it checks the filter every couple of seconds. If the speakers disappear (USB cable, power) or the
audio server restarts, it **rebuilds the filter by itself** and moves your apps back onto it. The Equalizer tab shows
what happened, with **Reconnect now** and **Turn EQ off** buttons.

If the audio server restarts twice within two minutes with the EQ on, the app switches the EQ off instead of looping,
and tells you so. As a last resort, from any terminal:

```bash
g560-lights eq-reset      # removes the filter and puts every app back on the speakers
```

<details>
<summary><b>🤔 Why the <code>caps</code> plugin?</b></summary>

The filter runs inside PulseAudio's real-time audio thread. If that thread runs too long, the kernel kills the whole
audio server, and every app loses sound. The ZamGEQ31 plugin did this unpredictably (it died within a second of
playback with most presets). `caps` survived every stress test, including 40 random extreme curves while music was
playing.
</details>

> ⚠️ **PulseEffects / EasyEffects** also grab audio streams, and the two will fight, so use one or the other.
> The EQ needs PulseAudio (PipeWire's PulseAudio layer is untested) and the `caps` package (`sudo apt install caps`;
> the `.deb` depends on it).

---

## 📦 Install (Ubuntu / Debian)

```bash
./packaging/build-deb.sh
sudo apt install ./dist/g560-lights_0.1.0_all.deb
```

✅ The package installs a **udev rule**, so your user can talk to the speakers without root.
If the app says **"No permission"**, unplug and replug the speakers' USB cable.

<details>
<summary><b>🐍 Run from a checkout without installing</b></summary>

```bash
sudo cp data/70-g560-lights.rules /etc/udev/rules.d/   # still needed once
python3 -m g560_lights
```

Dependencies: `python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 pulseaudio-utils caps`
</details>

---

## ⌨️ Command line

Compatible with `g560-led`, **no `sudo` needed**:

```bash
g560-lights solid 00ffff
g560-lights breathe ff0000 [rate_ms [brightness]]
g560-lights cycle [rate_ms [brightness]]
g560-lights off
g560-lights --background     # start hidden and apply saved settings
g560-lights --tab eq         # open on a tab: lights, eq or settings
g560-lights eq-reset         # emergency: remove the equalizer, put all sound back on the speakers
```

---

## 🛠️ Develop

```bash
python3 -m unittest discover -s tests
G560_TEST_PULSE=1 python3 -m unittest tests.test_eq_integration   # real audio on a private PulseAudio server (needs caps)
G560_TEST_UI=1 python3 -m unittest tests.test_ui_smoke            # drives the real widgets (opens a window)
```

🧪 **Safe test runs.** Run a test build without touching the speakers or your audio setup, and without handing off to
a copy of the app you have open:

```bash
G560_LIGHTS_DRY_RUN=1 python3 -m g560_lights
```

---

## 🙏 Credits

The USB protocol comes from [g560-led](https://github.com/claudiosanches/g560-led) by Claudio Sanches, itself based on
g810-led. MIT licensed.

<div align="center">

---

**Light it up. 🔊✨**

</div>
