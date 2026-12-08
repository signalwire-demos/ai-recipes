# Deploying the demo host

One Dokku app serves every mountable recipe at once, each at `/<slug>`. A recipe
is still a standalone app you run with `python app.py`; this is only how they get
hosted together.

| | |
|---|---|
| Entry point | `serve.py` (`Procfile`: `web: python serve.py`) |
| Builder | buildpack — **do not add a root `Dockerfile`**, Dokku would use it for the whole repo and shadow the buildpack. The per-recipe `recipes/*/Dockerfile` are unaffected. |
| Python | `.python-version` |
| Dependencies | root `requirements.txt` — the host only. Recipes keep their own. |
| Health check | `GET /health`, wired in `app.json`. Lists the routes actually registered. |
| Index | `GET /` (browser), `GET /demos.json` (scripts) |
| Deploy | `.github/workflows/deploy.yml`, on every push to `main` |
| Lands at | `https://marketing-demos.signalwire.io` |

## How it deploys

Push to `main` and the `Deploy` workflow does the whole sequence: creates the app
if it is missing, sets config, sets the domain, pushes, enables the certificate,
then verifies the host answers with its demos mounted. `workflow_dispatch` runs
the same thing by hand.

Every deploy posts to Slack, success or failure, with the number of demos the
host came up with. A deploy that mounts nothing is the failure worth seeing, and
"deployed successfully" does not say it.

Nobody needs SSH access for this. The deploy key lives in the
`signalwire-demos` org secrets — `DOKKU_HOST` and `DOKKU_SSH_PRIVATE_KEY` — and
is already registered on the host, which is how the rest of the demo fleet
deploys.

Two details worth knowing before changing the workflow:

- **The app is `marketing-demos`, the repo is `ai-recipes`.** That is why this
  does not use the org's shared reusable workflow: that one derives the app name
  from the repo name. This one borrows its credentials and nothing else.
- **`PUBLIC_URL` is derived from the domain, never set by hand.** The SDK builds
  every SWAIG callback URL from it, so a wrong value produces an agent that
  answers the call and then 404s every tool it tries.

## Credentials

Nothing to set up: the credentials are already org secrets, shared with the rest
of the demo fleet. The org names two of them differently from what the recipes
read, so the workflow translates — that step is the only place the two namings
meet:

| What a recipe reads | Org secret |
|---|---|
| `SIGNALWIRE_PROJECT_ID` | `SIGNALWIRE_PROJECT_ID` |
| `SIGNALWIRE_API_TOKEN` | `SIGNALWIRE_TOKEN` |
| `SIGNALWIRE_SPACE` | `SIGNALWIRE_SPACE_NAME`, with `.signalwire.com` appended if it is a bare name |
| `SWML_BASIC_AUTH_PASSWORD` | `SWML_BASIC_AUTH_PASSWORD` |
| `SWML_BASIC_AUTH_USER` | optional, defaults to `recipe` |

The workflow fails on its first step, naming what is missing, rather than
deploying an agent with no auth on it. `change-me` is rejected the same way.

It sets only the keys listed above. The org's shared workflow instead pushes
every org secret into every app it deploys, which is how unrelated credentials
end up in a demo's environment.

`BASE_DOMAIN` is an org variable, already set. The workflow falls back to
`signalwire.io` if it is ever unset.

## Choosing what is public

`DEMOS` is a comma-separated list of recipe slugs, set as a repo **variable**
(not a secret). Unset, it serves the default set in `serve.py`: every `ready`
recipe that exposes a module-level `agent` and needs nothing beyond the root
`requirements.txt`.

Changing the public set is a variable change plus a re-run, not a commit. A slug
that will not import fails the boot, so the health check keeps the previous
release rather than publishing a half-working host.

### Routes a recipe adds for itself

A recipe can call `agent.mount()` to add its own routes — a chat gateway, a
static page, an inbound SMS webhook. `AgentServer.register()` takes only
`agent.as_router()`, which does not carry them, so `serve.py` records and
replays each one under the recipe's own prefix. Without that they 404 here
while working perfectly standalone, and a 404 on a webhook reads as a platform
fault rather than a routing one.

Anything mounted as static files is treated as a page a visitor can open: the
index links it and `/demos.json` reports it as `web` (path) and `web_url`
(absolute). A recipe that serves no page gets `null` for both, so the link can
never outlive the thing it opens.

A recipe that builds a URL from its own route has to read that route at request
time, not in `__init__` — this host assigns it after import. `get_full_url()`
is not enough on its own: with `SWML_PROXY_URL_BASE` set it returns the base
verbatim, with no route on the end.

Three recipes cannot be mounted here and need their own app:

| Recipe | Why |
|---|---|
| `02-product-docs-hotline` | pulls a CPU torch build, gigabytes for one demo |
| `06-movie-showtimes-hotline` | a SWML script, not an agent |
| `15-support-line-with-callback` | runs an `AgentServer` of its own |

Recipes 21, 22, 23, 24 and 26 are services or sidecars with a second process, so
they are separate apps too.

## Shell access, for debugging only

Deploys do not need it. Reading logs does:

```sh
ssh dokku@<host> logs marketing-demos --tail
ssh dokku@<host> config:show marketing-demos
```

To get a key registered, ask someone who already has access to add yours.

Take the host from `DOKKU_HOST` rather than from any hostname written down
elsewhere — the demo fleet does not necessarily live where older notes say.

Config set by hand survives a deploy — the workflow sets its own keys without
clearing the rest — but anything the workflow owns is overwritten every time, so
put lasting changes in the repo's secrets and variables.

## Phone numbers

Run the **Provision numbers** workflow (Actions → Run workflow). It is
dispatch-only and plans unless you pick `apply`, it defaults to the slugs the
deployed host actually serves, and on `apply` it records `numbers.json` and the
regenerated README. Nothing needs credentials on your machine.

### Adding a demo means two deploys, in this order

Provisioning reads the **live** host's `/demos.json`, not the repo, so a recipe
has to be deployed before it can get a number:

1. Merge the recipe — add the slug to `DEFAULT_DEMOS`, not just `status: ready`.
2. Let the deploy finish. The host now serves it.
3. Run **Provision numbers**. It buys only what is missing; numbers already
   named `ai-recipes <slug>` are reused, so re-running is safe and free.
4. Merge the `numbers/*` branch it pushes.
5. That merge deploys again, and the number appears on the page.

Run it before step 2 and it does nothing at all — correctly, since the route it
would point at does not answer yet. The number is live from step 3; only the
page and the README wait for step 5.

Recording currently stops at a pushed branch: this org does not allow GitHub
Actions to open pull requests, so the run prints a link and you open it. The run
stays green either way — the numbers are bought before that step, and a red run
would read as though they were not. Turning on *Allow GitHub Actions to create
and approve pull requests* (Settings → Actions) would let it open the PR itself;
the workflow already handles both.

The script underneath is `scripts/provision_demo_numbers.py`, which you can also
run locally. It buys one number per recipe and points it at that recipe's route.
It is a dry run unless you pass `--apply`, and it reuses any number already named
`ai-recipes <slug>`, so a failed run is safe to repeat.

```sh
export PUBLIC_URL=https://marketing-demos.signalwire.io
export SIGNALWIRE_PROJECT_ID=... SIGNALWIRE_API_TOKEN=... SIGNALWIRE_SPACE=...
export SWML_BASIC_AUTH_USER=recipe SWML_BASIC_AUTH_PASSWORD=...

python scripts/provision_demo_numbers.py                      # plan
python scripts/provision_demo_numbers.py --apply --report numbers.json
```

It checks that a route answers before pointing a number at it: a number bought
for a recipe the host does not mount is reported, not pointed. Run it after the
app is deployed, not before — there is nothing to point at until then.

`NUMBERS.md` records the earlier 10-number test pool, which this does not touch.
