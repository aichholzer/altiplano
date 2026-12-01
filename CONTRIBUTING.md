# Contributing to Altiplano

Pull requests are always welcome. Taking part means agreeing to the
[code of conduct](./CODE_OF_CONDUCT.md).

Requires Python 3.10 or later and
[`uv`](https://docs.astral.sh/uv/getting-started/installation/) 0.13 or later. An
older uv stops with an error naming the floor, and `uv self update` moves past it. The
two workflows and the Dockerfile each pin a uv of their own, and `tests/test_uv_floor.py`
fails when one of those pins sits below the floor.

## Setup

```bash
git clone https://github.com/aichholzer/altiplano.git
cd altiplano
uv sync --locked
git config core.hooksPath hooks
```

That last line enables the pre-commit hook, once per clone. It runs Ruff 0.16.4 over
`src` and `tests`, then pytest with a 90 percent coverage minimum. CI runs Ruff in one
job and pytest on Python 3.10 and 3.13. A third job builds the Docker image, starts it on
loopback, and waits for its healthcheck and a `401` to a request with no token. The hook
does not build the image.

A last job, `ci`, passes only when every other job passed, and it is the one check `main`
requires. Add a new CI job to its `needs`. `tests/test_ci_gate.py` fails until it is
there.

## Commands

```bash
uv sync --locked                                      # install, exactly as the lock file says
uv run pytest -q                                      # tests, with the coverage gate
uvx ruff@0.16.4 check src tests scripts               # lint, the pinned version CI uses

uv run altiplano                                      # development checkout
uvx --from /your/local/path altiplano                 # local package path
uvx --refresh-package altiplano altiplano@latest      # current PyPI release

uv run altiplano-http                                 # HTTP transport, loopback
uv run altiplano-clientkey add laptop                 # mint a client token
```

The coverage floor lives in `pyproject.toml` as `--cov-fail-under`. A local run and CI
enforce the same number.

`altiplano-http` binds `127.0.0.1:8000` and keeps authentication on.
`ALTIPLANO_HTTP_ALLOW_UNAUTHENTICATED=1` turns it off for development. Any bind
address other than loopback refuses that variable.

## Acceptance, against a live endpoint

The suite covers the token store and the gate with a synthetic Vikunja. It cannot cover
a real hostname, a real Vikunja, or two clients keeping their identities apart under
concurrent traffic. `scripts/acceptance.py` does, from a client machine:

```bash
export ALTIPLANO_TOKEN_A=altp_...
export ALTIPLANO_TOKEN_B=altp_...
./scripts/acceptance.py https://altiplano.example.com/mcp --write
```

`--write` calls every tool once per account, twice over: both accounts concurrently,
then one after the other. Overlapping traffic is where request-scoped credentials
break. Use test accounts, and read the script's own docstring for the flags, the
per-run nonce, the isolation checks, and the cleanup.

Run it against a real deployment before a release that touches the transport, the
client store, or the tool surface. Revocation stays manual: it needs
`altiplano-clientkey revoke` on the host between two runs.

## Layout

```text
src/altiplano/
  app.py           MCP instance imported by the tool and prompt modules
  config.py        Credential resolution and credential-file parsing
  api.py           API-version handling, requests, and response shaping
  prompts.py       The usage guidance, served as a prompt
  tools/           One module for each tool group
  server.py        Registration and the stdio entry point
  clients.py       The per-client token store for the HTTP transport
  http_server.py   The HTTP entry point and its bearer-token gate
  clientkey.py     The altiplano-clientkey command
```

## Adding a tool

Register a tool group by adding its module and importing it from `server.py`. Add its
tools to the routing-table test in `tests/test_tools.py` and to the exact set in
`tests/test_smoke.py`. Both tests fail on an unregistered or undocumented tool.

Tool docstrings are shipped text. MCP clients read them as tool descriptions. A wrong
one misleads every caller, silently.

A tool reports a failure by raising `ValueError`, `RuntimeError`, or an httpx error.
`app.py` re-raises those as the SDK's `ToolError`, and the client reads the message.
The text of any other exception stays on the server, and the client is sent the tool
name alone.

## Two API versions

`VIKUNJA_URL` decides everything. A URL ending in `/api/v2` selects v2, and anything
else uses v1 verbs. There is no probing and no separate setting.

`api.py` absorbs the differences: the create and update verbs, the collection envelope
v2 wraps results in, the search parameter name, and Markdown conversion. A tool module
should not branch on the version unless the endpoint itself differs.

## What a pull request needs

- One concern per commit, and no task tracker references in commit messages.
- A version bump across `pyproject.toml`, `src/altiplano/__init__.py`, and `uv.lock`,
  with a `CHANGELOG.md` entry under the matching heading. A new tool is a minor bump.
- Ruff clean and the test suite passing.
- Australian spelling in prose. No em dashes, and no emoji.
- Oxford comma in every list.
- Never describe something by what it is not. Write the mechanism.
- Nothing hangs off the end of a finished sentence. A trailing clause opening with
  `so`, `because`, `since`, or `which means` becomes its own sentence, or goes.

Documentation-only changes skip the version bump and the change log entry.
