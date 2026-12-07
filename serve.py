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
import os
import sys
from pathlib import Path

import yaml
from fastapi.responses import HTMLResponse
from signalwire import AgentServer

ROOT = Path(__file__).resolve().parent
RECIPES = ROOT / "recipes"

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
"""


def index_html(entries: list[dict]) -> str:
    rows = "\n".join(
        '<li><span class="num">{num}</span>'
        '<span class="title"><a href="{path}/">{title}</a></span>'
        "<code>{path}</code></li>".format(
            num=html.escape(e["slug"].split("-", 1)[0]),
            path=html.escape(e["path"]),
            title=html.escape(e["title"]),
        )
        for e in entries
    )
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        '<meta name=viewport content="width=device-width,initial-scale=1">'
        "<title>SignalWire AI Recipes</title>"
        f"<style>{INDEX_CSS}</style>"
        "<h1>SignalWire AI Recipes</h1>"
        f'<p class=lede>{len(entries)} agents on this host. Point a phone number at a '
        "path to call one; <code>/demos.json</code> lists them for scripts.</p>"
        f"<ol>{rows}</ol></html>"
    )


def build(slugs: list[str]) -> AgentServer:
    server = AgentServer(host="0.0.0.0", port=int(os.environ.get("PORT", "3000")))
    entries: list[dict] = []

    for slug in slugs:
        agent = load_agent(slug)
        route = f"/{slug}"
        # Set .route, don't just pass it to register(). register() sets the
        # FastAPI prefix, but the SDK builds each SWAIG callback URL from
        # PUBLIC_URL + agent.route, so an agent left on its own route answers
        # the call and then 404s every tool it tries to call back.
        agent.route = route
        server.register(agent, route)
        entries.append({"slug": slug, "path": route, "agent": agent.name, **manifest(slug)})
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
