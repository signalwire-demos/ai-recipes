#!/usr/bin/env python3
"""Serve several recipes from one process, for the single-app demo host.

A recipe is a standalone app -- own requirements.txt, own Dockerfile, run with
`python app.py` on its own port. That is still how you develop one, and nothing
here changes it. But a Dokku remote is one app, one process, one port, so the
host mounts every recipe that exposes a module-level `agent` onto one
AgentServer, each at /<slug>.

Which ones is the DEMOS config var, so the public set changes with
`dokku config:set` and no commit. A recipe that will not import fails the boot
rather than being skipped: the health check then keeps the previous release,
which is what you want from a host marketing links to.

See DEPLOY.md.
"""
from __future__ import annotations

import html
import importlib.util
import json
import os
import sys
from pathlib import Path

import yaml
from fastapi.responses import HTMLResponse
from signalwire import AgentServer

ROOT = Path(__file__).resolve().parent
RECIPES = ROOT / "recipes"
NUMBERS = ROOT / "numbers.json"

# Every `ready` recipe that exposes a module-level `agent`, needs nothing beyond
# requirements.txt here, and runs in one process. That leaves out 02 (a CPU torch
# build, gigabytes for one demo); 06 and 15, a SWML script and an AgentServer of
# their own rather than a single mountable agent; and 30, which also serves
# /mcp-calendar from a second process on PORT+1 -- it mounts and looks healthy,
# then every calendar tool fails. Override with DEMOS.
DEFAULT_DEMOS = [
    "01-restaurant-reservation-line",
    "04-hiring-phone-screen",
    "05-package-tracking-line",
    "07-trivia-hotline",
    "08-bank-balance-line",
    "09-insurance-claim-intake",
    "11-collections-agent",
    "12-medical-appointment-line",
    "13-lead-qualification-line",
    "16-travel-concierge",
    "17-customer-survey-caller",
    "25-win-loss-analyzer",
    "31-give-claude-a-phone-number",
    "32-order-status-line",
    "33-agency-answering-service",
    "34-stock-quote-line",
    "35-bilingual-support-line",
]


def selected() -> list[str]:
    raw = os.environ.get("DEMOS", "").strip()
    if not raw:
        return list(DEFAULT_DEMOS)
    return [s.strip() for s in raw.replace("\n", ",").split(",") if s.strip()]


def manifest(slug: str) -> dict:
    """title/status/channels from recipes/<slug>/recipe.yaml, for the index."""
    try:
        data = yaml.safe_load((RECIPES / slug / "recipe.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    return {
        "title": str(data.get("title") or slug),
        "status": str(data.get("status") or "unknown"),
        "channels": list(data.get("channels") or []),
    }


def dialable() -> dict[str, str]:
    """slug -> E.164, for numbers actually pointed at a live route.

    numbers.json is the shared contract: provision_demo_numbers.py writes it,
    build_index.py reads it for the README, this reads it for the index page.
    A bought-but-unpointed number rings into nothing, so it is left off.
    """
    if not NUMBERS.is_file():
        return {}
    try:
        report = json.loads(NUMBERS.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return {slug: r["number"] for slug, r in report.items()
            if r.get("pointed") and r.get("number")}


def pretty(e164: str) -> str:
    """+19183951340 -> +1 918 395 1340. Anything unexpected is left alone."""
    if len(e164) == 12 and e164.startswith("+1") and e164[1:].isdigit():
        return f"+1 {e164[2:5]} {e164[5:8]} {e164[8:]}"
    return e164


def load_agent(slug: str):
    """Import recipes/<slug>/app.py in isolation and return its `agent`."""
    recipe = RECIPES / slug
    entry = recipe / "app.py"
    if not entry.is_file():
        raise SystemExit(f"DEMOS names {slug!r}, but there is no recipes/{slug}/app.py")

    before = set(sys.modules)
    sys.path.insert(0, str(recipe))
    try:
        spec = importlib.util.spec_from_file_location(f"recipe_{slug}", entry)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(recipe))
        # Recipes reuse module names -- four ship a `lockout`, three a `consumer`.
        # Drop what this import loaded from the recipe's own directory, or the
        # next recipe's `import lockout` would get the previous recipe's file.
        for name in set(sys.modules) - before:
            f = getattr(sys.modules[name], "__file__", None)
            if f and Path(f).resolve().is_relative_to(recipe):
                del sys.modules[name]

    agent = getattr(module, "agent", None)
    if agent is None:
        raise SystemExit(
            f"{slug} has no module-level `agent`, so it cannot be mounted. It is a "
            "SWML script, a sidecar or an AgentServer of its own -- deploy it as "
            "its own app."
        )
    return agent


INDEX_CSS = """
:root { color-scheme: light dark; }
body { font: 16px/1.5 ui-sans-serif, system-ui, sans-serif; margin: 0 auto;
       max-width: 48rem; padding: 2.5rem 1.25rem; }
h1 { font-size: 1.4rem; margin: 0 0 .25rem; }
p.lede { margin: 0 0 2rem; opacity: .7; }
ol { list-style: none; margin: 0; padding: 0; }
li { border-top: 1px solid rgba(128,128,128,.3); padding: .7rem 0;
     display: flex; gap: .75rem; align-items: baseline; }
li:last-child { border-bottom: 1px solid rgba(128,128,128,.3); }
.num { font-variant-numeric: tabular-nums; opacity: .5; min-width: 2ch; }
.title { flex: 1; }
code { font-size: .85em; opacity: .75; }
.call { font-variant-numeric: tabular-nums; white-space: nowrap; font-weight: 600; }
.nocall { opacity: .4; white-space: nowrap; }
"""


def index_html(entries: list[dict]) -> str:
    # A number only appears once it is pointed at this host, so the page can
    # never advertise a line that rings into nothing.
    rows = "\n".join(
        '<li><span class="num">{num}</span>'
        '<span class="title"><a href="{path}/">{title}</a></span>'
        "{call}<code>{path}</code></li>".format(
            num=html.escape(e["slug"].split("-", 1)[0]),
            path=html.escape(e["path"]),
            title=html.escape(e["title"]),
            call=(
                '<a class="call" href="tel:{n}">{p}</a>'.format(
                    n=html.escape(e["number"]), p=html.escape(pretty(e["number"]))
                )
                if e.get("number")
                else '<span class="nocall">not yet assigned</span>'
            ),
        )
        for e in entries
    )
    dialable_count = sum(1 for e in entries if e.get("number"))
    lede = (
        f"{len(entries)} agents on this host. "
        + (
            f"{dialable_count} {'has' if dialable_count == 1 else 'have'} a number "
            "you can call right now; tap one to dial. "
            if dialable_count
            else "Point a phone number at a path to call one. "
        )
        + "<code>/demos.json</code> lists them for scripts."
    )
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        "<title>SignalWire AI Recipes</title>"
        f"<style>{INDEX_CSS}</style>"
        "<h1>SignalWire AI Recipes</h1>"
        f"<p class=lede>{lede}</p>"
        f"<ol>{rows}</ol></html>"
    )


def build(slugs: list[str]) -> AgentServer:
    server = AgentServer(host="0.0.0.0", port=int(os.environ.get("PORT", "3000")))
    entries: list[dict] = []
    numbers = dialable()

    for slug in slugs:
        agent = load_agent(slug)
        route = f"/{slug}"
        # Set .route, don't just pass it to register(). register() sets the
        # FastAPI prefix, but the SDK builds each SWAIG callback URL from
        # PUBLIC_URL + agent.route, so an agent left on its own route answers
        # the call and then 404s every tool it tries to call back.
        agent.route = route
        server.register(agent, route)
        entries.append({"slug": slug, "path": route, "agent": agent.name,
                        "number": numbers.get(slug), **manifest(slug)})
        print(f"mounted {route}  ({agent.name})", file=sys.stderr)

    public_url = os.environ.get("PUBLIC_URL", "").rstrip("/")
    payload = {
        "public_url": public_url,
        "count": len(entries),
        # The URL to put on a phone number, spelled out so nobody has to
        # reassemble it by hand or in a script.
        "demos": [{**e, "url": f"{public_url}{e['path']}"} for e in entries],
    }

    @server.app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return index_html(entries)

    @server.app.get("/demos.json")
    def demos() -> dict:
        return payload

    return server


def main() -> None:
    slugs = selected()
    if not slugs:
        raise SystemExit("DEMOS is set but empty: nothing to serve.")
    server = build(slugs)
    server.run()


if __name__ == "__main__":
    main()
