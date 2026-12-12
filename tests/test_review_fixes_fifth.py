"""Defects found by the fifth full review."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS), str(TESTS.parent)]

import numpy as np

import session_store
from session_store import mutate_collections


class CollectionEditTests(unittest.TestCase):
    def test_rejected_add_leaves_no_empty_collection(self):
        for action, extra in (("add_track", {"track": {"title": "  "}}), ("add_tracks", {"tracks": []})):
            state = SimpleNamespace(collections={"Избранное": []}, collections_path=None)
            with self.assertRaises(ValueError):
                mutate_collections(state, action, name="New", **extra)
            self.assertEqual(list(state.collections), ["Избранное"], action)


if __name__ == "__main__":
    unittest.main()
