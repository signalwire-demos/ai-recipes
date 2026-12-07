"""The demo host: every default recipe mounts, and each one's callbacks land on
its own path.

The second half is the point. `AgentServer.register(agent, route)` sets the
FastAPI prefix but leaves `agent.route` alone, while the SDK builds every SWAIG
callback URL from PUBLIC_URL + agent.route. Mount without fixing that and the
host looks perfectly healthy -- it serves SWML on every route -- but each call
answers and then 404s every tool it tries to reach. Nothing short of a live call
would show it, so assert it here.
"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

AUTH = ("recipe", "test-not-the-placeholder")
PUBLIC_URL = "https://marketing-demos.signalwire.me"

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
    """One server with the whole default set -- 18 recipes in one process."""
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
