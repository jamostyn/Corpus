"""Is a file's (mtime, size) stamp trustworthy yet?

A cache validated on (mtime_ns, size) can miss a same-size rewrite that
lands inside the file system's clock tick: Windows updates file times
only about every 16 ms, FAT every 2 s. The edit then leaves the stamp
unchanged and the old content is shown. The same trap is known from git
("racily clean"): a stamp is only trusted once the clock has moved well
past the file's time. Until then the file is simply read again.
"""
from __future__ import annotations

import time

# Longer than the coarsest clock tick we care about (FAT: 2 s).
RACY_WINDOW_NS = 2_000_000_000


def is_racy(mtime_ns: int, now_ns: int | None = None) -> bool:
    """True while a stamp taken now could still equal the stamp of a later edit."""
    if now_ns is None:
        now_ns = time.time_ns()
    return now_ns - mtime_ns < RACY_WINDOW_NS
