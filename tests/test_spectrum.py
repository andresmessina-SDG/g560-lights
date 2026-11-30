import math
import unittest

from g560_lights import spectrum


@unittest.skipUnless(spectrum.available(), "needs numpy")
class SpectrumTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        self.np = np
        self.s = spectrum.Spectrum()
        self.t = np.arange(spectrum.SIZE) / spectrum.RATE

    def band(self, hz):
        return min(range(len(spectrum.CENTERS)), key=lambda i: abs(math.log2(spectrum.CENTERS[i] / hz)))

    def test_a_full_scale_tone_reads_0_db_in_its_band(self):
        levels = self.s.levels_of(self.np.sin(2 * math.pi * 1000 * self.t))
        self.assertAlmostEqual(levels[self.band(1000)], 0.0, delta=1.0)
        self.assertLess(levels[self.band(250)], -40)  # and not elsewhere

    def test_a_low_tone_lands_in_a_low_band(self):
        levels = self.s.levels_of(0.5 * self.np.sin(2 * math.pi * 40 * self.t))
        self.assertLessEqual(abs(int(self.np.argmax(levels)) - self.band(40)), 1)  # bins are 5.9 Hz wide

    def test_every_band_has_bins(self):
        self.assertTrue(all(len(b) for b in self.s._bins))


if __name__ == "__main__":
    unittest.main()
