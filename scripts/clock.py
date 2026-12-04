"""One clock for the validators and the health check, so a test run gives the same answer on any day.

    --as-of 2026-12-03T20:00Z   (or AS_OF=... in the environment) fixes "now"; without it, the real clock is used.
    --fresh-build               (or FRESH_BUILD=1) also requires the data to have been built in the last 2 hours. The
                                refresh workflow passes it right after building; run later without it, a build from
                                earlier the same day is not "stale".
"""
from __future__ import annotations

import datetime as dt
import os
import sys


def _arg(name: str) -> str | None:
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def now_utc() -> dt.datetime:
    v = _arg("--as-of") or os.environ.get("AS_OF")
    if v:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.now(dt.timezone.utc)


def fresh_build() -> bool:
    return "--fresh-build" in sys.argv or os.environ.get("FRESH_BUILD") == "1"


def strip_flags(argv: list[str]) -> list[str]:
    """argv without the clock flags (for scripts that take a positional path)."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False; continue
        if a == "--as-of":
            skip = True; continue
        if a == "--fresh-build":
            continue
        out.append(a)
    return out
