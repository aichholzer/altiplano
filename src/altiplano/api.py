"""Talking to Vikunja, and normalising what it says back.

Three things live here because the tool modules should not each have to know them:
which API version is in play and how its verbs differ, how a request is sent and
how a failure is reported, and how a response is unwrapped and trimmed.

The leading underscores mark these as package-private. The tool modules import them
freely, and nothing outside `altiplano` should.
"""

import re
from typing import Any

import httpx

from altiplano.config import _base, _conf, _headers, _is_truthy

# Vikunja has no null for a date. An unset one is Go's zero time, both on the
# wire and in the database. Writing this value back is how a date is cleared.
_NO_DATE = "0001-01-01T00:00:00Z"

# v2 answers a partial update that changes nothing with 304 and an empty body.
# httpx counts 304 as a failure, which turned an idempotent call into an error: an
# agent marking an already-closed task done, or re-running a step, got a raised
# HTTPStatusError. Verified on Vikunja 2.5.0 for a task priority, a task's done
# flag, a project title, and a label title and description. v1 has no partial
# update and always writes. It never reaches this.
_NOT_MODIFIED = 304


# Vikunja 2.4.0 added a v2 API alongside v1. Paths are identical for everything
# this server does, but the verbs for create and update differ. The version comes
# from the URL the user configured. Nothing is probed, and there is no separate
# setting: a VIKUNJA_URL ending in /api/v2 selects v2.
# `replace` is the third action because three places need a whole-resource write:
# the task replace, a comment edit, and placing a task in a bucket. v1 spells that
# the same way it spells an update. That collision is the hazard `_replace_task`
# works around.
_VERBS = {
    1: {"create": "PUT", "update": "POST", "replace": "POST"},
    2: {"create": "POST", "update": "PATCH", "replace": "PUT"},
}


def _version() -> int:
    """2 when VIKUNJA_URL ends in /api/v2, otherwise 1."""
    return 2 if _base().endswith("/api/v2") else 1


def _verb(action: str) -> str:
    """The verb this API version uses for `create`, `update` or `replace`."""
    return _VERBS[_version()][action]


def _md_params() -> dict[str, str]:
    """Ask v2 to exchange rich-text fields as Markdown. v1 has no such option.

    Descriptions and comments are stored as HTML. v2 will convert in both
    directions, and callers write Markdown and leave the HTML to the server. On v1
    this is empty and the fields stay HTML.
    """
    return {"format": "markdown"} if _version() == 2 else {}


def _date(value: str) -> str:
    """Translate an empty string into the value Vikunja uses for no date.

    Dates can otherwise only be overwritten, never cleared: `None` means "leave
    this out of the payload", and an empty string is not a datetime Vikunja will
    parse. There is no null to send. Clearing one means writing the zero time.
    """
    return _NO_DATE if value == "" else value


def _error_detail(r: httpx.Response) -> str:
    """A message that says what the server actually objected to.

    httpx's own message stops at the status code. For a rejected filter expression
    or a validation failure, that leaves an agent nothing to act on. Vikunja explains
    itself in the body: v2 follows RFC 9457 (`detail`, alongside a numeric `code`),
    v1 uses `message`.
    """
    where = f"{r.status_code} {r.reason_phrase} for {r.request.method} {r.request.url}"
    if r.has_redirect_location:
        # Nearly always a wrong VIKUNJA_URL. Name where the request was sent.
        return f"{where}: redirected to {r.headers['Location']}"
    try:
        payload = r.json()
    except ValueError:
        return where
    if not isinstance(payload, dict):
        return where
    detail = payload.get("detail") or payload.get("message") or payload.get("title")
    if not detail:
        return where
    code = payload.get("code")
    return f"{where}: {detail}" + (f" (code {code})" if code else "")


def _checked_path(path: str) -> str:
    """Refuse a path holding a `.` or `..` segment.

    httpx resolves dot segments while it merges a relative path onto the base URL,
    and the request then leaves for whatever endpoint the resolved path names. Every
    path this module builds is a literal joined with ints and values a tool has
    already checked. Reaching this raise means a caller-supplied string escaped one
    of those checks. Query values travel in `params`. This rule covers the path alone.
    """
    if any(segment in (".", "..") for segment in path.split("/")):
        raise ValueError(f"request path holds a dot segment: {path!r}")
    return path


async def _send(method: str, path: str, **kwargs: Any) -> httpx.Response:
    """One request. Raises on any non-2xx, with the server's own explanation attached.

    A redirect counts as a failure. A redirect means the configured URL is wrong, and
    decoding its body as a result would hide that. 304 is the one status outside 2xx
    that passes, and the comment on `_NOT_MODIFIED` says why.
    """
    path = _checked_path(path)
    async with httpx.AsyncClient(base_url=_base(), headers=_headers(), timeout=30) as client:
        r = await client.request(method, path, **kwargs)
        if not r.is_success and r.status_code != _NOT_MODIFIED:
            raise httpx.HTTPStatusError(_error_detail(r), request=r.request, response=r)
        return r


def _decode(r: httpx.Response) -> Any:
    if r.status_code == _NOT_MODIFIED:
        return {"ok": True, "unchanged": True}
    if r.status_code == 204 or not r.content:
        return {"ok": True}
    return r.json()


async def _request(method: str, path: str, **kwargs: Any) -> Any:
    return _decode(await _send(method, path, **kwargs))


# Vikunja reports its release on `GET /info` as `version`: `v2.8.0` for a release,
# and `v2.8.0-3-gabcdef` for a build past one. The leading release number is what a
# floor comparison needs, and the rest is dropped.
_RELEASE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")

# One read per base URL for the life of the process. A running server does not
# change its release, and the tools that compare against a floor would otherwise
# pay a request on every call.
_server_versions: dict[str, tuple[int, ...]] = {}


async def _server_version() -> tuple[int, ...]:
    """The Vikunja release behind the configured URL, as `(major, minor, patch)`.

    Read once from `GET /info`, which answers without authentication, and cached per
    base URL. A `version` that does not open with a release number raises. The
    callers compare against a floor, and a server that cannot be placed against it
    fails that comparison.
    """
    base = _base()
    if base not in _server_versions:
        info = await _request("GET", "/info")
        reported = info.get("version") if isinstance(info, dict) else None
        match = _RELEASE.match(reported) if isinstance(reported, str) else None
        if match is None:
            raise RuntimeError(f"could not read a Vikunja release from GET /info: version is {reported!r}")
        _server_versions[base] = tuple(int(n) for n in match.groups())
    return _server_versions[base]


def _items(data: Any) -> list:
    """Normalise a collection response across both API versions.

    v1 returns a bare array, or a literal `null` for some empty collections. v2
    wraps every collection in a pagination envelope. The check is on shape. A
    mismatch with the configured version cannot break it.

    Anything else means the response was not a collection at all: most likely a
    bodyless response, which `_request` reports as a status dict. That is an error.
    Reporting it as empty is indistinguishable from genuinely having no items.
    """
    if data is None:
        return []
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"]
    if not isinstance(data, list):
        raise RuntimeError(f"expected a list from the API, got {type(data).__name__}")
    return data


def _task_summary(t: dict) -> dict:
    return {
        "id": t.get("id"),
        "identifier": t.get("identifier"),
        "title": t.get("title"),
        "done": t.get("done"),
        "priority": t.get("priority"),
    }


def _compact_writes() -> bool:
    """True when ALTIPLANO_COMPACT_WRITES asks the write tools for a short acknowledgement.

    The setting is read through `_conf`, the environment variable first and then the
    config file, the same order as `VIKUNJA_URL`. `1`, `true`, `yes`, and `on` count
    as on, case-insensitively, with surrounding spaces ignored. Anything else, and an
    unset setting, keeps the full objects.
    """
    return _is_truthy(_conf("ALTIPLANO_COMPACT_WRITES"))


def _compact_result(result: Any) -> Any:
    """Apply compact mode to a write result.

    A dict carrying an `"id"` key is a task. It is reduced to the summary. Anything
    else, a special answer such as an `unchanged` marker, passes through unchanged.
    """
    if _compact_writes() and isinstance(result, dict) and "id" in result:
        return _task_summary(result)
    return result
