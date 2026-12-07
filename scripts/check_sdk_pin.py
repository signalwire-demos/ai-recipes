#!/usr/bin/env python3
"""Is the pinned signalwire-sdk still the current release, and pinned everywhere?

Two different questions, both silent failures until now:

  1. Internal consistency. CI only checks the pin of recipes a PR *changed*, so a
     partial bump leaves the rest behind and nothing says so. This checks all of
     them, plus scripts/requirements.txt, against ci.yml's SDK_PIN.
  2. Staleness. Nothing compared the pin to the released SDK, which is how it sat
     eleven releases behind for weeks. This asks PyPI.

The pin is READ from ci.yml, never restated here. Writing the version down a
second time is the bug this script exists to catch.

PyPI's `info.version` is deliberate: the release list also carries .dev builds
(3.18.2.dev169 sorts above 3.18.2), and picking the newest of those would pin
every recipe to a prerelease. `info.version` already excludes them.

Exit: 0 current, 1 behind or inconsistent, 2 could not check.
A failed check is never reported as "fine" -- that is the whole point.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
PYPI = "https://pypi.org/pypi/signalwire-sdk/json"
PIN_RE = re.compile(r"^signalwire-sdk(\[[a-z0-9,-]+\])?==([^\s#]+)", re.M)


def version_tuple(v: str) -> tuple[int, ...] | None:
    """(3, 18, 2) for a plain release; None for anything else (a .dev build)."""
    parts = v.split(".")
    if not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def pinned_in_repo() -> dict[Path, set[str]]:
    """Every file that pins the SDK, and the versions it pins."""
    out: dict[Path, set[str]] = {}
    files = sorted(ROOT.glob("recipes/*/requirements.txt")) + [
        ROOT / "scripts" / "requirements.txt",
        ROOT / "requirements.txt",          # the demo host (serve.py)
    ]
    for f in files:
        if not f.is_file():
            continue
        found = {m.group(2) for m in PIN_RE.finditer(f.read_text())}
        if found:
            out[f] = found
    return out


def main() -> int:
    try:
        declared = str(yaml.safe_load(CI.read_text())["env"]["SDK_PIN"])
    except Exception as e:                       # a malformed ci.yml is "cannot
        print(f"cannot read SDK_PIN from {CI}: {e}")   # check", never "fine"
        return 2
    print(f"SDK_PIN (ci.yml): {declared}")

    # 1. Everything pinned, and pinned to the same thing.
    bad = {f: v for f, v in pinned_in_repo().items() if v != {declared}}
    for f, v in bad.items():
        print(f"  MISMATCH {f.relative_to(ROOT)}: pins {sorted(v)}, expected {declared}")
    print(f"files pinning the SDK: {len(pinned_in_repo())}, mismatched: {len(bad)}")

    # 2. Still the current release?
    try:
        with urllib.request.urlopen(PYPI, timeout=30) as r:
            latest = json.load(r)["info"]["version"]
    except (urllib.error.URLError, json.JSONDecodeError, KeyError, TimeoutError) as e:
        print(f"could not reach PyPI, so staleness is UNKNOWN (not 'fine'): {e}")
        return 2

    cur, new = version_tuple(declared), version_tuple(latest)
    if cur is None or new is None:
        print(f"cannot compare {declared!r} to {latest!r}")
        return 2

    print(f"latest on PyPI : {latest}")
    if new > cur:
        print(f"\nBEHIND: pinned {declared}, released {latest}.")
        print("Bump SDK_PIN in ci.yml and every requirements.txt together, then let the")
        print("recipe matrix decide whether it is safe. Do not merge on a green diff alone:")
        print("an additive SWML field once broke a golden-file test that looked unrelated.")
        return 1
    if bad:
        return 1
    print("\npin is current and consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
