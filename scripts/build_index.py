#!/usr/bin/env python3
"""Regenerate the recipe index table in the root README.md from recipes/*/recipe.yaml.

  python scripts/build_index.py          # rewrite README.md between the markers
  python scripts/build_index.py --check  # exit 1 if README.md is out of date (CI)

The Call column comes from numbers.json, which scripts/provision_demo_numbers.py
writes. Never type a number into README.md by hand: this rewrites the whole table,
so a hand-added one is erased on the next run, and a hand-maintained one is wrong
the first time a number moves.
"""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
NUMBERS = ROOT / "numbers.json"
START, END = "<!-- recipes:start -->", "<!-- recipes:end -->"


def dialable() -> dict[str, str]:
    """slug -> E.164, for recipes whose number is actually pointed at a live route.

    A bought-but-unpointed number rings into nothing, so it is not a demo anyone
    should be given. Those show as a dash until the recipe is deployed and
    provision_demo_numbers.py repoints them.
    """
    if not NUMBERS.is_file():
        return {}
    try:
        report = json.loads(NUMBERS.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return {slug: r["number"] for slug, r in report.items()
            if r.get("pointed") and r.get("number")}


def tel(e164: str) -> str:
    """+19183951340 -> a tel: link that reads as a phone number."""
    if len(e164) == 12 and e164.startswith("+1"):
        pretty = f"+1 {e164[2:5]} {e164[5:8]} {e164[8:]}"
    else:
        pretty = e164
    return f"[{pretty}](tel:{e164})"


def table() -> str:
    numbers = dialable()
    head = "| # | Recipe | Group | Size | Status | Channels | Primitives |"
    sep = "|---|---|---|---|---|---|---|"
    if numbers:
        head = head.replace("| Recipe |", "| Recipe | Call |")
        sep = sep.replace("|---|---|", "|---|---|---|", 1)
    rows = [head, sep]
    for manifest in sorted((ROOT / "recipes").glob("*/recipe.yaml")):
        m = yaml.safe_load(manifest.read_text())
        folder = manifest.parent.name
        num = "—" if folder == "_template" else folder[:2]
        call = f" {tel(numbers[folder])} |" if folder in numbers else " — |" if numbers else ""
        rows.append(
            f"| {num} | [{m['title']}](recipes/{folder}/) |{call} {m['group']} | {m['size']} | "
            f"{m['status']} | {', '.join(m['channels'])} | {', '.join(m['primitives'])} |"
        )
    return "\n".join(rows)


def render(text: str) -> str:
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    return f"{head}{START}\n{table()}\n{END}{tail}"


def main() -> int:
    current = README.read_text()
    updated = render(current)
    if "--check" in sys.argv:
        if current != updated:
            print("README.md recipe index is stale: run python scripts/build_index.py", file=sys.stderr)
            return 1
        return 0
    README.write_text(updated)
    return 0


if __name__ == "__main__":
    sys.exit(main())
