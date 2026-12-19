"""Build a minimal TZif (zoneinfo) file from a POSIX TZ rule string.

ShredOS runs its clock in UTC and ships no zoneinfo database, so wipe certificates carry UTC timestamps.
The pre-wipe hook downloads this file to /etc/localtime; glibc and musl then apply the POSIX footer rule
(for example "CET-1CEST,M3.5.0,M10.5.0/3") to every timestamp, DST included. No tzdata package needed.
"""
from __future__ import annotations

import re
import struct


def _header(version: bytes, isutcnt: int, isstdcnt: int, leapcnt: int, timecnt: int, typecnt: int, charcnt: int) -> bytes:
    return b"TZif" + version + b"\0" * 15 + struct.pack(">6l", isutcnt, isstdcnt, leapcnt, timecnt, typecnt, charcnt)


def build(posix_tz: str) -> bytes:
    """A TZif version 2 file with no transitions, one standard-time type and the rule as footer."""
    m = re.match(r"^([A-Za-z]{3,}|<[^>]+>)([+-]?\d{1,2})(?::\d{2})?", posix_tz)
    if not m:
        raise ValueError(f"not a POSIX TZ string: {posix_tz!r}")
    name = m.group(1).strip("<>")
    # POSIX offsets are west-positive ("CET-1" means UTC+1); TZif utoff is east-positive.
    hours = int(m.group(2))
    utoff = -hours * 3600
    desig = name.encode("ascii") + b"\0"
    ttinfo = struct.pack(">lBB", utoff, 0, 0)
    body_v1 = ttinfo + desig
    body_v2 = ttinfo + desig
    return (_header(b"2", 0, 0, 0, 0, 1, len(desig)) + body_v1
            + _header(b"2", 0, 0, 0, 0, 1, len(desig)) + body_v2
            + b"\n" + posix_tz.encode("ascii") + b"\n")
