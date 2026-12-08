"""A measurement on real cover recordings from the catalogue. It downloads previews, so it runs only
when asked for: HEARSHAPE_LIVE_TESTS=1 python -m unittest tests.test_live_cover_set"""
import asyncio
import os
from pathlib import Path
import sys
import threading
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SONGS = [("Take On Me", "a-ha"), ("Billie Jean", "Michael Jackson"), ("Never Gonna Give You Up", "Rick Astley"),
         ("Smells Like Teen Spirit", "Nirvana"), ("Wonderwall", "Oasis"), ("Creep", "Radiohead"),
         ("Bad Guy", "Billie Eilish"), ("Shape of You", "Ed Sheeran"), ("Rolling in the Deep", "Adele"),
         ("Zombie", "The Cranberries"), ("Hallelujah", "Leonard Cohen"), ("Africa", "Toto"),
         ("Blinding Lights", "The Weeknd"), ("Sweet Dreams", "Eurythmics"), ("Yesterday", "The Beatles"),
         ("Viva la Vida", "Coldplay")]
RATE = 16000


@unittest.skipUnless(os.environ.get("HEARSHAPE_LIVE_TESTS") == "1", "downloads previews: set HEARSHAPE_LIVE_TESTS=1")
class ForeignStartOnRealCovers(unittest.IsolatedAsyncioTestCase):
    async def covers(self) -> list[np.ndarray]:
        import aiohttp
        from enrichment import MetadataEnricher
        from local_catalog import decode_audio_file_bytes
        from melody_matcher import base_title, song_key

        clips = []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as http:
            enricher = MetadataEnricher(http)
            for title, artist in SONGS:
                found = await enricher.search_catalog_previews(f"{title} cover", limit=10)
                others = [item for item in found if item.get("preview_url")
                          and artist.casefold() not in item["artist"].casefold()
                          and song_key(base_title(item["title"])) == song_key(title)]
                for item in others[:3]:
                    try:
                        async with http.get(item["preview_url"]) as resp:
                            data = await resp.read()
                        ext = ".m4a" if ".m4a" in item["preview_url"] else ".mp3"
                        samples, rate = await asyncio.to_thread(decode_audio_file_bytes, data, filename="p" + ext)
                    except Exception:
                        continue
                    at = np.arange(0, len(samples) - 1, rate / RATE)
                    samples = np.interp(at, np.arange(len(samples)), samples).astype(np.float32)
                    if len(samples) >= RATE * 28:
                        clips.append(samples[: RATE * 30])
        return clips

    async def test_another_songs_end_is_left_out_and_the_covers_own_beginning_is_kept(self):
        from local_catalog import LocalCatalog
        from recognition import Recognition

        clips = await self.covers()
        self.assertGreaterEqual(len(clips), 30, "too few recordings to measure on")
        rec = Recognition(None, None, LocalCatalog(None, threading.Event(), cache_path=None))
        own_cut = foreign_kept = 0
        for n, clip in enumerate(clips):
            own_cut += len(rec._without_foreign_start(clip, RATE)) < len(clip)
            other = clips[(n + 7) % len(clips)]
            mixed = np.concatenate([other[-RATE * 10:], clip[: RATE * 20]])
            foreign_kept += len(mixed) - len(rec._without_foreign_start(mixed, RATE)) < RATE * 10
        # Measured on 2026-12-09: 5 and 5 of 48.
        self.assertLessEqual(own_cut / len(clips), 0.2, f"the cover's own beginning was cut in {own_cut} of {len(clips)}")
        self.assertLessEqual(foreign_kept / len(clips), 0.2, f"another song's end stayed in {foreign_kept} of {len(clips)}")


if __name__ == "__main__":
    unittest.main()
