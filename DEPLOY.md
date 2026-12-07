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

## First deploy

```sh
git remote add dokku dokku@dokku.signalwire.me:marketing-demos
```

On the Dokku host, create the app and give it config. Every recipe reads the same
five variables, which is why they can share one app:

```sh
dokku apps:create marketing-demos

dokku config:set --no-restart marketing-demos \
  SIGNALWIRE_PROJECT_ID=... \
  SIGNALWIRE_API_TOKEN=... \
  SIGNALWIRE_SPACE=yourspace.signalwire.com \
  SWML_BASIC_AUTH_USER=recipe \
  SWML_BASIC_AUTH_PASSWORD="$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')"
```

`PUBLIC_URL` must be the URL the platform will call back on, so set it once the
domain is settled. The SDK builds every SWAIG callback from it:

```sh
dokku domains:set marketing-demos marketing-demos.dokku.signalwire.me
dokku config:set marketing-demos PUBLIC_URL=https://marketing-demos.dokku.signalwire.me
dokku letsencrypt:enable marketing-demos
```

Then push:

```sh
git push dokku main
```

`SWML_BASIC_AUTH_PASSWORD` left at `change-me` makes every recipe refuse to
start, by design. The deploy fails rather than serving an open agent.

## Choosing what is public

`DEMOS` is a comma-separated list of recipe slugs. Unset, it serves the default
set in `serve.py`: every `ready` recipe that exposes a module-level `agent` and
needs nothing beyond the root `requirements.txt`.

```sh
dokku config:set marketing-demos DEMOS=01-restaurant-reservation-line,07-trivia-hotline
```

Changing the public set is config, not a commit. A slug that will not import
fails the boot, so the health check keeps the previous release rather than
publishing a half-working host.

Three recipes cannot be mounted here and need their own app:

| Recipe | Why |
|---|---|
| `02-product-docs-hotline` | pulls a CPU torch build, gigabytes for one demo |
| `06-movie-showtimes-hotline` | a SWML script, not an agent |
| `15-support-line-with-callback` | runs an `AgentServer` of its own |

Recipes 21, 22, 23, 24 and 26 are services or sidecars with a second process, so
they are separate apps too.

## Phone numbers

`scripts/provision_demo_numbers.py` buys one number per recipe and points it at
that recipe's route. It is a dry run unless you pass `--apply`, and it reuses any
number already named `ai-recipes <slug>`, so a failed run is safe to repeat.

```sh
export PUBLIC_URL=https://marketing-demos.dokku.signalwire.me
export SIGNALWIRE_PROJECT_ID=... SIGNALWIRE_API_TOKEN=... SIGNALWIRE_SPACE=...
export SWML_BASIC_AUTH_USER=recipe SWML_BASIC_AUTH_PASSWORD=...

python scripts/provision_demo_numbers.py                      # plan
python scripts/provision_demo_numbers.py --apply --report numbers.json
```

It checks that a route answers before pointing a number at it: a number bought
for a recipe the host does not mount is reported, not pointed. Run it after the
app is deployed, not before — there is nothing to point at until then.

`NUMBERS.md` records the earlier 10-number test pool, which this does not touch.
