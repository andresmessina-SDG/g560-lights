"""System-wide equalizer for the G560's audio output.

The speakers have no EQ of their own, so we run a PipeWire filter chain (built-in biquad
filters, no plugins) in front of the G560's output and make it the default. It runs as its
own small `pipewire -c` process, so it keeps working after the app closes and cannot take
the audio server down with it. Slider changes are sent to the running filter, so audio
never drops out.

The service below also watches for the speakers or the audio server going away, rebuilds
the filter, and moves apps back onto it.
"""

import cmath
import json
import math
import os
import signal
import subprocess
import threading
import time

SINK_NAME = "g560_eq"
OUTPUT_NAME = "g560_eq.output"  # the filter's own stream into the speakers
DESCRIPTION = "G560 EQ"  # the system saves the volume under this name
G560_MATCH = "G560"  # in the sink's name (USB) or description (Bluetooth)
BASS_HZ = 100.0
BASS_MAX_DB = 12.0
BASS_Q = 0.7
BAND_Q = 1.41  # about one octave per band
RATE = 48000.0  # the audio server's sample rate, for the filter maths

# Loudness: at low volume the ear hears less bass (and a little less treble) than the music has
# (ISO 226 equal-loudness contours), so the filter adds some back as the volume goes down.
LOUD_LOW_HZ, LOUD_HIGH_HZ = 100.0, 10000.0
LOUD_FROM_DB = -10.0  # listening level (dB below full volume) where it starts
LOUD_BASS_PER_DB, LOUD_TREBLE_PER_DB = 0.2, 0.05
LOUD_BASS_MAX, LOUD_TREBLE_MAX = 10.0, 3.0
GRAPH = 2  # bump when the filter graph changes: a running filter with an older graph is rebuilt
START_TIMEOUT = 5.0

# The 10 sliders: one peaking filter each, at octave centres.
UI_BANDS = (31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
MAX_DB = 12.0
PREAMP_DB = 12.0  # preamp range, +/-

# dB at 31, 63, 125, 250, 500, 1k, 2k, 4k, 8k, 16k
PRESETS = {
    "Flat": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "Loudness": (7, 5, 2, 0, -1, -1, 0, 2, 4, 6),
    "Bass boost": (8, 7, 5, 3, 1, 0, 0, 0, 0, 0),
    "Less bass": (-6, -5, -3, -1, 0, 0, 0, 0, 0, 0),
    "Treble boost": (0, 0, 0, 0, 0, 1, 2, 4, 6, 7),
    "Vocal": (-4, -3, -2, 0, 2, 4, 5, 3, 1, 0),
    "Movie": (5, 4, 2, 0, 0, 2, 3, 2, 2, 1),
    "Gaming": (-2, -2, -1, -1, 0, 2, 4, 5, 3, 1),
    "Rock": (5, 4, 3, 1, -1, -1, 1, 3, 4, 5),
    "Pop": (-2, -1, 1, 3, 4, 3, 1, -1, -2, -2),
    "Jazz": (3, 2, 1, 2, -1, -1, 0, 1, 2, 3),
    "Classical": (4, 3, 2, 1, 0, 0, 0, -1, -2, -3),
    "Electronic": (6, 5, 2, 0, -2, 2, 1, 2, 5, 6),
}


class EqError(Exception):
    pass


# ---------------------------------------------------------------- the maths
def clamp_gains(gains):
    return tuple(max(-MAX_DB, min(MAX_DB, float(g))) for g in gains)


def clamp_bass(bass):
    return max(0.0, min(BASS_MAX_DB, float(bass)))


def _peaking(f0, gain, q):
    """Biquad coefficients (b, a), as PipeWire's bq_peaking computes them (RBJ cookbook)."""
    A, w0 = 10 ** (gain / 40.0), 2 * math.pi * f0 / RATE
    alpha, c = math.sin(w0) / (2 * q), math.cos(w0)
    return (1 + alpha * A, -2 * c, 1 - alpha * A), (1 + alpha / A, -2 * c, 1 - alpha / A)


def _lowshelf(f0, gain, q):
    """Biquad coefficients (b, a), as PipeWire's bq_lowshelf computes them (RBJ cookbook)."""
    A, w0 = 10 ** (gain / 40.0), 2 * math.pi * f0 / RATE
    alpha, c = math.sin(w0) / (2 * q), math.cos(w0)
    k = 2 * math.sqrt(A) * alpha
    return ((A * ((A + 1) - (A - 1) * c + k), 2 * A * ((A - 1) - (A + 1) * c), A * ((A + 1) - (A - 1) * c - k)),
            ((A + 1) + (A - 1) * c + k, -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - k))


def _highshelf(f0, gain, q):
    """Biquad coefficients (b, a), as PipeWire's bq_highshelf computes them (RBJ cookbook)."""
    A, w0 = 10 ** (gain / 40.0), 2 * math.pi * f0 / RATE
    alpha, c = math.sin(w0) / (2 * q), math.cos(w0)
    k = 2 * math.sqrt(A) * alpha
    return ((A * ((A + 1) + (A - 1) * c + k), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - k)),
            ((A + 1) - (A - 1) * c + k, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - k))


def loudness(level_db):
    """(bass dB, treble dB) to add when listening `level_db` below full volume, in 0.5 dB steps."""
    quieter = max(0.0, LOUD_FROM_DB - level_db)
    step = lambda v: round(v * 2) / 2.0
    return (step(min(LOUD_BASS_MAX, quieter * LOUD_BASS_PER_DB)), step(min(LOUD_TREBLE_MAX, quieter * LOUD_TREBLE_PER_DB)))


def response(ui_gains, freqs, bass=0.0, loud=(0.0, 0.0)):
    """dB the filter changes each of `freqs` by, before the overall level. The same maths the
    audio server runs, so neighbouring bands add up where they overlap, as they do in the sound."""
    filters = [_peaking(f0, g, BAND_Q) for f0, g in zip(UI_BANDS, clamp_gains(ui_gains)) if g]
    if clamp_bass(bass):
        filters.append(_lowshelf(BASS_HZ, clamp_bass(bass), BASS_Q))
    if loud[0]:
        filters.append(_lowshelf(LOUD_LOW_HZ, loud[0], 0.7))
    if loud[1]:
        filters.append(_highshelf(LOUD_HIGH_HZ, loud[1], 0.7))
    out = []
    for f in freqs:
        z = cmath.exp(-2j * math.pi * f / RATE)
        out.append(sum(20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)))
                       for b, a in filters))
    return out


# Where the largest boost is looked for: 10 Hz to 20 kHz in 1/24 octave steps, and every band centre.
PEAK_FREQS = tuple(10 * 2 ** (i / 24.0) for i in range(265)) + UI_BANDS


def headroom(ui_gains, bass=0.0, loud=(0.0, 0.0), volume_db=0.0):
    """dB the whole signal is lowered by, so the filter's largest boost cannot clip.

    The loudness boost only comes with the volume turned down, and the equalizer's own volume
    (`volume_db`) lowers the signal before it reaches the speakers: only what that does not
    already cover is taken back."""
    peak = max(0.0, max(response(ui_gains, PEAK_FREQS, bass)))
    if any(loud):
        peak = max(peak, max(response(ui_gains, PEAK_FREQS, bass, loud)) + min(0.0, volume_db))
    return -math.ceil(round(peak * 10, 6)) / 10.0  # rounded up to 0.1 dB: a little margin between the steps


def clamp_preamp(preamp):
    return max(-PREAMP_DB, min(PREAMP_DB, float(preamp)))


def master_gain(ui_gains, preamp=0.0, bass=0.0, loud=(0.0, 0.0), volume_db=0.0):
    """Overall level change in dB: the automatic headroom plus the user's preamp."""
    return max(-24.0, min(24.0, headroom(ui_gains, bass, loud, volume_db) + clamp_preamp(preamp)))


def params(ui_gains, preamp=0.0, bass=0.0, loud=(0.0, 0.0), volume_db=0.0):
    """{filter control name: value} for the running filter."""
    out = {"band%d:Gain" % i: round(g, 2) for i, g in enumerate(clamp_gains(ui_gains))}
    out["bass:Gain"] = round(clamp_bass(bass), 2)
    out["loud_low:Gain"], out["loud_high:Gain"] = float(loud[0]), float(loud[1])
    out["level:Mult"] = round(10 ** (master_gain(ui_gains, preamp, bass, loud, volume_db) / 20.0), 5)
    return out


def filter_config(master, values):
    """The `pipewire -c` configuration for a filter that plays into `master`."""
    def node(name, label, control):
        return {"type": "builtin", "name": name, "label": label, "control": control}

    nodes = [node("band%d" % i, "bq_peaking", {"Freq": float(f), "Q": BAND_Q, "Gain": values["band%d:Gain" % i]})
             for i, f in enumerate(UI_BANDS)]
    nodes.append(node("bass", "bq_lowshelf", {"Freq": BASS_HZ, "Q": BASS_Q, "Gain": values["bass:Gain"]}))
    nodes.append(node("loud_low", "bq_lowshelf", {"Freq": LOUD_LOW_HZ, "Q": 0.7, "Gain": values["loud_low:Gain"]}))
    nodes.append(node("loud_high", "bq_highshelf", {"Freq": LOUD_HIGH_HZ, "Q": 0.7, "Gain": values["loud_high:Gain"]}))
    nodes.append(node("level", "linear", {"Mult": values["level:Mult"], "Add": 0.0}))
    links = [{"output": a["name"] + ":Out", "input": b["name"] + ":In"} for a, b in zip(nodes, nodes[1:])]
    chain = {
        "node.description": DESCRIPTION,
        "filter.graph": {"nodes": nodes, "links": links},
        "audio.channels": 2,
        "audio.position": ["FL", "FR"],
        "capture.props": {"node.name": SINK_NAME, "media.class": "Audio/Sink"},
        # Never fall back to another output (that could be the filter itself); linger, so that it
        # reconnects when the speakers come back (replug, standby) even with the app closed.
        "playback.props": {"node.name": OUTPUT_NAME, "node.passive": True,
                           "node.dont-fallback": True, "node.linger": True, "target.object": master},
    }
    conf = {
        "context.spa-libs": {"audio.convert.*": "audioconvert/libspa-audioconvert",
                             "support.*": "support/libspa-support"},
        "context.modules": [
            {"name": "libpipewire-module-rt", "flags": ["ifexists", "nofail"]},
            {"name": "libpipewire-module-protocol-native"},
            {"name": "libpipewire-module-client-node"},
            {"name": "libpipewire-module-adapter"},
            {"name": "libpipewire-module-filter-chain", "args": chain},
        ],
    }
    return "\n".join("%s = %s" % (key, json.dumps(value, indent=2)) for key, value in conf.items()) + "\n"


def matching_preset(gains):
    gains = tuple(round(float(g), 1) for g in gains)
    for name, values in PRESETS.items():
        if gains == tuple(float(v) for v in values):
            return name
    return None


MAX_PROFILES = 24
MAX_PROFILE_NAME = 24


def profile_matches(profile, gains, preamp):
    """True if a saved custom profile is exactly the current curve and preamp."""
    return (
        [round(float(g), 2) for g in profile["gains"]] == [round(float(g), 2) for g in gains]
        and round(float(profile["preamp"]), 2) == round(float(preamp), 2)
    )


def valid_profile_name(name, existing=()):
    """(ok, message) for a name the user typed. Existing custom names may be overwritten."""
    name = name.strip()
    if not name:
        return False, "Give the preset a name."
    if len(name) > MAX_PROFILE_NAME:
        return False, "Use %d characters or fewer." % MAX_PROFILE_NAME
    if name.lower() in {p.lower() for p in PRESETS}:
        return False, "That is a built-in preset name."
    if name not in existing and len(list(existing)) >= MAX_PROFILES:
        return False, "You can keep up to %d presets." % MAX_PROFILES
    return True, ""


def conflicting_apps():
    """Other audio-effects apps that also grab streams (they fight over them)."""
    found = []
    for name in ("pulseeffects", "easyeffects"):
        try:
            if subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0:
                found.append(name)
        except OSError:
            pass
    return found


# ------------------------------------------------------- talking to PipeWire
def _run(*command):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        raise EqError("%s not found (install pipewire and libpulse)" % command[0])
    except subprocess.TimeoutExpired:
        raise EqError("The audio server did not answer")
    if result.returncode != 0:
        raise EqError((result.stderr or result.stdout).strip() or "%s failed" % command[0])
    return result.stdout


class FilterProcess:
    """The `pipewire -c` process that holds the filter. Found again through a pid file."""

    def __init__(self, directory=None):
        directory = directory or os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "g560-hub")
        self.conf = os.path.join(directory, "eq.conf")
        self.state = os.path.join(directory, "eq.json")

    def _saved(self):
        try:
            with open(self.state) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _pid(self):
        pid = self._saved().get("pid")
        try:  # make sure the pid is still our filter and not a recycled number
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                return pid if self.conf.encode() in f.read().split(b"\0") else None
        except (OSError, TypeError):
            return None

    def master(self):
        """The output the running filter plays into, or None if it is not running."""
        return self._saved().get("master") if self._pid() else None

    def graph(self):
        """Which filter graph the running filter has (None: one from before graphs were numbered)."""
        return self._saved().get("graph")

    def start(self, master, text):
        self.stop()
        os.makedirs(os.path.dirname(self.conf), mode=0o700, exist_ok=True)
        with open(self.conf, "w") as f:
            f.write(text)
        try:
            child = subprocess.Popen(["pipewire", "-c", self.conf], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            raise EqError("Could not start the equalizer: %s" % e)
        threading.Thread(target=child.wait, daemon=True).start()  # reap it when it exits
        with open(self.state, "w") as f:
            json.dump({"pid": child.pid, "master": master, "graph": GRAPH}, f)

    def stop(self):
        pid = self._pid()
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            deadline = time.monotonic() + 2.0
            while self._pid() and time.monotonic() < deadline:
                time.sleep(0.02)
        try:
            os.unlink(self.state)
        except OSError:
            pass


class PipeWireEq:
    """The EQ filter. `run` and `process` are injectable so the command flow is testable."""

    def __init__(self, master=None, manage_default=True, run=_run, process=None):
        self.master = master
        self.manage_default = manage_default
        self.run = run
        self.process = process or FilterProcess()
        self.routed = set()  # apps' streams last seen on the EQ: to bring back after a loss

    # -- queries
    def _list(self, what):
        try:
            return json.loads(self.run("pactl", "-f", "json", "list", what))
        except ValueError:
            raise EqError("Could not read the list of %s from the audio server" % what)

    def _sinks(self):
        return {s["name"]: s for s in self._list("sinks")}

    def find_master(self):
        """The G560's own output (USB preferred over Bluetooth)."""
        if self.master:
            return self.master
        found = [name for name, sink in self._sinks().items() if name != SINK_NAME
                 and (G560_MATCH in name or G560_MATCH in (sink.get("description") or ""))]
        if not found:
            raise EqError("G560 audio output not found. Is it plugged in or connected?")
        return sorted(found, key=lambda n: not n.startswith("alsa_output"))[0]

    def is_active(self):
        return self.process.master() is not None

    def _own_stream(self):
        return next((i for i in self._list("sink-inputs")
                     if i.get("properties", {}).get("node.name") == OUTPUT_NAME), None)

    def healthy(self):
        """True if the filter runs and is connected to the speakers."""
        try:
            master = self.find_master()
            if self.process.master() != master or self.process.graph() != GRAPH:
                return False
            sinks, own = self._sinks(), self._own_stream()
            return SINK_NAME in sinks and master in sinks and own is not None and own["sink"] == sinks[master]["index"]
        except EqError:
            return False

    def _streams_on(self, names):
        """Ids of app streams currently playing into one of the sinks `names`."""
        sinks = self._sinks()
        wanted = {sinks[n]["index"] for n in names if n in sinks}
        return [str(i["index"]) for i in self._list("sink-inputs")
                if i["sink"] in wanted and i.get("properties", {}).get("node.name") != OUTPUT_NAME]

    def _app_streams(self):
        return [str(i["index"]) for i in self._list("sink-inputs")
                if i.get("properties", {}).get("node.name") != OUTPUT_NAME]

    def _output(self):
        """Where apps play: the equalizer while it runs (what the volume keys change), else the speakers."""
        return SINK_NAME if self.is_active() else self.find_master()

    def volume(self, sink=None):
        """(percent, muted), or None."""
        try:
            sink = sink or self._output()
            vol = self.run("pactl", "get-sink-volume", sink)
            mute = self.run("pactl", "get-sink-mute", sink)
        except EqError:
            return None
        for token in vol.replace("/", " ").split():
            if token.endswith("%") and token[:-1].isdigit():
                return int(token[:-1]), "yes" in mute
        return None

    def _db(self, sink):
        """The sink's volume in dB (its first channel), or None."""
        try:
            out = self.run("pactl", "get-sink-volume", sink)
        except EqError:
            return None
        words = out.replace(",", " ").split()
        for i, word in enumerate(words[1:], 1):
            if word == "dB":
                try:
                    return max(-100.0, float(words[i - 1]))  # "-inf" for 0%
                except ValueError:
                    return None
        return None

    def levels_db(self):
        """(equalizer's volume, speakers' own volume) in dB, or None: how loud you are listening."""
        if not self.is_active():
            return None
        try:
            ours, theirs = self._db(SINK_NAME), self._db(self.find_master())
        except EqError:
            return None
        return None if ours is None or theirs is None else (ours, theirs)

    def set_volume(self, percent):
        self.run("pactl", "set-sink-volume", self._output(), "%d%%" % max(0, min(100, percent)))

    def speaker_limit(self):
        """The speakers' own level if it is holding the equalizer's output back, else None."""
        try:
            if not self.is_active():
                return None
            found = self.volume(self.find_master())
        except EqError:
            return None
        return found[0] if found and found[0] < 100 else None

    # The speakers' volume and the equalizer's multiply. Loudness can move between the two, but
    # always by lowering one before raising the other, so nothing gets louder on the way.
    def _set_sink_volume(self, sink, percent):
        self.run("pactl", "set-sink-volume", sink, "%d%%" % percent)

    def remove_cap(self):
        """Speakers to 100% and the equalizer lowered to match: same loudness, room to turn up."""
        limit, ours = self.speaker_limit(), self.volume(SINK_NAME)
        if limit is None or ours is None:
            return
        master = self.find_master()
        self._set_sink_volume(SINK_NAME, ours[0] * limit // 100)
        self._set_sink_volume(master, 100)

    def _hand_down(self, master):
        """Before the equalizer goes away: put its loudness on the speakers, so sound reaching them
        directly is no louder. Returns (equalizer, speakers) as they were, or None if unchanged."""
        ours, theirs = self.volume(SINK_NAME), self.volume(master)
        if not ours or not theirs or ours[0] >= 100:
            return None
        self._set_sink_volume(master, ours[0] * theirs[0] // 100)
        self._set_sink_volume(SINK_NAME, 100)
        return ours[0], theirs[0]

    def server_id(self):
        """Identifies the running audio server (its pid): changes when it restarts."""
        try:
            with open(os.path.join(os.environ.get("XDG_RUNTIME_DIR", ""), "pulse", "pid")) as f:
                return f.read().strip()
        except OSError:
            return None

    def note_routed(self):
        """Remember which apps are using the EQ, so they can be brought back if it is lost."""
        if self.is_active():
            self.routed = set(self._streams_on([SINK_NAME]))

    # -- actions
    def _move(self, streams, sink):
        for stream in sorted(streams, key=int):
            try:
                self.run("pactl", "move-sink-input", stream, sink)
            except EqError:
                pass  # the stream ended in the meantime

    def apply(self, ui_gains, preamp=0.0, bass=0.0, rebuild=False, loud=(0.0, 0.0), volume_db=0.0):
        """Turn the EQ on, or send new settings to the running filter."""
        try:
            master = self.find_master()
        except EqError:
            self.process.stop()  # nothing to play into: do not leave an idle filter behind
            raise
        values = params(ui_gains, preamp, bass, loud, volume_db)
        if not rebuild and self.healthy():
            pairs = " ".join('"%s" %s' % item for item in values.items())
            self.run("pw-cli", "set-param", SINK_NAME, "Props", "{ params = [ %s ] }" % pairs)
            return
        if master not in self._sinks():
            raise EqError("G560 audio output not found. Is it plugged in or connected?")

        was_running = self.is_active()
        held = self._hand_down(master) if was_running else None  # apps play direct while it restarts
        self.process.start(master, filter_config(master, values))
        deadline = time.monotonic() + START_TIMEOUT
        while not self.healthy():
            if time.monotonic() > deadline:
                self.process.stop()
                raise EqError("Could not start the equalizer")
            time.sleep(0.05)

        # Its volume is left to the system, which restores the level the user last set.
        if self.manage_default:
            self.run("pactl", "set-default-sink", SINK_NAME)
        streams = set(self._streams_on([master, SINK_NAME]))
        if not was_running and self.routed:
            # The filter was lost (speakers unplugged, audio server restarted) and the system moved
            # the apps elsewhere: bring back the ones that were using the EQ.
            streams |= self.routed & set(self._app_streams())
        self._move(streams, SINK_NAME)
        self.routed = streams
        if held:  # a rebuild: back to how the volumes were
            self._set_sink_volume(SINK_NAME, held[0])
            self._set_sink_volume(master, held[1])

    def remove(self):
        """Turn the EQ off and hand everything back to the speakers."""
        self.routed = set()
        if not self.is_active():
            return
        try:
            master = self.find_master()
            self._hand_down(master)
            if self.manage_default and self.run("pactl", "get-default-sink").strip() == SINK_NAME:
                self.run("pactl", "set-default-sink", master)
            self._move(self._streams_on([SINK_NAME]), master)
        finally:
            self.process.stop()

    def reset_audio(self):
        """Emergency: drop the filter, make the speakers the default, put every app on them."""
        try:
            if self.is_active():
                self._hand_down(self.find_master())
        except EqError:
            pass
        self.process.stop()  # this must work even with the speakers gone
        self.routed = set()
        try:
            master = self.find_master()
        except EqError as e:
            raise EqError("The equalizer was removed. %s" % e)
        self.run("pactl", "set-default-sink", master)
        streams = self._app_streams()
        self._move(streams, master)
        return master, len(streams)


class NullEqService:
    """Does nothing; used in dry-run mode so a test build never touches the real audio setup."""

    def start(self, enabled, gains, preamp=0.0, bass=0.0, loudness=False):
        pass

    def stop(self):
        pass

    def set(self, enabled, gains, preamp=0.0, bass=0.0, loudness=False):
        pass

    def reconnect(self):
        pass


class EqService:
    """Background worker: latest settings win, and a lost filter is rebuilt by itself.

    The filter lives in the audio server, so it keeps working after the app closes. While the
    app runs it notices when the filter has gone (speakers unplugged or powered off, audio
    server restarted), rebuilds it, and moves the apps back onto it. If the audio server keeps
    restarting with the EQ on, it switches the EQ off rather than loop and cut your sound.
    """

    CRASH_WINDOW = 120.0  # seconds
    CRASH_LIMIT = 2  # audio-server restarts within the window before giving up

    def __init__(self, on_status=None, eq=None, on_crash_loop=None, poll=2.0, now=time.monotonic):
        self.eq = eq or PipeWireEq()
        self.on_status = on_status or (lambda ok, message: None)
        self.on_crash_loop = on_crash_loop or (lambda message: None)
        self.poll = poll
        self.now = now
        self._want = (False, tuple([0.0] * len(UI_BANDS)), 0.0, 0.0)
        self._applied = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._quit = threading.Event()
        self._thread = None
        self._status = None
        self._force = False
        self._tripped = False
        self._restarts = []
        self._sid = None
        self._down = False
        self._loudness = False
        self._watcher = None  # `pactl subscribe`: wakes us when a volume changes

    def start(self, enabled, gains, preamp=0.0, bass=0.0, loudness=False):
        self.set(enabled, gains, preamp, bass, loudness)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        threading.Thread(target=self._watch_volumes, daemon=True).start()

    def stop(self):
        self._quit.set()
        self._wake.set()
        watcher = self._watcher
        if watcher:
            watcher.terminate()
        if self._thread:
            self._thread.join(timeout=3)

    def set(self, enabled, gains, preamp=0.0, bass=0.0, loudness=False):
        with self._lock:
            if enabled and not self._want[0]:  # switched on by the user: a fresh start
                self._tripped = False
                self._restarts = []
            self._want = (bool(enabled), clamp_gains(gains), clamp_preamp(preamp), clamp_bass(bass))
            self._loudness = bool(loudness)
        self._wake.set()

    def _watch_volumes(self):
        """Volume keys change the loudness boost right away, not at the next check."""
        while not self._quit.is_set():
            try:
                self._watcher = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE,
                                                 stderr=subprocess.DEVNULL, text=True)
            except OSError:
                return
            for line in self._watcher.stdout:
                if self._loudness and "'change' on sink #" in line:
                    self._wake.set()
            self._watcher.wait()
            self._quit.wait(2.0)  # the audio server restarted: subscribe again

    def reconnect(self):
        """Manual: rebuild the filter now, even if it looks fine."""
        with self._lock:
            self._tripped = False
            self._restarts = []
            self._force = True
        self._wake.set()

    def _report(self, ok, message=""):
        if (ok, message) != self._status:
            self._status = (ok, message)
            self.on_status(ok, message)

    AWAY = ("The speakers are off, asleep or unplugged. The equalizer comes back by itself when they return; "
            "until then your sound plays from another output.")

    @staticmethod
    def friendly(message):
        low = message.lower()
        if "not found" in low and "g560" in low:
            return EqService.AWAY
        if "connection" in low and ("fail" in low or "refused" in low or "terminated" in low):
            return "The audio server restarted. Reconnecting the equalizer\u2026"
        return message

    def _note_restart(self):
        """The audio server restarted while the EQ was on. Returns True if we should stop trying."""
        t = self.now()
        self._restarts = [x for x in self._restarts if t - x < self.CRASH_WINDOW] + [t]
        if len(self._restarts) >= self.CRASH_LIMIT:
            self._tripped = True
            self.on_crash_loop(
                "The audio server restarted %d times in a row with the equalizer on, so it was switched off "
                "to keep your sound working. Try a gentler curve; turn it on again whenever you like." % len(self._restarts))
            return True
        return False

    def _ensure(self, gains, preamp, bass, force):
        sid = self.eq.server_id()
        restarted = False
        if sid is not None and self._sid is not None and sid != self._sid:
            restarted = True
        if self._down:  # the audio server was unreachable and is back
            restarted = True
        self._sid, self._down = sid, False
        if restarted and self._note_restart():
            return
        loud, volume_db = (0.0, 0.0), 0.0
        if self._loudness:
            levels = self.eq.levels_db()
            if levels:
                loud, volume_db = loudness(sum(levels)), round(levels[0])
        wanted = (gains, preamp, bass, loud, volume_db)
        if force or self._applied != wanted or not self.eq.healthy():
            self.eq.apply(gains, preamp, bass, rebuild=force, loud=loud, volume_db=volume_db)
            self._applied = wanted
        self.eq.note_routed()

    def _run(self):
        while not self._quit.is_set():
            with self._lock:
                enabled, gains, preamp, bass = self._want
                force, self._force = self._force, False
            try:
                if enabled:
                    if not self._tripped:
                        self._ensure(gains, preamp, bass, force)
                elif self._applied is not None or self.eq.is_active():
                    self.eq.remove()
                    self._applied = None
                self._report(True)
            except EqError as e:
                self._applied = None
                if "connection" in str(e).lower():
                    self._down = True
                self._report(False, self.friendly(str(e)))
            self._wake.wait(self.poll if enabled else 60.0)
            self._wake.clear()
