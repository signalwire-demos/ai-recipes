"""The demo host: every default recipe mounts, and each one's callbacks land on
its own path.

The second half is the point. `AgentServer.register(agent, route)` sets the
FastAPI prefix but leaves `agent.route` alone, while the SDK builds every SWAIG
callback URL from PUBLIC_URL + agent.route. Mount without fixing that and the
host looks perfectly healthy -- it serves SWML on every route -- but each call
answers and then 404s every tool it tries to reach. Nothing short of a live call
would show it, so assert it here.
"""
import html
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

AUTH = ("recipe", "test-not-the-placeholder")
PUBLIC_URL = "https://marketing-demos.signalwire.io"

os.environ.update({
    "SWML_BASIC_AUTH_USER": AUTH[0],
    "SWML_BASIC_AUTH_PASSWORD": AUTH[1],
    "SIGNALWIRE_PROJECT_ID": "00000000-0000-0000-0000-000000000000",
    "SIGNALWIRE_API_TOKEN": "PTtest",
    "SIGNALWIRE_SPACE": "demo.signalwire.com",
    "PUBLIC_URL": PUBLIC_URL,
})

import serve  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def client():
    """One server with the whole default set -- every recipe in one process."""
    server = serve.build(serve.DEFAULT_DEMOS)
    return TestClient(server.app), server


def test_every_default_demo_mounts(client):
    http, server = client
    health = http.get("/health").json()
    assert health["status"] == "ok"
    # Not just "some mounted": the recipes share module names (four ship a
    # `lockout`, three a `consumer`), so a cleanup bug drops recipes silently.
    assert health["agents"] == len(serve.DEFAULT_DEMOS)
    assert sorted(health["routes"]) == sorted(f"/{s}" for s in serve.DEFAULT_DEMOS)


@pytest.mark.parametrize("slug", serve.DEFAULT_DEMOS)
def test_every_url_a_demo_emits_is_one_this_host_serves(client, slug):
    """Two failures look identical from outside and neither shows up until a
    live call: a callback left on the root path, and a recipe that wants a
    second process this app does not run (30 serves /mcp-calendar on PORT+1).
    Both mean a URL on our host that is not under this demo's mount point."""
    http, _ = client
    response = http.get(f"/{slug}/", auth=AUTH)
    assert response.status_code == 200, f"/{slug}/ served {response.status_code}"
    assert "sections" in response.json()

    host = PUBLIC_URL.split("://", 1)[1]
    mount = f"/{slug}"
    for url in re.findall(r'https?://[^"\\ ]+', json.dumps(response.json())):
        if host not in url:
            continue                                  # a third-party API, not ours
        path = url.split(host, 1)[1]
        kind = "callback" if "/swaig" in path or "/post_prompt" in path else "dependency"
        assert path == mount or path.startswith(f"{mount}/"), (
            f"{slug}: {kind} on a path this host does not serve for it: {path}"
        )


def test_index_lists_the_demos(client):
    http, _ = client
    page = http.get("/")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    for slug in serve.DEFAULT_DEMOS:
        assert slug in page.text

    demos = http.get("/demos.json").json()
    assert demos["count"] == len(serve.DEFAULT_DEMOS)
    assert demos["public_url"] == PUBLIC_URL
    # The URL to put on a phone number, spelled out so no script has to guess.
    first = demos["demos"][0]
    assert first["url"] == f"{PUBLIC_URL}/{first['slug']}"


@pytest.mark.parametrize("slug, why", [
    ("06-movie-showtimes-hotline", "no recipes/06-movie-showtimes-hotline/app.py"),
    ("15-support-line-with-callback", "no module-level"),
])
def test_an_unmountable_recipe_fails_loudly(slug, why):
    """Both unmountable shapes: no app.py at all, and an app.py that builds its
    own AgentServer. Booting with the route quietly missing would be worse."""
    with pytest.raises(SystemExit, match=re.escape(why)):
        serve.load_agent(slug)


# --- the index page shows the number each demo answers on --------------------
#
# numbers.json is written by provision_demo_numbers.py and committed. Until it
# exists every demo reads "not yet assigned"; a number appears only once it is
# pointed at this host, so the page cannot advertise a line that rings nowhere.

def test_no_numbers_file_means_no_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "NUMBERS", tmp_path / "absent.json")
    assert serve.dialable() == {}


def test_only_pointed_numbers_are_offered(tmp_path, monkeypatch):
    f = tmp_path / "numbers.json"
    f.write_text(json.dumps({
        "07-trivia-hotline": {"number": "+19183951340", "pointed": True},
        "08-bank-balance-line": {"number": "+19183951341", "pointed": False},
        "09-insurance-claim-intake": {"number": None, "pointed": True},
    }))
    monkeypatch.setattr(serve, "NUMBERS", f)
    assert serve.dialable() == {"07-trivia-hotline": "+19183951340"}


def test_a_corrupt_numbers_file_does_not_break_the_boot(tmp_path, monkeypatch):
    f = tmp_path / "numbers.json"
    f.write_text("{ not json")
    monkeypatch.setattr(serve, "NUMBERS", f)
    assert serve.dialable() == {}


@pytest.mark.parametrize("e164, shown", [
    ("+19183951340", "+1 918 395 1340"),
    ("+442071234567", "+442071234567"),   # not NANP: left alone
    ("+1918395134X", "+1918395134X"),     # not digits: left alone
    ("", ""),
])
def test_pretty_only_reformats_what_it_understands(e164, shown):
    assert serve.pretty(e164) == shown


def test_index_dials_a_pointed_number_and_admits_the_rest():
    page = serve.index_html([
        {"slug": "07-trivia-hotline", "path": "/07-trivia-hotline",
         "title": "Trivia Hotline", "number": "+19183951340"},
        {"slug": "08-bank-balance-line", "path": "/08-bank-balance-line",
         "title": "Bank Balance", "number": None},
    ])
    assert 'href="tel:+19183951340"' in page
    assert "+1 918 395 1340" in page
    assert "not yet assigned" in page
    assert "1 has a number" in page          # singular, not "1 have"


def test_index_says_nothing_about_calling_when_no_number_is_assigned():
    page = serve.index_html([
        {"slug": "07-trivia-hotline", "path": "/07-trivia-hotline",
         "title": "Trivia Hotline", "number": None},
    ])
    assert "tel:" not in page
    assert "Point a phone number at a path" in page


def test_demos_json_carries_the_number_field(client):
    http, _ = client
    for demo in http.get("/demos.json").json()["demos"]:
        assert "number" in demo, f"{demo['slug']} has no number field"


def test_the_brand_logos_are_actually_served(client):
    http, _ = client
    for theme in ("dark", "light"):
        r = http.get(f"/static/signalwire-logo-{theme}.svg")
        assert r.status_code == 200, f"logo-{theme} is referenced but not served"
        assert r.content.lstrip().startswith(b"<?xml"), "not an SVG"


def test_the_index_references_only_assets_this_host_serves(client):
    http, _ = client
    page = http.get("/").text
    for src in re.findall(r'src="([^"]+)"', page):
        if src.startswith("http"):
            continue                      # fonts, handled by the CDN
        assert http.get(src).status_code == 200, f"{src} is referenced but 404s"


def test_the_page_makes_no_third_party_request(client):
    http, _ = client
    page = http.get("/").text
    outside = [u for u in re.findall(r'(?:src|href)="(https?://[^"]+)"', page)
               if "github.com/signalwire-demos" not in u]
    assert not outside, f"the page would load from elsewhere: {outside}"


@pytest.mark.parametrize("font", ["instrument-sans", "lexend", "jetbrains-mono"])
def test_every_font_the_css_names_is_served(client, font):
    http, _ = client
    assert f"/static/fonts/{font}.woff2" in serve.INDEX_CSS
    r = http.get(f"/static/fonts/{font}.woff2")
    assert r.status_code == 200
    assert r.content[:4] == b"wOF2", "not a woff2 file"


# --- what a recipe mounts for itself ------------------------------------------

def test_a_recipe_that_mounts_a_page_has_it_served_here(client):
    """`register()` takes only `as_router()`, which drops `agent.mount()`.

    Without forwarding, a recipe's own routes 404 on this host while working
    perfectly standalone -- and a 404 on a webhook looks like a platform fault.
    """
    http, _ = client
    page = http.get("/28-website-chat-agent/site/")
    assert page.status_code == 200, "the chat demo's page is not served"
    for ref in re.findall(r'src="([^"]+)"', page.text):
        assert http.get("/28-website-chat-agent/site/" + ref).status_code == 200, \
            f"{ref} is referenced by the page but 404s under the mount"


def test_an_inbound_sms_route_answers_rather_than_404ing(client):
    http, _ = client
    for slug in ("27-sms-concierge", "29-appointment-confirmation-sms"):
        r = http.post(f"/{slug}/sms", content=b"")
        assert r.status_code != 404, f"{slug} has no /sms route on this host"


def test_the_index_links_a_web_page_only_where_one_is_served(client):
    http, server = client
    demos = {d["slug"]: d for d in http.get("/demos.json").json()["demos"]}
    page = http.get("/").text
    links = re.findall(r'<a class="web" href="([^"]+)"', page)
    assert links, "no demo offers a web page, so this test proves nothing"
    for link in links:
        assert http.get(link).status_code == 200, f"{link} is linked but does not answer"
    assert sorted(links) == sorted(d["web"] for d in demos.values() if d["web"])


def test_a_voice_only_recipe_is_offered_no_web_link(client):
    http, _ = client
    demos = {d["slug"]: d for d in http.get("/demos.json").json()["demos"]}
    assert demos["01-restaurant-reservation-line"]["web"] is None
    assert demos["01-restaurant-reservation-line"]["web_url"] is None


def test_web_url_is_absolute_and_web_is_the_path(client):
    http, _ = client
    payload = http.get("/demos.json").json()
    for demo in payload["demos"]:
        assert "web" in demo and "web_url" in demo
        if demo["web"]:
            assert demo["web_url"] == payload["public_url"] + demo["web"]


def test_a_recipe_claiming_a_web_channel_actually_serves_one(client):
    """recipe.yaml said `web` long before this host served any page.

    The index reads both, so a claim with nothing behind it is the drift worth
    catching: the badge says web, the visitor finds nothing to open.
    """
    http, _ = client
    for demo in http.get("/demos.json").json()["demos"]:
        if "web" in (demo.get("channels") or []):
            assert demo["web"], f"{demo['slug']} claims a web channel but serves no page"


# --- what a card tells you ----------------------------------------------------

def test_every_card_says_what_the_demo_does(client):
    """Read from each README's opening paragraph, not restated here.

    A second copy on the index is the one that goes stale, and a card with a
    title and a phone number says nothing about why you would call it.
    """
    http, _ = client
    page = http.get("/").text
    for demo in http.get("/demos.json").json()["demos"]:
        assert demo["summary"], f"{demo['slug']} has no summary"
        assert html.escape(demo["summary"]) in page, f"{demo['slug']}'s summary is missing"


def test_a_summary_is_the_readme_opener_and_stops_at_the_next_heading(client):
    http, _ = client
    for demo in http.get("/demos.json").json()["demos"]:
        readme = (serve.RECIPES / demo["slug"] / "README.md").read_text()
        assert demo["summary"] in readme.replace("\n", " ")
        assert "#" not in demo["summary"], "the summary ran into the next heading"
        assert not demo["summary"].startswith("#")


def test_a_recipe_with_no_readme_simply_has_no_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(serve, "RECIPES", tmp_path)
    assert serve.summary("99-not-here") == ""
    assert serve.manifest("99-not-here")["summary"] == ""


def test_each_channel_is_its_own_badge(client):
    http, _ = client
    page = http.get("/").text
    for demo in http.get("/demos.json").json()["demos"]:
        for channel in demo["channels"]:
            assert f'<span class="badge">{html.escape(channel)}</span>' in page
    # and the page says what a badge is, since nothing else on it would
    assert "badge on each card is the channels" in page


def test_every_card_links_to_its_own_recipe_on_github(client):
    http, _ = client
    page = http.get("/").text
    for demo in http.get("/demos.json").json()["demos"]:
        href = f"{serve.REPO}/tree/main/recipes/{demo['slug']}"
        assert page.count(f'href="{href}"') == 2, \
            f"{demo['slug']} should be linked twice: the title and the icon"
    assert page.count('class="source"') == len(serve.DEFAULT_DEMOS)


def test_the_route_is_no_longer_spelled_out_on_the_card(client):
    """It was the only visible path, and it asks a browser for a password.

    Scripts still get it from /demos.json; a human gets the source instead.
    """
    http, _ = client
    page = http.get("/").text
    for demo in http.get("/demos.json").json()["demos"]:
        assert f'>{demo["path"]}<' not in page
        assert demo["path"], "the path still belongs in demos.json"


def test_the_github_mark_is_inline_rather_than_fetched(client):
    http, _ = client
    page = http.get("/").text
    assert page.count("<svg viewBox=\"0 0 16 16\"") == len(serve.DEFAULT_DEMOS)
    assert "githubassets" not in page and "githubusercontent" not in page
