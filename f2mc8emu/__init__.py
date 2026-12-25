"""Software emulator for the F2MC-8FX MB95630H series of microcontrollers."""

from ._library import LibraryError, library_path, library_version, load

__all__ = ["LibraryError", "library_path", "library_version"]

# A library that is missing or doesn't fit is reported here, not at the first call.
load()
