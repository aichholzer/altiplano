"""The MCP server instance, alone in a module of its own.

Every tool module needs `@mcp.tool()`, and `server` needs to import every tool
module so that decorator runs. Were the instance defined in `server`, those two
facts would be a circular import. Nothing of ours is imported here, and there is
no cycle to reason about.
"""

import functools
from collections.abc import Callable
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from altiplano import __version__

# What a tool raises on purpose: a refused argument, an explanation of a known
# failure, and Vikunja's answer or the failure to get one.
_REPORTED = (ValueError, RuntimeError, httpx.HTTPError)


class _Server(MCPServer):
    """An `MCPServer` whose tools report their failures to the client.

    From SDK 2.1.0 the client is sent the text of a `ToolError` and nothing of any
    other exception: a tool that raises `ValueError` produces the bare line
    `Error executing tool <name>`. Each tool is registered inside a wrapper that
    re-raises the `_REPORTED` types as `ToolError`, and the text arrives after that
    line. Any other exception is a defect. The SDK logs its traceback and sends the
    bare line.

    The tool modules keep the function they defined. Awaited directly, it raises
    the original exception. Every tool is a coroutine function.
    """

    def add_tool(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        @functools.wraps(fn)
        async def reporting(*fn_args: Any, **fn_kwargs: Any) -> Any:
            try:
                return await fn(*fn_args, **fn_kwargs)
            except _REPORTED as err:
                # httpx raises a timeout with an empty message.
                raise ToolError(str(err) or type(err).__name__) from err

        super().add_tool(reporting, *args, **kwargs)


# Sent in the handshake. A client can inject it on connect.
# `tests/test_guidance.py` caps its length.
INSTRUCTIONS = """\
Altiplano exposes a Vikunja instance as MCP tools.

Before writing anything:

- Ids are volatile. Resolve a project, label, kanban view, column, or user by name
  with the matching list or search tool, then carry the id through the session.
  Never guess an id, and re-resolve one remembered from an earlier session.
- `search_tasks()` finds a task when its project is unknown. `list_tasks()` needs
  one.
- `delete_task()`, `delete_label()`, and `delete_comment()` cannot be undone
  through this API. Confirm the target with `get_task()` first.
- `move_task_to_bucket()` writes state: the done column marks a task done, and
  moving it out reopens it. To close a task, call `update_task()` with `done: true`.
- `create_task()` takes no `done` parameter. Recording finished work means a
  `create_task()` call followed by an `update_task()` call.
- `filter` and `sort_by` take Vikunja's server-side syntax, for example
  `done = false && priority >= 4`.

Fetch the `altiplano_guide` prompt for the rest: cross-tool sequencing, batching,
kanban behaviour, relations, the differences between the v1 and v2 APIs, and what
breaks when deploying `altiplano-http` as a shared service for several clients.
"""

# The version is declared so it appears in the MCP handshake. `uvx` can serve a
# cached build for a while after a release, and without this the running version
# is invisible: the only way to tell is to provoke a behaviour that changed.
mcp = _Server("altiplano", version=__version__, instructions=INSTRUCTIONS)
