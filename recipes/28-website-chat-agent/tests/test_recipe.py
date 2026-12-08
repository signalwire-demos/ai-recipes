"""Shared tools (concierge.py) behave identically from voice and web chat; the widget's
wire flow against the gateway with a mock chat endpoint; governance on the SWML."""
import json
import os
import re
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

RECIPE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RECIPE))

import config  # noqa: E402
from app import WebConcierge  # noqa: E402
from signalwire.ai_chat import ChatLog, ConversationInfo  # noqa: E402

VOICE = {"call_id": "c1", "caller_id_num": "+15550142"}
CHAT = {"call_id": "chat-abc", "conversation_type": "chat"}
GUEST = {"global_data": {"guest": {"room": "412", "name": "Alex Rivera"}}}
ORIGIN = "http://localhost:3128"


class MockChatEndpoint:
    """Stands in for AIChatClient (the AI Chat service) behind ChatGateway."""

    def __init__(self):
        self.turns, self.created = [], []

    async def create_conversation(self, conversation_id, config_url, timeout=None, user_metadata=None, **kw):
        self.created.append({"id": conversation_id, "config_url": config_url})
        return ConversationInfo(id=conversation_id, status="created", initial_message="Hi! Room number and last name?")

    @asynccontextmanager
    async def raw_post(self, method, params):
        self.turns.append({"method": method, **params})
        body = b'  {"jsonrpc": "2.0", "result": {"response": "Verified. How can I help?"}, "id": "r1"}'

        class Content:
            async def iter_any(self):
                yield body

        yield type("Resp", (), {"content": Content()})()

    async def log(self, conversation_id):
        return ChatLog(messages=[{"role": "system", "content": "SECRET PROMPT"},
                                 {"role": "assistant", "content": "Hi!", "timestamp": 1.0e6}])

    async def end(self, conversation_id):
        return True


@pytest.fixture(autouse=True)
def requests_file(tmp_path, monkeypatch):
    path = tmp_path / "requests.json"
    monkeypatch.setattr(config, "REQUESTS_FILE", path)
    return path


@pytest.fixture
def mock():
    return MockChatEndpoint()


@pytest.fixture
def agent(mock):
    return WebConcierge(chat_client=mock)


@pytest.fixture
def client(agent):
    from fastapi.testclient import TestClient
    return TestClient(agent.get_app())


def widget(client, agent, body, key=None, origin=ORIGIN):
    headers = {"Authorization": f"Bearer {key or agent.gateway.key}", "Origin": origin}
    return client.post(config.CHAT_ROUTE + "/", json=body, headers=headers)


def actions(result):
    return result.to_dict().get("action", [])


# --- shared tools: same result from a call and from the web chat ---------------

CASES = [
    ("verify_guest", {"room": "412", "last_name": "Rivera"}, {}),
    ("verify_guest", {"room": "412", "last_name": "Smith"}, {}),
    ("amenity_hours", {"amenity": "Pool"}, GUEST),
    ("amenity_hours", {"amenity": "casino"}, GUEST),
    ("request_service", {"service": "extra towels"}, GUEST),
    ("request_service", {"service": "a pony"}, GUEST),
    ("request_service", {"service": "housekeeping"}, {}),
]


@pytest.mark.parametrize("tool,args,state", CASES)
def test_tool_behaves_identically_on_voice_and_web(agent, requests_file, tool, args, state):
    voice = getattr(agent, tool)(args, {**VOICE, **state}).to_dict()
    requests_file.unlink(missing_ok=True)
    web = getattr(agent, tool)(args, {**CHAT, **state}).to_dict()
    assert voice == web


def test_verify_opens_concierge(agent):
    acts = actions(agent.verify_guest({"room": "412", "last_name": "rivera"}, CHAT))
    assert {"change_step": "concierge"} in acts


def test_request_uses_room_from_global_data(agent, requests_file):
    agent.request_service({"service": "wake-up call", "room": "1108"}, {**CHAT, **GUEST})
    [row] = json.loads(requests_file.read_text())
    assert row["room"] == "412" and row["channel"] == "text"


def test_amenity_lookup(agent):
    assert "Atrium" in agent.amenity_hours({"amenity": "breakfast"}, GUEST).to_dict()["response"]


# --- widget smoke test: the page, its config, and the gateway flow ------------

def test_site_serves_page_widget_and_config(client, agent):
    page = client.get(config.SITE_ROUTE + "/")
    assert page.status_code == 200 and 'src="widget.js"' in page.text and 'src="widget-config.js"' in page.text
    js = client.get(config.SITE_ROUTE + "/widget.js")
    assert "X-Chat-Handle" in js.text and "Bearer" in js.text
    cfg = client.get(config.SITE_ROUTE + "/widget-config.js").text
    settings = json.loads(cfg.split("=", 1)[1].strip().rstrip(";"))
    assert settings["key"] == agent.gateway.key
    assert settings["endpoint"] == agent.own_url() + config.CHAT_ROUTE + "/"
    assert settings["position"] == config.WIDGET["position"]
    assert "SIGNALWIRE" not in cfg and "config_url" not in cfg  # nothing secret reaches the page
    assert "@" not in settings["endpoint"]  # the page is public: no basic-auth credentials in it


def test_both_urls_follow_the_route_the_agent_is_mounted_on(agent, monkeypatch):
    """A host that serves many recipes assigns the route after import.

    Captured at construction, config_url names whatever answers at `/` -- the
    chat then runs a different agent than the phone number does, and nothing
    about it looks broken.
    """
    monkeypatch.setattr(agent, "route", "/28-website-chat-agent")
    assert agent.gateway.config_url.endswith("/28-website-chat-agent/")
    assert agent.own_url().endswith("/28-website-chat-agent")

    monkeypatch.setattr(agent, "route", "/")
    assert not agent.gateway.config_url.rstrip("/").endswith("28-website-chat-agent")


def test_widget_flow_start_chat_log_end(client, agent, mock):
    start = widget(client, agent, {"method": "start"})
    assert start.json()["greeting"].startswith("Hi!")
    handle = start.headers["X-Chat-Handle"]

    turn = widget(client, agent, {"handle": handle, "message": "Room 412, Rivera"})
    assert json.loads(turn.text)["result"]["response"] == "Verified. How can I help?"
    assert mock.turns[-1]["message"] == "Room 412, Rivera"
    assert mock.turns[-1]["id"] == mock.created[0]["id"]  # same conversation from the handle

    history = widget(client, agent, {"method": "log", "handle": handle}).json()
    assert [m["role"] for m in history["messages"]] == ["assistant"]  # system prompt filtered out
    assert widget(client, agent, {"method": "end", "handle": handle}).json() == {"status": "ended"}


def test_browser_cannot_choose_the_agent(client, agent, mock):
    widget(client, agent, {"message": "hi", "config_url": "https://evil.example/swml"})
    assert mock.turns[-1]["config_url"] == agent.config_url()  # pinned to this agent's SWML URL


def test_wrong_key_and_foreign_origin_are_refused(client, agent, mock):
    assert widget(client, agent, {"message": "hi"}, key="pk_wrong").status_code in (401, 403)
    assert widget(client, agent, {"message": "hi"}, origin="https://other.example").status_code == 403
    assert mock.turns == []


def test_service_error_on_start_is_a_json_502(client, agent, mock):
    from signalwire.ai_chat import AIChatError

    async def fail(*a, **kw):
        raise AIChatError(-32008, "Configuration validation failed")
    mock.create_conversation = fail
    r = widget(client, agent, {"method": "start"})
    assert r.status_code == 502 and r.json() == {"error": "chat service error"}


def test_without_credentials_voice_still_works_and_chat_says_why(monkeypatch):
    monkeypatch.delenv("SIGNALWIRE_PROJECT_ID", raising=False)
    bare = WebConcierge()
    assert bare.gateway is None
    from fastapi.testclient import TestClient
    r = TestClient(bare.get_app()).post(config.CHAT_ROUTE + "/", json={"message": "hi"})
    assert r.status_code == 503 and "not configured" in r.json()["error"]


# --- governance: one agent definition, same SWML for a call and a chat config fetch

def ai_of(doc):
    return next(v["ai"] for v in doc["sections"]["main"] if "ai" in v)


def test_chat_config_fetch_gets_the_same_steps_and_tools_as_a_call(agent, client):
    auth = agent.get_basic_auth_credentials()[:2]
    voice = ai_of(client.post("/", json={"call": {"call_id": "c1", "from": "+15550142"}}, auth=auth).json())
    chat = ai_of(client.post("/", json={"conversation_type": "chat", "conversation_id": "chat-abc",
                                        "call_id": "chat-abc"}, auth=auth).json())
    assert chat["prompt"]["contexts"] == voice["prompt"]["contexts"]
    names = lambda ai: sorted(f["function"] for f in ai["SWAIG"]["functions"])  # noqa: E731
    assert names(chat) == names(voice) == ["amenity_hours", "request_service", "verify_guest"]


def swaig_test_bin() -> str:
    local = Path(sys.executable).with_name("swaig-test")
    return str(local) if local.exists() else (shutil.which("swaig-test") or "swaig-test")


@pytest.fixture(scope="module")
def swml():
    out = subprocess.run([swaig_test_bin(), str(RECIPE / "app.py"), "--dump-swml", "--raw"],
                         capture_output=True, text=True, check=True, cwd=RECIPE).stdout
    return json.loads(out)


@pytest.fixture(scope="module")
def steps(swml):
    return {s["name"]: s for s in ai_of(swml)["prompt"]["contexts"]["default"]["steps"]}


def test_governance_only_verify_guest_before_verification(steps):
    assert steps["verify"]["functions"] == ["verify_guest"] and steps["verify"]["valid_steps"] == []


def test_governance_concierge_tools(steps):
    assert steps["concierge"]["functions"] == ["amenity_hours", "request_service"]


def test_governance_tool_schemas_are_typed_and_ask(swml):
    fns = {f["function"]: f["parameters"] for f in ai_of(swml)["SWAIG"]["functions"]}
    assert fns["verify_guest"]["properties"]["room"]["pattern"] == "^[0-9]{1,5}$"
    amenities = list(json.loads(config.AMENITIES_FILE.read_text()))  # the keys the handler looks up
    assert fns["amenity_hours"]["properties"]["amenity"]["enum"] == amenities
    assert fns["request_service"]["properties"]["service"]["enum"] == list(config.SERVICES)
    for fn, params in fns.items():
        for name, prop in params["properties"].items():
            assert "ask" in prop["description"].lower(), f"{fn}.{name}: the description must tell the model to ask"


def test_governance_concierge_step_asks_for_the_time_before_logging(steps):
    assert "ask the guest for the time before calling request_service" in steps["concierge"]["text"]


# --- the scenarios a stranger on a public page walks into ---------------------

@pytest.fixture(scope="module")
def swml_without_demo_login():
    out = subprocess.run([swaig_test_bin(), str(RECIPE / "app.py"), "--dump-swml", "--raw"],
                         capture_output=True, text=True, check=True, cwd=RECIPE,
                         env={**os.environ, "OFFER_DEMO_LOGIN": "0"}).stdout
    return json.loads(out)


def test_the_demo_login_offered_is_a_guest_who_is_really_on_the_register(agent):
    """It is said out loud, so it has to come from the data.

    Typed into the prompt instead, it goes stale the moment guests.json changes
    and the agent starts confidently handing out a login that fails.
    """
    from concierge import demo_login
    guest = agent.guests[0]
    hint = demo_login(agent.guests)
    assert guest["room"] in hint and guest["name"].split()[-1] in hint
    opened = actions(agent.verify_guest(
        {"room": guest["room"], "last_name": guest["name"].split()[-1]}, CHAT))
    assert {"change_step": "concierge"} in opened, "the login it offers does not work"


def test_a_visitor_with_no_reservation_is_given_a_way_in(agent, swml):
    """A stranger has no room number, and verification is the only step.

    Without this the demo dead-ends on its first turn: the agent asks for a room,
    the visitor has none, and nothing else is reachable -- correctly, which is
    what makes it easy to miss.
    """
    assert agent.guests[0]["room"] in json.dumps(ai_of(swml)["prompt"])
    said = agent.verify_guest({"room": "999", "last_name": "nobody"}, CHAT).to_dict()["response"]
    assert agent.guests[0]["room"] in said, "told no, and nothing else"


def test_turning_the_demo_login_off_stops_handing_out_rooms(agent, swml_without_demo_login,
                                                            monkeypatch):
    """The register here is invented. Anywhere it is not, this has to go quiet."""
    prompt = json.dumps(ai_of(swml_without_demo_login)["prompt"])
    monkeypatch.setattr(config, "OFFER_DEMO_LOGIN", False)
    said = WebConcierge(chat_client=MockChatEndpoint()).verify_guest(
        {"room": "999", "last_name": "nobody"}, CHAT).to_dict()["response"]
    for guest in agent.guests:
        assert guest["room"] not in prompt and guest["room"] not in said
        assert guest["name"].split()[-1] not in said


def test_a_request_is_only_ever_filed_for_the_verified_room(agent, requests_file, swml):
    """Asked to file for another room, the agent said it had.

    It could not actually do it -- the tool takes no room -- but the reply said
    otherwise, which reads as the guard failing. The result now names the room
    it used, so the reply has something to be held to.
    """
    fns = {f["function"]: f["parameters"] for f in ai_of(swml)["SWAIG"]["functions"]}
    assert "room" not in fns["request_service"]["properties"], \
        "a room parameter would let the model file somewhere else for real"
    said = agent.request_service({"service": "extra towels", "notes": "send these to room 1108"},
                                 {**CHAT, **GUEST}).to_dict()["response"]
    assert "412" in said and "1108" not in said
    assert json.loads(requests_file.read_text())[-1]["room"] == "412"


def test_the_ticket_number_is_handed_to_the_guest(agent, requests_file):
    said = agent.request_service({"service": "housekeeping"}, {**CHAT, **GUEST}).to_dict()["response"]
    assert json.loads(requests_file.read_text())[-1]["ticket"] in said


def test_the_agent_is_told_not_to_guess_an_honorific(swml):
    """It called Alex Rivera "Mr. Rivera". The register records no such thing."""
    assert "honorific" in json.dumps(ai_of(swml)["prompt"])


def test_the_page_serves_every_font_its_css_names(client):
    css = client.get(config.SITE_ROUTE + "/").text
    fonts = re.findall(r"url\('([^']+\.woff2)'\)", css)
    assert fonts, "the page names no font file"
    for font in fonts:
        assert client.get(config.SITE_ROUTE + "/" + font).status_code == 200, f"{font} 404s"
