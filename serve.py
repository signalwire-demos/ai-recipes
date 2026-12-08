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
from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from signalwire import AgentBase, AgentServer

ROOT = Path(__file__).resolve().parent
RECIPES = ROOT / "recipes"

REPO = "https://github.com/signalwire-demos/ai-recipes"
# GitHub's own mark, inlined rather than fetched: the page loads nothing from
# anywhere else, and one 16px path costs less than a request for it would.
OCTICON = (
    '<svg viewBox="0 0 16 16" width="18" height="18" fill="currentColor" aria-hidden="true">'
    '<path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 '
    "0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-"
    ".01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-"
    ".89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 "
    "1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 "
    "1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 "
    '.21.15.46.55.38A8.012 8.012 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>'
)
NUMBERS = ROOT / "numbers.json"
STATIC = ROOT / "static"

# Kept by hand, not derived from `status`: a recipe can be `ready` and still
# unmountable here. The four that are -- 02 (a CPU torch build, gigabytes for one
# demo), 06 (a SWML script, no app.py), 15 (an AgentServer of its own) and 30
# (serves /mcp-calendar from a second process on PORT+1, so it looks healthy and
# then every calendar tool fails) -- would all pass a status check and break the
# host. Adding a slug here is the deliberate step. Override with DEMOS.
DEFAULT_DEMOS = [
    "01-restaurant-reservation-line",
    "03-front-desk-receptionist",
    "04-hiring-phone-screen",
    "05-package-tracking-line",
    "07-trivia-hotline",
    "08-bank-balance-line",
    "09-insurance-claim-intake",
    "10-utility-bill-payment-line",
    "11-collections-agent",
    "12-medical-appointment-line",
    "13-lead-qualification-line",
    "14-appointment-reminder-caller",
    "16-travel-concierge",
    "17-customer-survey-caller",
    "18-drive-thru-order-taker",
    "19-answering-service",
    "20-absence-reporting",
    "25-win-loss-analyzer",
    "27-sms-concierge",
    "28-website-chat-agent",
    "29-appointment-confirmation-sms",
    "31-give-claude-a-phone-number",
    "32-order-status-line",
    "33-agency-answering-service",
    "34-stock-quote-line",
    "35-bilingual-support-line",
    "36-voice-latency-lab",
]


def selected() -> list[str]:
    raw = os.environ.get("DEMOS", "").strip()
    if not raw:
        return list(DEFAULT_DEMOS)
    return [s.strip() for s in raw.replace("\n", ",").split(",") if s.strip()]


def summary(slug: str) -> str:
    """The paragraph a recipe's README opens with, for the card.

    Read rather than restated: every README already opens with one sentence
    saying what the demo does, and a second copy on the index would be the one
    that goes stale. Missing or oddly shaped, the card simply has no summary.
    """
    try:
        lines = (RECIPES / slug / "README.md").read_text().splitlines()
    except OSError:
        return ""
    out: list[str] = []
    for line in lines[1:]:            # line 0 is the "# Title" heading
        text = line.strip()
        if text.startswith("#"):      # the next heading ends the opener
            break
        if not text:
            if out:
                break
            continue
        out.append(text)
    return " ".join(out)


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
        "summary": summary(slug),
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


def record_mounts() -> None:
    """Make `agent.mount()` remember what it mounted, so build() can replay it.

    Recipes add their own routes this way -- a chat gateway, a static site, an
    inbound SMS webhook. `mount()` puts them on the agent's own app, but
    `register()` takes only `as_router()`, which does not carry them: those
    routes 404 here while they work standalone. Recording is the only way to
    learn what a recipe added without reading FastAPI's internals.
    """
    original = AgentBase.mount
    if getattr(original, "_records", False):
        return  # build() may run more than once in a process; wrap once

    def remember(self, app_or_router, *, prefix: str = "", name: str | None = None):
        self.__dict__.setdefault("_mounted", []).append(
            (app_or_router, prefix.rstrip("/"), name)
        )
        return original(self, app_or_router, prefix=prefix, name=name)

    remember._records = True
    AgentBase.mount = remember


def forward_mounts(server: AgentServer, agent, route: str) -> str | None:
    """Re-mount everything the recipe mounted, under its route on this host.

    Returns the path of a browsable page if the recipe mounted one, so the
    index can link it. A page is only ever a `StaticFiles` mount -- an
    APIRouter here serves a webhook or a JSON endpoint, not something to open.
    """
    page = None
    for extra, prefix, name in getattr(agent, "_mounted", []):
        at = f"{route}{prefix}"
        if isinstance(extra, APIRouter):
            server.app.include_router(extra, prefix=at)
        else:
            server.app.mount(at, extra, name=f"{route}{prefix}".strip("/").replace("/", "-"))
        if isinstance(extra, StaticFiles):
            page = f"{at}/"
    return page


# Surfaces, foregrounds and type below are the SignalWire DTCG token values,
# copied rather than invented. The system is deliberately restrained: headings
# are neutral, and fuchsia appears only on the thing you are meant to act on --
# here, the number to call.
INDEX_CSS = """
/* Served from this host, not a font CDN: no third-party request from a public
   page. Latin subset only, and the two variable faces cover both weights. */
@font-face { font-family: 'Instrument Sans'; font-style: normal; font-weight: 600;
  font-display: swap; src: url('/static/fonts/instrument-sans.woff2') format('woff2'); }
@font-face { font-family: 'Instrument Sans'; font-style: normal; font-weight: 700;
  font-display: swap; src: url('/static/fonts/instrument-sans.woff2') format('woff2'); }
@font-face { font-family: 'JetBrains Mono'; font-style: normal; font-weight: 400;
  font-display: swap; src: url('/static/fonts/jetbrains-mono.woff2') format('woff2'); }
@font-face { font-family: 'Lexend'; font-style: normal; font-weight: 400;
  font-display: swap; src: url('/static/fonts/lexend.woff2') format('woff2'); }
@font-face { font-family: 'Lexend'; font-style: normal; font-weight: 500;
  font-display: swap; src: url('/static/fonts/lexend.woff2') format('woff2'); }

:root {
  color-scheme: dark light;
  --page: #0e0e18; --surface: #181a28; --raised: #222436;
  --fg: #f0f0f4; --fg-muted: #a0a0aa; --fg-subtle: #73737e;
  --heading: #f0f0f4; --accent: #F72A72; --hairline: rgba(255,255,255,.12);
  --shadow: 0 1px 2px rgba(0,0,0,.4), 0 8px 24px rgba(0,0,0,.33);
  --inset: inset 0 1px 0 rgba(255,255,255,.06);
  --font-heading: 'Instrument Sans', ui-sans-serif, system-ui, sans-serif;
  --font-body: 'Lexend', ui-sans-serif, system-ui, sans-serif;
  --font-code: 'JetBrains Mono', ui-monospace, SFMono-Regular, monospace;
}
@media (prefers-color-scheme: light) {
  :root {
    --page: #FAFBFC; --surface: #F3F4F6; --raised: #E8EAF0;
    --fg: #1A1A18; --fg-muted: #737371; --fg-subtle: #A8A8A6;
    --heading: #070c2d; --hairline: rgba(7,12,45,.12);
    --shadow: 0 1px 2px rgba(7,12,45,.08), 0 8px 24px rgba(7,12,45,.08);
    --inset: inset 0 1px 0 rgba(255,255,255,.9);
  }
  .logo-dark { display: none; }
}
@media (prefers-color-scheme: dark) { .logo-light { display: none; } }

* { box-sizing: border-box; }
body {
  margin: 0; background: var(--page); color: var(--fg);
  font-family: var(--font-body); font-size: 16px; line-height: 1.7;
  /* Fractal noise at 1.5%, the system's grain over every surface. */
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.8' numOctaves='3'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='.015'/%3E%3C/svg%3E");
}
.wrap { max-width: 68rem; margin: 0 auto; padding: 3.5rem 1.25rem 5rem; }
header { margin-bottom: 3rem; }
header img { height: 30px; width: auto; margin-bottom: 2rem; display: block; }
.eyebrow {
  font-family: var(--font-code); font-size: 13px; letter-spacing: .14em;
  text-transform: uppercase; color: var(--accent); margin: 0 0 .6rem;
}
h1 {
  font-family: var(--font-heading); font-weight: 700;
  font-size: clamp(2rem, 4.5vw, 3.25rem); line-height: 1.2;
  letter-spacing: -0.02em; color: var(--heading); margin: 0 0 .75rem;
}
p.lede { margin: 0; color: var(--fg-muted); max-width: 60ch; font-size: 18px; }
p.lede code { font-family: var(--font-code); font-size: .85em; color: var(--fg); }

.grid {
  list-style: none; margin: 0; padding: 0; display: grid; gap: 1rem;
  grid-template-columns: repeat(auto-fill, minmax(19rem, 1fr));
}
.card {
  background: var(--raised); border-radius: 14px; padding: 1.1rem 1.2rem 1.2rem;
  box-shadow: var(--shadow), var(--inset);
  display: flex; flex-direction: column; gap: .5rem;
  transition: box-shadow .18s ease, transform .18s ease;
}
.card:hover, .card:focus-within {
  transform: translateY(-2px);
  box-shadow: var(--shadow), var(--inset), 0 0 0 1px rgba(247,42,114,.35),
              0 8px 32px rgba(247,42,114,.22);
}
.meta {
  display: flex; justify-content: space-between; align-items: center; gap: 1rem;
  font-family: var(--font-code); font-size: 13px; color: var(--fg-subtle);
}
.badges { display: flex; gap: .35rem; flex-wrap: wrap; justify-content: flex-end; }
.badge {
  /* Outlined, never filled: these say what a recipe can do, which is context
     for the number below rather than the thing being offered. */
  border: 1px solid var(--hairline); border-radius: 999px;
  padding: .1rem .5rem; font-size: 11px; letter-spacing: .06em;
  text-transform: uppercase; color: var(--fg-muted); white-space: nowrap;
}
.card h2 {
  font-family: var(--font-heading); font-weight: 600; font-size: 1.125rem;
  line-height: 1.3; letter-spacing: -0.01em; color: var(--heading); margin: 0;
}
.card h2 a { color: inherit; text-decoration: none; }
.card h2 a:hover { text-decoration: underline; text-underline-offset: 3px; }
.summary {
  margin: 0; color: var(--fg-muted); font-size: 14.5px; line-height: 1.6;
}
.actions {
  margin-top: auto; display: flex; flex-direction: column; align-items: center;
}
.call {
  /* Hugs its text rather than filling the card: twenty-seven full-width
     fuchsia bars would make the accent the background, not the signal. */
  display: inline-flex; align-items: center; justify-content: center;
  min-height: 48px; padding: 0 1.1rem; border-radius: 10px;
  background: var(--accent); color: #fff; text-decoration: none;
  font-weight: 600; font-size: 20px; font-variant-numeric: tabular-nums;
  white-space: nowrap; margin-top: .25rem;
}
.call:hover { filter: brightness(1.08); }
.nocall {
  display: inline-flex; align-items: center; min-height: 48px;
  color: var(--fg-subtle); font-family: var(--font-code); font-size: 14px;
  margin-top: .25rem;
}
.web {
  /* A link, not a second button: the number is the one thing being asked for,
     and two filled pills on a card would make neither of them the point. */
  margin-top: .5rem; color: var(--accent); text-decoration: none;
  font-weight: 600; font-size: 14px;
}
.web:hover { text-decoration: underline; }
.cardfoot { display: flex; justify-content: flex-end; margin-top: .6rem; }
.source {
  /* The path used to be spelled out here. The icon goes to the source instead,
     which is the thing worth opening -- the route itself asks for a password. */
  display: inline-flex; padding: .25rem; border-radius: 6px;
  color: var(--fg-subtle); transition: color .18s ease;
}
.source:hover { color: var(--accent); }
footer {
  margin-top: 3rem; padding-top: 1.5rem; border-top: 1px solid var(--hairline);
  color: var(--fg-subtle); font-family: var(--font-code); font-size: 13px;
}
footer a { color: var(--accent); }
"""


def index_html(entries: list[dict]) -> str:
    # A number only appears once it is pointed at this host, so the page can
    # never advertise a line that rings into nothing.
    rows = "\n".join(
        '<li class="card">'
        '<div class="meta"><span>{num}</span><div class="badges">{channels}</div></div>'
        '<h2><a href="{source}">{title}</a></h2>'
        "{summary}"
        '<div class="actions">{call}{web}</div>'
        '<div class="cardfoot">'
        '<a class="source" href="{source}" aria-label="{title} on GitHub" '
        'title="Read {slug} on GitHub">{octicon}</a>'
        "</div></li>".format(
            num=html.escape(e["slug"].split("-", 1)[0]),
            channels="".join(
                f'<span class="badge">{html.escape(c)}</span>'
                for c in (e.get("channels") or [])
            ),
            slug=html.escape(e["slug"]),
            source=html.escape(f"{REPO}/tree/main/recipes/{e['slug']}"),
            octicon=OCTICON,
            title=html.escape(e["title"]),
            summary=(
                f'<p class="summary">{html.escape(e["summary"])}</p>'
                if e.get("summary") else ""
            ),
            call=(
                '<a class="call" href="tel:{n}">{p}</a>'.format(
                    n=html.escape(e["number"]), p=html.escape(pretty(e["number"]))
                )
                if e.get("number")
                else '<span class="nocall">not yet assigned</span>'
            ),
            # Only for a recipe that actually mounts a page here, so the link
            # cannot outlive the thing it opens.
            web=(
                '<a class="web" href="{w}">Open it in a browser &rarr;</a>'.format(
                    w=html.escape(e["web"])
                )
                if e.get("web")
                else ""
            ),
        )
        for e in entries
    )
    dialable_count = sum(1 for e in entries if e.get("number"))
    lede = (
        f"{len(entries)} agents on this host. "
        + (
            f"{dialable_count} {'has' if dialable_count == 1 else 'have'} a number "
            "you can call right now — tap one to dial. "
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
        '<div class="wrap"><header>'
        '<img class="logo-dark" src="/static/signalwire-logo-dark.svg" alt="SignalWire">'
        '<img class="logo-light" src="/static/signalwire-logo-light.svg" alt="SignalWire">'
        '<p class="eyebrow">Demo host</p>'
        "<h1>AI Recipes</h1>"
        f'<p class="lede">{lede}</p></header>'
        f'<ol class="grid">{rows}</ol>'
        "<footer>The badge on each card is the channels that recipe is built "
        "for &mdash; voice, sms, web or mcp. Every agent here is a recipe you "
        "can read and run yourself: "
        '<a href="https://github.com/signalwire-demos/ai-recipes">'
        "github.com/signalwire-demos/ai-recipes</a></footer>"
        "</div></html>"
    )


def build(slugs: list[str]) -> AgentServer:
    server = AgentServer(host="0.0.0.0", port=int(os.environ.get("PORT", "3000")))
    entries: list[dict] = []
    numbers = dialable()
    record_mounts()

    for slug in slugs:
        agent = load_agent(slug)
        route = f"/{slug}"
        # Set .route, don't just pass it to register(). register() sets the
        # FastAPI prefix, but the SDK builds each SWAIG callback URL from
        # PUBLIC_URL + agent.route, so an agent left on its own route answers
        # the call and then 404s every tool it tries to call back.
        agent.route = route
        server.register(agent, route)
        page = forward_mounts(server, agent, route)
        entries.append({"slug": slug, "path": route, "agent": agent.name,
                        "number": numbers.get(slug), "web": page, **manifest(slug)})
        print(f"mounted {route}  ({agent.name})", file=sys.stderr)

    public_url = os.environ.get("PUBLIC_URL", "").rstrip("/")
    payload = {
        "public_url": public_url,
        "count": len(entries),
        # The URL to put on a phone number, spelled out so nobody has to
        # reassemble it by hand or in a script. web_url is the page to open in
        # a browser, present only for the recipes that serve one.
        "demos": [
            {**e, "url": f"{public_url}{e['path']}",
             "web_url": f"{public_url}{e['web']}" if e.get("web") else None}
            for e in entries
        ],
    }

    # The brand logos, the only assets this host serves.
    server.app.mount("/static", StaticFiles(directory=STATIC), name="static")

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
