"""Mapping classifier labels to what the screen calls a sound."""

from pathlib import Path
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

from audio_ontology import map_audioset_label


class InstrumentLabelTests(unittest.TestCase):
    def test_instruments_are_not_taken_for_traffic_typing_or_wind(self):
        self.assertEqual(map_audioset_label("French horn").id, "music")
        self.assertEqual(map_audioset_label("Tapping (guitar technique)").id, "music")
        self.assertEqual(map_audioset_label("Wind chime").id, "notification")

    def test_the_plain_sounds_keep_their_groups(self):
        self.assertEqual(map_audioset_label("Vehicle horn, car horn, honking").id, "transport")
        self.assertEqual(map_audioset_label("Typing").id, "keyboard")
        self.assertEqual(map_audioset_label("Wind").id, "wind")


class MusicLabelTests(unittest.IsolatedAsyncioTestCase):
    def test_music_labels_are_not_sound_effects_or_typing(self):
        for label in ("Pop music", "Keyboard (musical)", "Wind instrument, woodwind instrument"):
            self.assertEqual(map_audioset_label(label).category, "music", label)
        self.assertEqual(map_audioset_label("Computer keyboard").category, "digital")


if __name__ == "__main__":
    unittest.main()
