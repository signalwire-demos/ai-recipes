#!/usr/bin/env python3
"""Does every requirements file take signalwire-sdk as a floor, the same floor?

Requirements say `signalwire-sdk>=SDK_FLOOR` so each install and deploy gets
the newest release. That only holds if nothing pins: one `==` left in a recipe,
or in the demo host's requirements.txt, freezes it while everything else moves.

  1. Every file that names the SDK uses `>=` with ci.yml's SDK_FLOOR. An exact
     pin (`==`), a different floor, or a bare unversioned line is reported.
  2. For information only, the floor and the newest release on PyPI. A floor
     behind the newest release is fine -- pip installs the newest anyway. The
     weekly CI run is what tests recipes against it.

The floor is READ from ci.yml, never restated here.

Exit: 0 consistent, 1 inconsistent, 2 could not check.
A failed check is never reported as "fine".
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
# Any line that names the SDK as a requirement, whatever its specifier.
SDK_LINE_RE = re.compile(r"^signalwire-sdk(\[[a-z0-9,-]+\])?\s*([^\s#]*)", re.M)


def requirement_files() -> list[Path]:
    files = sorted(ROOT.glob("recipes/*/requirements.txt")) + [
        ROOT / "scripts" / "requirements.txt",
        ROOT / "requirements.txt",          # the demo host (serve.py)
    ]
    return [f for f in files if f.is_file()]


def specifiers(f: Path) -> set[str]:
    """The specifier on each SDK line, e.g. {'>=3.18.3'}; empty if no SDK line."""
    return {m.group(2) for m in SDK_LINE_RE.finditer(f.read_text())}


def main() -> int:
    try:
        floor = str(yaml.safe_load(CI.read_text())["env"]["SDK_FLOOR"])
    except Exception as e:                       # a malformed ci.yml is "cannot
        print(f"cannot read SDK_FLOOR from {CI}: {e}")   # check", never "fine"
        return 2
    want = f">={floor}"
    print(f"SDK_FLOOR (ci.yml): {floor}")

    naming = {f: specifiers(f) for f in requirement_files()}
    naming = {f: s for f, s in naming.items() if s}
    bad = {f: s for f, s in naming.items() if s != {want}}
    for f, s in bad.items():
        shown = ", ".join(sorted(x or "(no version)" for x in s))
        hint = " -- an exact pin freezes this file" if any(x.startswith("==") for x in s) else ""
        print(f"  MISMATCH {f.relative_to(ROOT)}: {shown}, expected {want}{hint}")
    print(f"files naming the SDK: {len(naming)}, mismatched: {len(bad)}")

    try:
        with urllib.request.urlopen(PYPI, timeout=30) as r:
            print(f"newest on PyPI: {json.load(r)['info']['version']} (installed by the floor)")
    except (urllib.error.URLError, json.JSONDecodeError, KeyError, TimeoutError) as e:
        print(f"(could not reach PyPI for the newest version: {e})")

    if bad:
        print(f"\nEvery requirements file must say signalwire-sdk{want}, not a pin.")
        return 1
    print("\nevery file takes the SDK as the same floor")
    return 0


if __name__ == "__main__":
    sys.exit(main())
