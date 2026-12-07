#!/usr/bin/env python3
"""Buy one phone number per recipe and point it at that recipe on the demo host.

Dry run unless you pass --apply. Numbers bill monthly and do not un-buy, so the
default is to print the plan and the count and change nothing.

Credentials come from the environment and are never accepted as arguments, never
logged and never written to the report:

    SIGNALWIRE_PROJECT_ID  SIGNALWIRE_API_TOKEN  SIGNALWIRE_SPACE
    SWML_BASIC_AUTH_USER   SWML_BASIC_AUTH_PASSWORD
    PUBLIC_URL                      # https://<the deployed host>

Idempotent: a number already named `ai-recipes <slug>` is reused, not bought
again, so a failed run is safe to repeat.

Pointing is checked, not assumed. Each target URL must answer before the number
is repointed at it -- a number that rings into a 404 is worse than one that is
unassigned, and that is exactly what you get if you point at a recipe the host
does not actually mount. Recipes that fail the check are bought and reported,
not pointed. --force-point overrides.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RECIPES = ROOT / "recipes"
NAME_PREFIX = "ai-recipes "


def env(key: str) -> str:
    value = os.environ.get(key, "").strip()
    if not value:
        sys.exit(f"{key} is not set. See the docstring; credentials come from the environment.")
    return value


def all_slugs() -> list[str]:
    return sorted(
        d.name for d in RECIPES.iterdir()
        if d.is_dir() and not d.name.startswith("_") and (d / "app.py").is_file()
    )


def route_answers(url: str, user: str, password: str) -> bool:
    """Does this URL already serve SWML? Basic auth, short timeout, no body kept."""
    request = urllib.request.Request(url, method="GET")
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true",
                        help="actually buy and point. Without it, nothing changes.")
    parser.add_argument("--areacode", default="918",
                        help="area code to buy in (default: 918, the existing pool)")
    parser.add_argument("--recipes", nargs="*", default=None,
                        help="slugs to provision (default: every recipe with an app.py)")
    parser.add_argument("--force-point", action="store_true",
                        help="point numbers even at URLs that do not answer")
    parser.add_argument("--report", type=Path, default=ROOT / "numbers.json",
                        help="where to write the slug -> number mapping "
                             "(default: numbers.json, which build_index.py reads)")
    args = parser.parse_args()

    public_url = env("PUBLIC_URL").rstrip("/")
    auth_user = env("SWML_BASIC_AUTH_USER")
    auth_password = env("SWML_BASIC_AUTH_PASSWORD")
    if auth_password == "change-me":
        sys.exit("SWML_BASIC_AUTH_PASSWORD is still the .env.example placeholder.")

    from signalwire.rest import RestClient

    client = RestClient(project=env("SIGNALWIRE_PROJECT_ID"), token=env("SIGNALWIRE_API_TOKEN"),
                        host=env("SIGNALWIRE_SPACE"))

    slugs = args.recipes if args.recipes else all_slugs()

    # What the Space already holds, by the name this script gives them.
    owned: dict[str, dict] = {}
    page = client.phone_numbers.list()
    for number in page.get("data", []):
        name = (number.get("name") or "").strip()
        if name.startswith(NAME_PREFIX):
            owned[name[len(NAME_PREFIX):]] = number

    need = [s for s in slugs if s not in owned]
    print(f"recipes:          {len(slugs)}")
    print(f"already owned:    {len(slugs) - len(need)}")
    print(f"to buy in {args.areacode}:   {len(need)}")
    print(f"host:             {public_url}")

    if not args.apply:
        print("\n--- plan only, nothing bought. Re-run with --apply to buy. ---")
        for slug in need:
            print(f"  buy + point  {public_url}/{slug}")
        return 0

    available: list[str] = []
    if need:
        found = client.phone_numbers.search(areacode=args.areacode, max_results=100)
        available = [n["e164"] for n in found.get("data", []) if n.get("e164")]
        if len(available) < len(need):
            sys.exit(f"only {len(available)} numbers available in {args.areacode}, "
                     f"need {len(need)}. Try another area code.")

    report, failures = {}, []
    for slug in slugs:
        target = f"{public_url}/{slug}"
        record = owned.get(slug)

        if record is None:
            e164 = available.pop(0)
            record = client.phone_numbers.create(number=e164)
            client.phone_numbers.update(record["id"], name=f"{NAME_PREFIX}{slug}")
            print(f"bought  {e164}  {slug}")

        if args.force_point or route_answers(target, auth_user, auth_password):
            handler = f"https://{auth_user}:{auth_password}@{public_url.split('://', 1)[1]}/{slug}"
            client.phone_numbers.set_swml_webhook(record["id"], handler)
            pointed = True
            print(f"pointed {record['number']} -> /{slug}")
        else:
            pointed = False
            failures.append(slug)
            print(f"NOT POINTED {record['number']}  {target} did not answer")

        report[slug] = {"number": record["number"], "id": record["id"],
                        "url": target, "pointed": pointed}

    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n")
        print(f"\nwrote {args.report}")
        print("next: python scripts/build_index.py   # puts the Call column in README.md")

    if failures:
        print(f"\n{len(failures)} number(s) bought but not pointed, because the host does "
              f"not serve their route:\n  " + "\n  ".join(failures))
        print("Add them to DEMOS and redeploy, then re-run this script.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
