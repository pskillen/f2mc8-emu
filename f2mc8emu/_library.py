"""Finds and loads the C library."""

import ctypes
import functools
import os
from pathlib import Path


def library_path() -> Path:
    """Return the library's path: F2MC8_LIBRARY if set, else the checkout's build."""
    override = os.environ.get("F2MC8_LIBRARY")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parent.parent / "build" / "libf2mc8.so"


@functools.cache
def load() -> ctypes.CDLL:
    """Load the library once and declare its functions."""
    path = library_path()
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found: run make, or set F2MC8_LIBRARY to the library's path"
        )
    library = ctypes.CDLL(str(path))
    library.f2mc8_version.argtypes = []
    library.f2mc8_version.restype = ctypes.c_char_p
    return library


def library_version() -> str:
    """Return the version the C library reports."""
    return load().f2mc8_version().decode("ascii")
