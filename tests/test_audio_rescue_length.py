"""Speed-corrected audio has the same length in Python and in the native library."""

from pathlib import Path
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np




class StretchLengthTests(unittest.TestCase):
    def test_python_and_rust_agree_on_a_half_sample(self):
        import audio_rescue
        import native_dsp
        tone = (np.sin(np.arange(160006) * 2 * np.pi * 440 / 16000) * 8000).astype(np.float32)
        was = native_dsp.native_enabled() if hasattr(native_dsp, "native_enabled") else True
        try:
            native_dsp.set_native_enabled(False)
            plain = audio_rescue._phase_vocoder_stretch(tone, 16000, 0.75)
            self.assertEqual(len(plain), 120005)  # 120004.5 rounds up
            native_dsp.set_native_enabled(True)
            if native_dsp.phase_vocoder_stretch_16k_native(tone, 0.75) is not None:
                self.assertEqual(len(audio_rescue._phase_vocoder_stretch(tone, 16000, 0.75)), len(plain))
        finally:
            native_dsp.set_native_enabled(was)


if __name__ == "__main__":
    unittest.main()
