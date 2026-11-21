"""A FlatSat that is entirely software.

The firmware's observable behaviour, reimplemented in Python and served on a
pseudo-terminal and a socket, so the attacks, the Space IDS and PWNSAT-C3
talk to it unchanged. SOURCES.md maps each behaviour to its firmware line.
"""

__version__ = "1.0.0"

FIRMWARE_MAJOR = 1
FIRMWARE_MINOR = 0
FIRMWARE_PATCH = 5
