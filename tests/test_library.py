import os
import tomllib
import unittest
from pathlib import Path

import f2mc8emu
from f2mc8emu import _library

ROOT = Path(__file__).resolve().parent.parent


class LibraryTest(unittest.TestCase):
    def test_version_matches_the_package(self):
        with open(ROOT / "pyproject.toml", "rb") as file:
            expected = tomllib.load(file)["project"]["version"]
        self.assertEqual(f2mc8emu.library_version(), expected)

    @unittest.skipUnless(
        os.environ.get("F2MC8_EXPECT_SANITIZERS"), "only for make sanitize"
    )
    def test_loaded_library_is_instrumented(self):
        # A lookup through the library's handle searches only the library and
        # what it links to, so a plain build fails here even though the
        # sanitizer runtime is preloaded into the process.
        library = _library.load()
        for symbol in ("__asan_init", "__ubsan_handle_type_mismatch_v1"):
            with self.subTest(symbol=symbol):
                self.assertTrue(hasattr(library, symbol))


if __name__ == "__main__":
    unittest.main()
