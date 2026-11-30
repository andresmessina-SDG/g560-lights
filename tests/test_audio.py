import math
import unittest
from array import array

from g560_lights import audio, config, effects


def tone(hz, seconds=0.2, amp=8000):
    n = int(audio.RATE * seconds)
    return array("h", [int(amp * math.sin(2 * math.pi * hz * i / audio.RATE)) for i in range(n)])


class BandTests(unittest.TestCase):
    def levels(self, hz):
        state = [0.0, 0.0, 0.0]
        audio.band_levels(tone(hz, 0.1), state)  # let the filters settle
        return audio.band_levels(tone(hz), state)

    def test_a_kick_is_bass(self):
        bass, treble = self.levels(60)
        self.assertGreater(bass, treble * 10)

    def test_a_cymbal_is_treble(self):
        bass, treble = self.levels(6000)
        self.assertGreater(treble, bass * 10)

    def test_the_filters_continue_across_chunks(self):
        state = [0.0, 0.0, 0.0]
        whole = audio.band_levels(tone(60, 0.4), list(state))
        audio.band_levels(tone(60, 0.2), state)
        self.assertAlmostEqual(audio.band_levels(tone(60, 0.2), state)[0], whole[0], delta=whole[0] * 0.25)


class MusicMappingTests(unittest.TestCase):
    def test_bass_lights_the_rings_and_treble_the_small_lights(self):
        s = config.State(effect="audio", zone_colors=[(255, 255, 255)] * 4, speed=50)
        kick = effects.render(s, 0.0, audio=(1.0, 1.0, 0.0, 0.0))
        hat = effects.render(s, 0.0, audio=(0.0, 0.0, 1.0, 1.0))
        rings, small = (2, 3), (0, 1)
        self.assertTrue(all(max(kick[z]) > 200 for z in rings) and all(max(kick[z]) < 40 for z in small))
        self.assertTrue(all(max(hat[z]) > 200 for z in small) and all(max(hat[z]) < 40 for z in rings))


if __name__ == "__main__":
    unittest.main()
